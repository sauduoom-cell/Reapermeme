#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
memebot.py - بوت محاكاة (Paper Trading فقط) لاقتناص عملات الميم على سولانا.

المصادر كلها مجانية بدون مفتاح: GeckoTerminal + DexScreener + RugCheck + Telegram.
مصدر X اختياري ومدفوع (يشتغل فقط لو حطيت X_BEARER).

الايجنتات:
  أساسية : Scanner (يكتشف) -> Safety (أمان) -> Entry (دخول) -> Risk (مخاطرة)
  X      : x:elonmusk, x:realDonaldTrump, scout:ca, scout:narrative   (تحتاج X_BEARER)
  السلسلة: الصقر -> الصياد -> المحلل -> الحاكم -> القناص   (تُحسب كايجنت واحد "pipeline")
  الحاكم الأعلى (Reaper): يراجع الايجنتات؛ اللي ما يربح خلال المهلة يموت.

التنفيذ الحقيقي غير مضاف عمداً. الوضع الوحيد: PAPER=1.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import signal
import sys
import time
from collections import deque
from datetime import datetime, timezone

import requests

log = logging.getLogger("memebot")


# ----------------------------------------------------------------------------
# الإعدادات (كلها قابلة للتغيير من env)
# ----------------------------------------------------------------------------
def env_f(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return float(default)


class Cfg:
    PAPER = os.getenv("PAPER", "1") == "1"
    RUN_SECONDS = int(env_f("RUN_SECONDS", 300))
    TG_TOKEN = os.getenv("TG_TOKEN", "")
    TG_CHAT = os.getenv("TG_CHAT", "")
    X_BEARER = os.getenv("X_BEARER", "")

    # التداول الافتراضي
    TRADE_USD = env_f("TRADE_USD", 10)
    SLIPPAGE = env_f("SLIPPAGE", 0.03)  # 3%
    FEE = env_f("FEE", 0.01)  # 1%

    # فلتر الأمان (Safety)
    MIN_LIQ_USD = env_f("MIN_LIQ_USD", 15000)
    MIN_LIQ_PCT = env_f("MIN_LIQ_PCT", 0.08)  # السيولة >= 8% من القيمة السوقية
    AGE_MIN_MIN = env_f("AGE_MIN_MIN", 3)  # نتجنب أول دقايق
    AGE_MAX_MIN = env_f("AGE_MAX_MIN", 60)

    # شروط الدخول (Entry)
    MIN_BUYS_5M = env_f("MIN_BUYS_5M", 25)
    BUY_SELL_RATIO = env_f("BUY_SELL_RATIO", 1.8)
    RISE_MIN = env_f("RISE_MIN", 10)  # % خلال 5 دقايق
    RISE_MAX = env_f("RISE_MAX", 120)

    # المخاطرة (Risk)
    STOP_LOSS = env_f("STOP_LOSS", 0.25)
    TP1_MULT = env_f("TP1_MULT", 2.0)  # بيع نص الكمية عند x2
    TRAIL = env_f("TRAIL", 0.25)  # وقف متحرك من القمة بعد TP1
    MAX_OPEN = int(env_f("MAX_OPEN", 5))
    DAILY_LOSS_LIMIT = env_f("DAILY_LOSS_LIMIT_USD", 30)
    MAX_HOLD_HOURS = env_f("MAX_HOLD_HOURS", 6)

    # قاعدة الموت
    GRACE_HOURS = env_f("GRACE_HOURS", 48)
    PIPE_GRACE_HOURS = env_f("PIPE_GRACE_HOURS", 96)

    # X (اختياري ومدفوع)
    X_DAILY_BUDGET_USD = env_f("X_DAILY_BUDGET_USD", 3)
    X_COST_PER_READ = env_f("X_COST_PER_READ", 0.005)

    # GeckoTerminal: أقل فاصل بين طلبين (ثواني)
    GT_GAP = env_f("GT_GAP", 5.0)

    # السلسلة (الصقر/الصياد/المحلل/الحاكم/القناص)
    HUNTER_MULT = env_f("HUNTER_MULT", 6.0)
    HUNTER_MIN_USD = env_f("HUNTER_MIN_USD", 20)
    HUNTER_MAX_USD = env_f("HUNTER_MAX_USD", 300)
    MAX_WALLETS = int(env_f("MAX_WALLETS", 25))
    APPROVE_POINTS = env_f("APPROVE_POINTS", 5)

    # تقرير السكان الدوري على تلقرام (بالدقايق). 0 = مطفي
    SCAN_REPORT_MIN = env_f("SCAN_REPORT_MIN", 10)


DEX = "https://api.dexscreener.com"
GT = "https://api.geckoterminal.com/api/v2"
RUGCHECK = "https://api.rugcheck.xyz/v1"
X_API = "https://api.x.com/2"
ELON_ID = "44196397"
TRUMP_ID = "25073877"

SOL = "So11111111111111111111111111111111111111112"
STABLES = {
    SOL,
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}

BASE_AGENTS = ["scanner", "pipeline"]
X_AGENTS = ["x:elonmusk", "x:realDonaldTrump", "scout:ca", "scout:narrative"]
PRIORITY = {"scanner": 0, "pipeline": 2}  # الباقي = 1

STATIC_KEYS = {"no_price", "no_age", "too_young", "too_old", "low_liq", "no_mcap", "liq_pct", "no_social_link"}
ENTRY_KEYS = {"buys5m", "ratio", "rise_low", "rise_high"}
REASON_AR = {
    "too_young": "صغيرة جداً", "too_old": "قديمة", "low_liq": "سيولة قليلة",
    "liq_pct": "سيولة/قيمة سوقية ضعيفة", "no_social_link": "بدون رابط سوشال",
    "no_price": "بدون سعر", "no_age": "بدون عمر", "no_mcap": "بدون قيمة سوقية",
    "buys5m": "شراء قليل", "ratio": "نسبة شراء/بيع ضعيفة", "rise_low": "صعود ضعيف",
    "rise_high": "صعدت كثير (متأخر)", "risk:max_open": "وصلنا الحد الأقصى للصفقات",
    "risk:holding": "ماسكها أصلاً", "risk:recent": "دخلتها قريب",
    "risk:daily_loss": "حد الخسارة اليومي", "risk:agent_dead": "الايجنت ميت",
    "rug:unavailable": "RugCheck ما رد", "rug:rugged": "rugged",
    "rug:mint_authority": "mint authority مفتوحة", "rug:freeze_authority": "freeze authority مفتوحة",
    "rug:danger": "خطر danger",
}

CSV_FIELDS = ["time", "type", "agent", "coin", "mint", "price",
              "liquidity", "mcap", "reason", "pnl_usd"]

STOPWORDS = set("""
this that with from have will your about they them their there what when where which who whom
been being were more most much many some very just like also into over only then than such
make made going gonna coming back next last first other every even still would could should
people world today time year years good great best new now here said says say get got
""".split())


# ----------------------------------------------------------------------------
# أدوات مساعدة
# ----------------------------------------------------------------------------
def fnum(x, d=0.0):
    try:
        if x is None:
            return d
        return float(x)
    except (TypeError, ValueError):
        return d


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def short(addr):
    addr = addr or ""
    return addr[:4] + "…" + addr[-4:] if len(addr) > 10 else addr


def extract_addresses(text):
    return re.findall(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b", text or "")


def extract_keywords(text):
    """كلمات مفتاحية خشنة من تغريدة: cashtags/hashtags ثم كلمات بين علامات اقتباس ثم كلمات مميزة."""
    text = text or ""
    out = []
    for t in re.findall(r"[$#]([A-Za-z0-9_]{2,20})", text):
        out.append(t)
    for t in re.findall(r"[\"“']([A-Za-z0-9 ]{3,20})[\"”']", text):
        out.append(t.strip())
    for w in re.findall(r"[A-Za-z]{4,15}", text):
        if w.lower() not in STOPWORDS:
            out.append(w)
    seen, res = set(), []
    for k in out:
        if k.lower() not in seen:
            seen.add(k.lower())
            res.append(k)
    return res[:5]


def pair_info(pair):
    liq = fnum((pair.get("liquidity") or {}).get("usd"))
    mcap = fnum(pair.get("marketCap")) or fnum(pair.get("fdv"))
    m5 = (pair.get("txns") or {}).get("m5") or {}
    info = pair.get("info") or {}
    ms = pair.get("pairCreatedAt")
    age = (time.time() * 1000 - fnum(ms)) / 60000.0 if ms else None
    return {
        "sym": (pair.get("baseToken") or {}).get("symbol", "?"),
        "mint": (pair.get("baseToken") or {}).get("address", ""),
        "price": fnum(pair.get("priceUsd")),
        "liq": liq,
        "mcap": mcap,
        "age": age,
        "buys": int(fnum(m5.get("buys"))),
        "sells": int(fnum(m5.get("sells"))),
        "rise": fnum((pair.get("priceChange") or {}).get("m5")),
        "social": bool(info.get("socials") or info.get("websites")),
    }


def parse_trades(d):
    out = []
    for it in (d or {}).get("data", []):
        a = it.get("attributes", {})
        kind = a.get("kind")
        if kind not in ("buy", "sell"):
            continue
        price = fnum(a.get("price_to_in_usd")) if kind == "buy" else fnum(a.get("price_from_in_usd"))
        out.append({
            "ts": parse_iso(a.get("block_timestamp")),
            "wallet": a.get("tx_from_address"),
            "kind": kind,
            "usd": fnum(a.get("volume_in_usd")),
            "price": price,
            "tx": (a.get("tx_hash") or "")[:12],
        })
    out.sort(key=lambda t: t["ts"])
    return out


class Http:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": "memebot-paper/1.0"})
        self.backoff = {}

    def get(self, url, params=None, headers=None, timeout=10):
        host = url.split("/")[2]
        if time.time() < self.backoff.get(host, 0):
            return None
        try:
            r = self.s.get(url, params=params, headers=headers, timeout=timeout)
        except Exception as e:  # لا نطبع الرابط كامل عشان ما يتسرب التوكن
            log.warning("GET %s failed: %s", host, type(e).__name__)
            return None
        if r.status_code == 429:
            self.backoff[host] = time.time() + 30
            log.warning("429 from %s - pausing 30s", host)
            return None
        if r.status_code != 200:
            log.warning("GET %s -> HTTP %s", host, r.status_code)
            return None
        try:
            return r.json()
        except ValueError:
            return None


def default_state():
    return {
        "agents": {}, "positions": [], "watch": {}, "pools": {}, "wallets": {},
        "hunter_reports": [], "approved": {}, "rejected": {}, "follow": {},
        "entered": {}, "day": {"date": "", "pnl": 0.0},
        "x": {"day": "", "spent": 0.0, "since": {}, "tags": {}, "notified": False},
        "tg_offset": 0, "sessions": 0,
    }


def load_state(path):
    st = default_state()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            for k, v in saved.items():
                st[k] = v
        except (OSError, ValueError):
            log.warning("state.json تالف، نبدأ من جديد")
    for k, v in default_state().items():
        st.setdefault(k, v)
    return st


# ----------------------------------------------------------------------------
# البوت
# ----------------------------------------------------------------------------
class Bot:
    def __init__(self, state_path="state.json", csv_path="trades_log.csv", tg=True):
        self.state_path = state_path
        self.csv_path = csv_path
        self.http = Http()
        self.tg_on = bool(tg and Cfg.TG_TOKEN and Cfg.TG_CHAT)
        self.state = load_state(state_path)
        self.gtq = deque()
        self.last_gt = 0.0
        self.rug_cache = {}
        self.skip_seen = set()
        self.stop = False
        self.dex_ok = False
        self.last_entry_ts = time.time()
        self.counters = {"pools": 0, "early": 0, "hunted": 0, "analyzed": 0}
        self.skip_counts = {}
        self.scan_checked = set()
        self.period_seen = set()
        self.seen_ok = {"safety": set(), "entry": set(), "risk": set(), "rug": set()}
        self.near = {}
        self.hunt_notes = []
        self.n = {}
        self.ensure_agents()

    # ---------- حالة وسجل ----------
    def ensure_agents(self):
        names = list(BASE_AGENTS) + (X_AGENTS if Cfg.X_BEARER else [])
        now = time.time()
        for n in names:
            self.state["agents"].setdefault(n, {
                "alive": True, "born": now, "window_start": now,
                "window_pnl": 0.0, "window_trades": 0, "total_pnl": 0.0, "trades": 0, "wins": 0})

    def agent_alive(self, name):
        a = self.state["agents"].get(name)
        return bool(a and a["alive"])

    def save(self):
        self.prune()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False)
        os.replace(tmp, self.state_path)

    def prune(self):
        st, now = self.state, time.time()
        st["pools"] = {k: v for k, v in st["pools"].items() if now - v.get("created", 0) < 24 * 3600}
        st["entered"] = {k: v for k, v in st["entered"].items() if now - v < 24 * 3600}
        st["hunter_reports"] = [r for r in st["hunter_reports"] if now - r["ts"] < 3 * 86400][-100:]
        if len(st["wallets"]) > 3000:
            keep = sorted(st["wallets"].items(), key=lambda kv: kv[1].get("last", 0), reverse=True)[:2500]
            st["wallets"] = dict(keep)
            for a in st["approved"]:
                st["wallets"].setdefault(a, {"coins": {}, "last": now})
        st["rejected"] = dict(list(st["rejected"].items())[-300:])

    def rec(self, typ, agent="", coin="", mint="", price=0.0, liq=0.0, mcap=0.0, reason="", pnl=0.0):
        new = not os.path.exists(self.csv_path)
        with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(CSV_FIELDS)
            w.writerow([iso(time.time()), typ, agent, coin, mint, f"{price:.10g}",
                        f"{liq:.0f}", f"{mcap:.0f}", reason, f"{pnl:.4f}"])

    def bump(self, k, v=1):
        self.n[k] = self.n.get(k, 0) + v

    def skip(self, i, reason, agent=""):
        rk = reason.split("(")[0]
        pk = (i["mint"], rk)
        if pk not in self.period_seen:  # نعد كل عملة مرة وحدة لكل سبب في الفترة
            self.period_seen.add(pk)
            self.skip_counts[rk] = self.skip_counts.get(rk, 0) + 1
            if rk in ENTRY_KEYS:
                self.near[i["mint"]] = (i["sym"], reason)
        key = (i["mint"], rk)
        if key in self.skip_seen:
            return
        self.skip_seen.add(key)
        log.info("✗ %s: %s", i["sym"], reason)
        self.rec("SKIP", agent, i["sym"], i["mint"], i["price"], i["liq"], i["mcap"], reason)

    # ---------- تلقرام ----------
    def notify(self, text):
        log.info("TG> %s", text.replace("\n", " | ")[:160])
        if not self.tg_on:
            return
        try:
            self.http.s.post(
                f"https://api.telegram.org/bot{Cfg.TG_TOKEN}/sendMessage",
                json={"chat_id": Cfg.TG_CHAT, "text": text[:4000]}, timeout=8)
        except Exception as e:
            log.warning("telegram send failed: %s", type(e).__name__)

    def tg_poll(self):
        if not self.tg_on:
            return
        d = self.http.get(f"https://api.telegram.org/bot{Cfg.TG_TOKEN}/getUpdates",
                          params={"offset": self.state["tg_offset"], "timeout": 0})
        if not d:
            return
        for u in d.get("result", []):
            self.state["tg_offset"] = u["update_id"] + 1
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != str(Cfg.TG_CHAT):
                continue
            reply = self.handle_cmd(msg.get("text", ""))
            if reply:
                self.notify(reply)

    def handle_cmd(self, text):
        parts = (text or "").strip().split()
        if not parts:
            return None
        cmd = parts[0].split("@")[0].lower()
        if cmd in ("/start", "/help"):
            return "الأوامر: /status /wallets /agents /revive <agent>"
        if cmd == "/status":
            return self.status_text()
        if cmd == "/wallets":
            return self.wallets_text()
        if cmd == "/agents":
            return self.agents_text()
        if cmd == "/revive" and len(parts) > 1:
            a = self.state["agents"].get(parts[1])
            if not a:
                return "ما لقيت هذا الايجنت. الموجودين: " + ", ".join(self.state["agents"])
            a.update({"alive": True, "window_start": time.time(), "window_pnl": 0.0, "window_trades": 0})
            return f"✅ رجّعت الايجنت {parts[1]} بنافذة جديدة"
        return None

    def day(self):
        d = self.state["day"]
        if d["date"] != today():
            d["date"], d["pnl"] = today(), 0.0
        return d

    def status_text(self):
        s = self.state
        lines = ["📊 الحالة", f"صفقات مفتوحة: {len(s['positions'])}"]
        for p in s["positions"][:10]:
            last = p.get("last", p["entry_ref"])
            lines.append(f"• {p['sym']} ({p['agent']}) {(last / p['entry_ref'] - 1) * 100:+.0f}%")
        lines.append(f"ربح اليوم: ${self.day()['pnl']:+.2f}")
        lines.append(f"قائمة المراقبة: {len(s['watch'])} عملة")
        lines.append("الايجنتات: " + " ".join(
            f"{n}{'✅' if a['alive'] else '☠️'}" for n, a in s["agents"].items()))
        return "\n".join(lines)

    def agents_text(self):
        lines = ["🧠 الايجنتات"]
        for n, a in self.state["agents"].items():
            lines.append(f"{'✅' if a['alive'] else '☠️'} {n}: صفقات {a['trades']} | فوز {a['wins']} | "
                         f"النافذة ${a['window_pnl']:+.2f} | الكل ${a['total_pnl']:+.2f}")
        return "\n".join(lines)

    def wallets_text(self):
        s = self.state
        lines = [f"👑 المحافظ الموافق عليها ({len(s['approved'])}/{Cfg.MAX_WALLETS})"]
        for w, a in list(s["approved"].items())[:15]:
            f = s["follow"].get(w, {"trades": 0, "pnl": 0.0})
            lines.append(f"• {short(w)} نقاط {a['points']:.0f} | متوسط x{a['avg']:.1f} | "
                         f"تتبعنا {f['trades']} صفقة ${f['pnl']:+.2f}")
        lines.append(f"محافظ تحت المراقبة: {len(s['wallets'])} | مرفوضة: {len(s['rejected'])}")
        return "\n".join(lines)

    # ---------- جلب البيانات ----------
    def fetch_pairs(self, mints):
        out, self.dex_ok = {}, False
        for i in range(0, len(mints), 30):
            data = self.http.get(f"{DEX}/tokens/v1/solana/{','.join(mints[i:i + 30])}")
            if not isinstance(data, list):
                continue
            self.dex_ok = True
            for p in data:
                m = (p.get("baseToken") or {}).get("address")
                if not m:
                    continue
                liq = fnum((p.get("liquidity") or {}).get("usd"))
                if m not in out or liq > fnum((out[m].get("liquidity") or {}).get("usd")):
                    out[m] = p
        return out

    def dex_search(self, q):
        d = self.http.get(f"{DEX}/latest/dex/search", params={"q": q})
        if not d:
            return []
        return [p for p in d.get("pairs", []) if p.get("chainId") == "solana"]

    # ---------- فلتر الأمان (Safety) ----------
    def check_static(self, i):
        if i["price"] <= 0:
            return False, "no_price"
        if i["age"] is None:
            return False, "no_age"
        if i["age"] < Cfg.AGE_MIN_MIN:
            return False, f"too_young({i['age']:.1f}m)"
        if i["age"] > Cfg.AGE_MAX_MIN:
            return False, f"too_old({i['age']:.0f}m)"
        if i["liq"] < Cfg.MIN_LIQ_USD:
            return False, f"low_liq(${i['liq']:,.0f})"
        if i["mcap"] <= 0:
            return False, "no_mcap"
        if i["liq"] / i["mcap"] < Cfg.MIN_LIQ_PCT:
            return False, f"liq_pct({i['liq'] / i['mcap']:.1%})"
        if not i["social"]:
            return False, "no_social_link"
        return True, ""

    def check_rugcheck(self, mint):
        c = self.rug_cache.get(mint)
        if c and time.time() - c[0] < 1800:
            return c[1], c[2]
        d = self.http.get(f"{RUGCHECK}/tokens/{mint}/report", timeout=12)
        if not isinstance(d, dict):
            return False, "rug:unavailable"  # ما نخزنه عشان نعيد المحاولة
        ok, reason = True, ""
        if d.get("rugged"):
            ok, reason = False, "rug:rugged"
        elif d.get("mintAuthority"):
            ok, reason = False, "rug:mint_authority"
        elif d.get("freezeAuthority"):
            ok, reason = False, "rug:freeze_authority"
        else:
            for r in d.get("risks") or []:
                if str(r.get("level", "")).lower() == "danger":
                    ok, reason = False, f"rug:danger({r.get('name', '?')})"
                    break
        self.rug_cache[mint] = (time.time(), ok, reason)
        return ok, reason

    # ---------- شروط الدخول (Entry) ----------
    def check_entry(self, i):
        if i["buys"] < Cfg.MIN_BUYS_5M:
            return False, f"buys5m({i['buys']}<{Cfg.MIN_BUYS_5M:.0f})"
        ratio = i["buys"] / i["sells"] if i["sells"] else float(i["buys"])
        if ratio < Cfg.BUY_SELL_RATIO:
            return False, f"ratio({ratio:.2f}<{Cfg.BUY_SELL_RATIO})"
        if i["rise"] < Cfg.RISE_MIN:
            return False, f"rise_low({i['rise']:.0f}%)"
        if i["rise"] > Cfg.RISE_MAX:
            return False, f"rise_high({i['rise']:.0f}%)"
        return True, ""

    # ---------- المخاطرة (Risk) ----------
    def risk_gate(self, agent, mint):
        if not self.agent_alive(agent):
            return False, "risk:agent_dead"
        if any(p["mint"] == mint for p in self.state["positions"]):
            return False, "risk:holding"
        if time.time() - self.state["entered"].get(mint, 0) < 6 * 3600:
            return False, "risk:recent"
        if len(self.state["positions"]) >= Cfg.MAX_OPEN:
            return False, "risk:max_open"
        if self.day()["pnl"] <= -Cfg.DAILY_LOSS_LIMIT:
            return False, "risk:daily_loss"
        return True, ""

    # ---------- المراقبة ----------
    def add_watch(self, mint, agent, sym="?", hint="", wallet=None):
        if not mint or mint in STABLES or not self.agent_alive(agent):
            return False
        W = self.state["watch"]
        if mint in W:
            cur = W[mint]
            if PRIORITY.get(agent, 1) > PRIORITY.get(cur["agent"], 1):
                cur["agent"] = agent
                cur["hint"] = hint
            if wallet and not cur.get("wallet"):
                cur["wallet"] = wallet
            return False
        if time.time() - self.state["entered"].get(mint, 0) < 6 * 3600:
            return False
        if len(W) >= 80:
            oldest = min(W, key=lambda m: W[m]["added"])
            del W[oldest]
        W[mint] = {"agent": agent, "sym": sym, "hint": hint, "added": time.time(), "wallet": wallet}
        self.bump("added:" + agent)
        return True

    def touch_pool_price(self, mint, price):
        """يحدّث آخر سعر معروف للعملة في سجل الـ pools (يستخدمه الصياد والمحلل)."""
        if price <= 0:
            return
        for p in self.state["pools"].values():
            if p["mint"] == mint:
                p["last_price"] = price

    def task_watch(self):
        W = self.state["watch"]
        if not W:
            return
        mints = list(W.keys())[:60]
        pairs = self.fetch_pairs(mints)
        now = time.time()
        for mint in mints:
            w = W.get(mint)
            pair = pairs.get(mint)
            if not w:
                continue
            if not pair:
                if self.dex_ok and now - w["added"] > 15 * 60:
                    del W[mint]
                continue
            i = pair_info(pair)
            self.scan_checked.add(mint)
            self.touch_pool_price(mint, i["price"])
            if i["age"] is not None and i["age"] > Cfg.AGE_MAX_MIN:
                self.skip(i, f"too_old({i['age']:.0f}m)", w["agent"])
                del W[mint]
                continue
            ok, reason = self.check_static(i)
            if not ok:
                self.skip(i, reason, w["agent"])
                continue
            self.seen_ok["safety"].add(mint)
            ok, reason = self.check_entry(i)
            if not ok:
                self.skip(i, reason, w["agent"])
                continue
            self.seen_ok["entry"].add(mint)
            ok, reason = self.risk_gate(w["agent"], mint)
            if not ok:
                self.skip(i, reason, w["agent"])
                if reason in ("risk:agent_dead", "risk:holding", "risk:recent"):
                    del W[mint]
                continue
            self.seen_ok["risk"].add(mint)
            ok, reason = self.check_rugcheck(mint)  # آخر خطوة عشان نوفر الطلبات
            if not ok:
                self.skip(i, reason, w["agent"])
                if reason != "rug:unavailable":
                    del W[mint]
                continue
            self.seen_ok["rug"].add(mint)
            self.open_position(mint, i, w)
            del W[mint]

    # ---------- الصفقات ----------
    def open_position(self, mint, i, w):
        price = i["price"]
        eff = price * (1 + Cfg.SLIPPAGE)
        qty = Cfg.TRADE_USD * (1 - Cfg.FEE) / eff
        pos = {
            "id": f"{mint[:6]}-{int(time.time())}", "mint": mint, "sym": i["sym"], "agent": w["agent"],
            "wallet": w.get("wallet"), "entry_ts": time.time(), "entry_ref": price,
            "qty0": qty, "qty": qty, "cost": Cfg.TRADE_USD, "peak": price, "tp1": False,
            "realized": 0.0, "missing": 0, "last": price,
        }
        self.state["positions"].append(pos)
        self.state["entered"][mint] = time.time()
        self.last_entry_ts = time.time()
        self.bump("entries")
        self.rec("ENTRY", w["agent"], i["sym"], mint, price, i["liq"], i["mcap"],
                 f"{w.get('hint', '')} slip={Cfg.SLIPPAGE:.0%} fee={Cfg.FEE:.0%}")
        self.notify(f"🟢 دخول (محاكاة) {i['sym']}\nالايجنت: {w['agent']}"
                    f"{' | ' + w['hint'] if w.get('hint') else ''}\n"
                    f"السعر: {price:.8g} | السيولة: ${i['liq']:,.0f} | القيمة السوقية: ${i['mcap']:,.0f}\n"
                    f"المبلغ: ${Cfg.TRADE_USD:g}")
        return pos

    def credit(self, agent, pnl):
        a = self.state["agents"].get(agent)
        if a:
            a["window_pnl"] += pnl
            a["total_pnl"] += pnl
        self.day()["pnl"] += pnl

    def sell(self, pos, qty_sold, price, typ, reason):
        qty_sold = min(qty_sold, pos["qty"])
        proceeds = qty_sold * price * (1 - Cfg.SLIPPAGE) * (1 - Cfg.FEE)
        pnl = proceeds - pos["cost"] * qty_sold / pos["qty0"]
        pos["qty"] -= qty_sold
        pos["realized"] += pnl
        self.credit(pos["agent"], pnl)
        self.rec(typ, pos["agent"], pos["sym"], pos["mint"], price, 0, 0, reason, pnl)
        if typ == "TP1":
            self.bump("tp1")
        return pnl

    def finalize(self, pos):
        if pos in self.state["positions"]:
            self.state["positions"].remove(pos)
        a = self.state["agents"].get(pos["agent"])
        if a:
            a["trades"] += 1
            a["window_trades"] = a.get("window_trades", 0) + 1
            a["wins"] += 1 if pos["realized"] > 0 else 0
        w = pos.get("wallet")
        if w:
            f = self.state["follow"].setdefault(w, {"trades": 0, "pnl": 0.0})
            f["trades"] += 1
            f["pnl"] += pos["realized"]
            if f["trades"] >= 2 and f["pnl"] < 0 and w in self.state["approved"]:
                del self.state["approved"][w]
                self.bump("gov_revoked")
                self.notify(f"👑 الحاكم سحب الموافقة عن المحفظة {short(w)} "
                            f"(خسّرتنا ${f['pnl']:.2f} في {f['trades']} صفقات)")
        self.bump("exits")
        self.bump("wins" if pos["realized"] > 0 else "losses")
        icon = "✅" if pos["realized"] > 0 else "🔴"
        self.notify(f"{icon} خروج {pos['sym']} ({pos['agent']})\nالنتيجة: ${pos['realized']:+.2f}")

    def manage_positions(self, prices):
        now = time.time()
        for pos in list(self.state["positions"]):
            price = prices.get(pos["mint"])
            if not price or price <= 0:
                pos["missing"] += 1
                if pos["missing"] >= 36:  # ~3 دقايق بدون سعر = سحب سيولة
                    self.sell(pos, pos["qty"], 0.0, "EXIT", "no_price_rug")
                    self.finalize(pos)
                continue
            pos["missing"], pos["last"] = 0, price
            pos["peak"] = max(pos["peak"], price)
            ref = pos["entry_ref"]
            if not pos["tp1"] and price <= ref * (1 - Cfg.STOP_LOSS):
                self.sell(pos, pos["qty"], price, "EXIT", f"stop_loss -{Cfg.STOP_LOSS:.0%}")
                self.finalize(pos)
            elif not pos["tp1"] and price >= ref * Cfg.TP1_MULT:
                pos["tp1"] = True
                pnl = self.sell(pos, pos["qty0"] * 0.5, price, "TP1", f"x{Cfg.TP1_MULT:g}")
                self.notify(f"💰 جني نص الكمية {pos['sym']} عند x{Cfg.TP1_MULT:g} — ${pnl:+.2f}")
            elif pos["tp1"] and price <= pos["peak"] * (1 - Cfg.TRAIL):
                self.sell(pos, pos["qty"], price, "EXIT", f"trailing -{Cfg.TRAIL:.0%}")
                self.finalize(pos)
            elif now - pos["entry_ts"] > Cfg.MAX_HOLD_HOURS * 3600:
                self.sell(pos, pos["qty"], price, "EXIT", "timeout")
                self.finalize(pos)

    def task_prices(self):
        if not self.state["positions"]:
            return
        mints = list({p["mint"] for p in self.state["positions"]})
        pairs = self.fetch_pairs(mints)
        if not self.dex_ok:  # الـ API واقع، لا نحكم على الصفقات
            return
        self.manage_positions({m: fnum(p.get("priceUsd")) for m, p in pairs.items()})

    # ---------- طابور GeckoTerminal ----------
    def enqueue_gt(self, key, fn):
        if len(self.gtq) > 30 or any(k == key for k, _ in self.gtq):
            return
        self.gtq.append((key, fn))

    def run_gt(self):
        if not self.gtq or time.time() - self.last_gt < Cfg.GT_GAP:
            return
        _, fn = self.gtq.popleft()
        self.last_gt = time.time()
        try:
            fn()
        except Exception:
            log.exception("GT job failed")

    def task_discover(self):
        if not (self.agent_alive("scanner") or self.agent_alive("pipeline")):
            return
        for page in (1, 2, 3):
            self.enqueue_gt(f"new:{page}", lambda p=page: self.job_new_pools(p))

    def register_pool(self, pool, mint, sym, created, price, liq):
        P = self.state["pools"]
        p = P.get(pool)
        if p is None:
            p = P[pool] = {"mint": mint, "sym": sym, "created": created, "first_price": price,
                           "last_price": price, "first_seen": time.time(), "liq": liq,
                           "early": [], "early_done": False, "early_partial": False,
                           "trades_ts": 0, "wm": 0, "wm_tx": [], "hunted": False}
            self.counters["pools"] += 1
            self.bump("pools")
        else:
            if price > 0:
                p["last_price"] = price
            p["liq"] = liq
        return p

    def job_new_pools(self, page):
        d = self.http.get(f"{GT}/networks/solana/new_pools", params={"page": page})
        if not d:
            return
        for it in d.get("data", []):
            a = it.get("attributes", {})
            base = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
            mint = base.split("_", 1)[1] if "_" in base else base
            pool = a.get("address") or (it.get("id", "").split("_", 1)[-1])
            if not mint or not pool or mint in STABLES:
                continue
            created = parse_iso(a.get("pool_created_at"))
            sym = (a.get("name") or "?").split(" / ")[0].strip()
            liq = fnum(a.get("reserve_in_usd"))
            self.register_pool(pool, mint, sym, created, fnum(a.get("base_token_price_usd")), liq)
            age_min = (time.time() - created) / 60 if created else 999
            if age_min <= Cfg.AGE_MAX_MIN and liq >= Cfg.MIN_LIQ_USD * 0.5:
                self.add_watch(mint, "scanner", sym, hint="new pool")

    def task_trades(self):
        if not self.agent_alive("pipeline"):
            return
        now = time.time()
        fresh = [(k, p) for k, p in self.state["pools"].items()
                 if 60 <= now - p["created"] <= Cfg.AGE_MAX_MIN * 60]
        fresh.sort(key=lambda kv: kv[1]["trades_ts"])
        for pool, p in fresh[:2]:
            if now - p["trades_ts"] >= 25:
                self.enqueue_gt(f"tr:{pool}", lambda pl=pool: self.job_trades(pl))

    def job_trades(self, pool):
        p = self.state["pools"].get(pool)
        d = self.http.get(f"{GT}/networks/solana/pools/{pool}/trades")
        if d is None or not p:
            return
        p["trades_ts"] = time.time()
        self.ingest_trades(pool, parse_trades(d))

    # ---------- السلسلة: الصقر (يسجل المبكرين) ----------
    def touch_wallet(self, w):
        W = self.state["wallets"]
        if w not in W:
            W[w] = {"coins": {}, "last": time.time(), "first_seen": time.time()}
        return W[w]

    def apply_trade(self, w, mint, pool, t):
        wal = self.state["wallets"].get(w)
        if wal is None:
            return
        c = wal["coins"].setdefault(mint, {"buy_usd": 0.0, "sell_usd": 0.0, "pxw": 0.0,
                                           "first_ts": t["ts"], "pool": pool})
        if t["kind"] == "buy":
            c["buy_usd"] += t["usd"]
            c["pxw"] += t["price"] * t["usd"]
        else:
            c["sell_usd"] += t["usd"]
        wal["last"] = max(wal.get("last", 0), t["ts"])

    def ingest_trades(self, pool, trades):
        p = self.state["pools"].get(pool)
        if not p or not trades:
            return
        mint = p["mint"]
        if not p["early_done"]:
            seen, early = set(), []
            for t in trades:
                if t["kind"] == "buy" and t["wallet"] and t["wallet"] not in seen:
                    seen.add(t["wallet"])
                    early.append({"wallet": t["wallet"], "usd": t["usd"], "price": t["price"], "ts": t["ts"]})
                    if len(early) >= 15:
                        break
            p["early"], p["early_done"] = early, True
            p["early_partial"] = not (trades[0]["ts"] - p["created"] <= 180)
            for e in early:
                self.touch_wallet(e["wallet"])
            self.counters["early"] += len(early)
            self.bump("early_pools")
            self.bump("early_wallets", len(early))
        wm, wm_tx = p["wm"], set(p["wm_tx"])
        new = [t for t in trades if t["ts"] > wm or (t["ts"] == wm and t["tx"] not in wm_tx)]
        for t in new:
            if t["wallet"]:
                self.apply_trade(t["wallet"], mint, pool, t)
        top = max(t["ts"] for t in trades)
        p["wm"], p["wm_tx"] = top, [t["tx"] for t in trades if t["ts"] == top]
        self.sniper_check(p, trades)

    # ---------- القناص ----------
    def sniper_check(self, p, trades):
        if not self.agent_alive("pipeline") or not self.state["approved"]:
            return
        now = time.time()
        if now - p["created"] > Cfg.AGE_MAX_MIN * 60:
            return
        for t in trades:
            w = t["wallet"]
            if t["kind"] == "buy" and w in self.state["approved"] and now - t["ts"] <= 600:
                if self.add_watch(p["mint"], "pipeline", p["sym"], hint=f"محفظة {short(w)}", wallet=w):
                    self.notify(f"🎯 القناص: المحفظة {short(w)} اشترت {p['sym']} — ندخلها على الفلاتر")
                break

    # ---------- الصياد ----------
    def task_hunter(self):
        if not self.agent_alive("pipeline"):
            return
        now = time.time()
        cand = [(k, p) for k, p in self.state["pools"].items()
                if not p["hunted"] and p["early"] and 3600 <= now - p["created"] <= 24 * 3600]
        if not cand:
            return
        pairs = self.fetch_pairs([p["mint"] for _, p in cand[:30]])
        for pool, p in cand[:30]:
            pair = pairs.get(p["mint"])
            if not pair:
                continue
            price = fnum(pair.get("priceUsd"))
            if price > 0:
                p["last_price"] = price
            if p["first_price"] <= 0 or price / p["first_price"] < Cfg.HUNTER_MULT:
                continue
            mult = price / p["first_price"]
            first3 = [e["wallet"] for e in p["early"][:3]]
            cands = [e["wallet"] for e in p["early"][3:]
                     if Cfg.HUNTER_MIN_USD <= e["usd"] <= Cfg.HUNTER_MAX_USD
                     and e["price"] <= p["first_price"] * 2.0]
            p["hunted"] = True
            self.state["hunter_reports"].append({"pool": pool, "mint": p["mint"], "sym": p["sym"],
                                                 "mult": mult, "first3": first3, "cands": cands, "ts": now})
            self.counters["hunted"] += 1
            self.bump("hunted")
            self.hunt_notes.append(f"{p['sym']} x{mult:.1f}")
            self.enqueue_gt(f"hunt:{pool}", lambda pl=pool: self.job_trades(pl))
            sold3 = sum(1 for w in first3
                        if (self.state["wallets"].get(w, {}).get("coins", {}).get(p["mint"], {}).get("sell_usd", 0) > 0))
            self.notify(f"🏹 الصياد: {p['sym']} طلعت x{mult:.1f}\n"
                        f"أول 3 مشترين (غالباً مطور/بندلر): باع منهم {sold3}\n"
                        f"محافظ صغيرة مرشحة: {len(cands)}"
                        f"{' (بيانات جزئية)' if p['early_partial'] else ''}")

    # ---------- المحلل ----------
    def analyze_wallet(self, w):
        wal = self.state["wallets"].get(w)
        if not wal:
            return None
        last = {}
        for p in self.state["pools"].values():
            if p["last_price"] > 0:
                last[p["mint"]] = p["last_price"]
        mults, sold_profit = [], False
        for mint, c in wal["coins"].items():
            if c["buy_usd"] <= 0:
                continue
            if c["sell_usd"] > 0:
                mult = c["sell_usd"] / c["buy_usd"]
                sold_profit = sold_profit or mult > 1.0
            else:
                avgp = c["pxw"] / c["buy_usd"]
                lp = last.get(mint, 0)
                if avgp <= 0 or lp <= 0:
                    continue
                mult = lp / avgp
            mults.append(mult)
        wins = [m for m in mults if m >= 2.0]
        losses = len([m for m in mults if m < 0.5])
        avg = sum(wins) / len(wins) if wins else 0.0
        passed = len(wins) >= 2 and sold_profit and avg >= 3.0
        return {"wins": len(wins), "avg": avg, "sold_profit": sold_profit, "losses": losses,
                "n": len(mults), "pass": passed}

    def task_analyst(self):
        if not self.agent_alive("pipeline"):
            return
        cands = []
        for r in self.state["hunter_reports"]:
            for w in r["cands"]:
                if w not in cands:
                    cands.append(w)
        for w in cands[:200]:
            res = self.analyze_wallet(w)
            if res:
                self.counters["analyzed"] += 1
                self.bump("analyzed")
                self.governor_decide(w, res)

    # ---------- الحاكم ----------
    def governor_decide(self, w, res):
        S = self.state
        points = (2 * res["wins"] + (2 if res["avg"] >= 5 else 1 if res["avg"] >= 3 else 0)
                  + (2 if res["sold_profit"] else 0) - 3 * res["losses"])
        if res["pass"] and points >= Cfg.APPROVE_POINTS:
            if w in S["approved"]:
                S["approved"][w].update({"points": points, "avg": res["avg"]})
                return "kept"
            if len(S["approved"]) >= Cfg.MAX_WALLETS:
                return "full"
            S["approved"][w] = {"points": points, "avg": res["avg"], "since": time.time()}
            S["rejected"].pop(w, None)
            self.bump("gov_approved")
            self.rec("WALLET", "pipeline", "", w, 0, 0, 0, f"approved points={points} avg=x{res['avg']:.1f}")
            self.notify(f"👑 الحاكم وافق على محفظة {short(w)}\nنقاط {points:.0f} | رابحة {res['wins']} عملات | "
                        f"متوسط x{res['avg']:.1f}")
            return "approved"
        if w in S["approved"] and points < 2:
            del S["approved"][w]
            self.bump("gov_revoked")
            self.notify(f"👑 الحاكم سحب الموافقة عن {short(w)} (نقاطها نزلت)")
            return "revoked"
        if w not in S["approved"]:
            S["rejected"][w] = {"points": points, "ts": time.time()}
        return "rejected"

    # ---------- الحاكم الأعلى (Reaper) ----------
    def task_reaper(self):
        now = time.time()
        for name, a in self.state["agents"].items():
            if not a["alive"]:
                continue
            grace = (Cfg.PIPE_GRACE_HOURS if name == "pipeline" else Cfg.GRACE_HOURS) * 3600
            if now - a["window_start"] < grace:
                continue
            active = a.get("window_trades", 0) > 0 or any(p["agent"] == name for p in self.state["positions"])
            if a["window_pnl"] > 0:
                self.notify(f"✅ عاش الايجنت {name}: ربح النافذة ${a['window_pnl']:+.2f} — نافذة جديدة")
                a["window_start"], a["window_pnl"], a["window_trades"] = now, 0.0, 0
            elif not active:
                # ما دخل ولا صفقة = ما فيه دليل على فشله (الفلاتر صارمة)، نعطيه نافذة ثانية
                self.notify(f"😴 الايجنت {name} ما دخل ولا صفقة في النافذة — ما أقتله، نافذة جديدة")
                a["window_start"], a["window_pnl"], a["window_trades"] = now, 0.0, 0
            else:
                a["alive"] = False
                self.rec("DEATH", name, reason=f"window_pnl={a['window_pnl']:.2f}", pnl=a["window_pnl"])
                self.notify(f"☠️ مات الايجنت {name}: ربح النافذة ${a['window_pnl']:+.2f} بعد {grace / 3600:g} ساعة\n"
                            f"للإحياء: /revive {name}")
        if self.state["agents"] and not any(a["alive"] for a in self.state["agents"].values()):
            if not self.state.get("all_dead_notified"):
                self.state["all_dead_notified"] = True
                self.notify("⚠️ كل الايجنتات ماتت. البوت يراقب بس ما يدخل. استخدم /revive")
        else:
            self.state["all_dead_notified"] = False

    # ---------- X (اختياري ومدفوع) ----------
    def x_budget_ok(self):
        x = self.state["x"]
        if x["day"] != today():
            x.update({"day": today(), "spent": 0.0, "notified": False})
        if x["spent"] >= Cfg.X_DAILY_BUDGET_USD:
            if not x["notified"]:
                x["notified"] = True
                self.notify(f"⏸ وصلنا سقف X اليومي (${Cfg.X_DAILY_BUDGET_USD:g}). الايجنتات تتوقف لين بكرة.")
            return False
        return True

    def x_get(self, path, params):
        if not Cfg.X_BEARER or not self.x_budget_ok():
            return None
        d = self.http.get(X_API + path, params=params,
                          headers={"Authorization": f"Bearer {Cfg.X_BEARER}"})
        if d is None:
            return None
        n = len(d.get("data") or [])
        self.state["x"]["spent"] += max(n, 1) * Cfg.X_COST_PER_READ
        return d

    def x_tweet_signals(self, agent, tweet):
        ts = parse_iso(tweet.get("created_at"))
        if not ts:
            return 0
        found = 0
        for kw in extract_keywords(tweet.get("text", ""))[:3]:
            pairs = [p for p in self.dex_search(kw) if fnum(p.get("pairCreatedAt")) / 1000 >= ts - 60]
            pairs.sort(key=lambda p: -fnum((p.get("liquidity") or {}).get("usd")))
            for p in pairs[:2]:
                b = p.get("baseToken") or {}
                if b.get("address") and self.add_watch(b["address"], agent, b.get("symbol", "?"), hint=f"تغريدة:{kw}"):
                    found += 1
        return found

    def task_x_user(self, agent, uid):
        if not Cfg.X_BEARER or not self.agent_alive(agent):
            return
        x = self.state["x"]
        since = x["since"].get(agent)
        params = {"max_results": 5, "exclude": "retweets,replies", "tweet.fields": "created_at"}
        if since:
            params["since_id"] = since
        d = self.x_get(f"/users/{uid}/tweets", params)
        tweets = (d or {}).get("data") or []
        if not tweets:
            return
        x["since"][agent] = str(max(int(t["id"]) for t in tweets))
        if not since:  # أول مرة: نسجل نقطة البداية فقط، ما نتداول على تغريدات قديمة
            return
        for t in sorted(tweets, key=lambda t: int(t["id"])):
            n = self.x_tweet_signals(agent, t)
            if n:
                self.notify(f"🐦 {agent}: تغريدة جديدة — أضفت {n} عملة للمراقبة")

    def task_x_elon(self):
        self.task_x_user("x:elonmusk", ELON_ID)

    def task_x_trump(self):
        self.task_x_user("x:realDonaldTrump", TRUMP_ID)

    def task_x_ca(self):
        agent = "scout:ca"
        if not self.agent_alive(agent):
            return
        q = '(pump.fun OR "CA:" OR "contract address") solana -is:retweet lang:en'
        d = self.x_get("/tweets/search/recent", {"query": q, "max_results": 10, "tweet.fields": "created_at"})
        counts = {}
        for t in (d or {}).get("data") or []:
            for a in set(extract_addresses(t.get("text", ""))):
                counts[a] = counts.get(a, 0) + 1
        added = 0
        for a, n in counts.items():
            if n >= 2 or a.endswith("pump"):
                added += 1 if self.add_watch(a, agent, "?", hint=f"ذُكرت {n}x على X") else 0
        if added:
            self.notify(f"🔎 scout:ca: أضفت {added} عنوان للمراقبة")

    def task_x_narrative(self):
        agent = "scout:narrative"
        if not self.agent_alive(agent):
            return
        q = '(memecoin OR "meme coin") (solana OR sol) -is:retweet lang:en'
        d = self.x_get("/tweets/search/recent", {"query": q, "max_results": 10, "tweet.fields": "created_at"})
        batch = {}
        skip = {"sol", "btc", "eth", "usdc", "usdt", "crypto", "memecoin", "solana"}
        for t in (d or {}).get("data") or []:
            for tag in set(re.findall(r"[$#]([A-Za-z0-9_]{2,20})", t.get("text", ""))):
                if tag.lower() not in skip:
                    batch[tag] = batch.get(tag, 0) + 1
        tags = self.state["x"]["tags"]
        for k, n in batch.items():
            tags[k] = tags.get(k, 0) + n
        if len(tags) > 200:
            self.state["x"]["tags"] = dict(sorted(tags.items(), key=lambda kv: -kv[1])[:150])
        added = 0
        for tag, n in batch.items():
            if n < 3:
                continue
            pairs = [p for p in self.dex_search(tag) if 0 < (time.time() * 1000 - fnum(p.get("pairCreatedAt"))) / 60000 <= Cfg.AGE_MAX_MIN]
            pairs.sort(key=lambda p: -fnum((p.get("liquidity") or {}).get("usd")))
            for p in pairs[:1]:
                b = p.get("baseToken") or {}
                if b.get("address") and self.add_watch(b["address"], agent, b.get("symbol", "?"), hint=f"رواية:{tag} x{n}"):
                    added += 1
        if added:
            self.notify(f"📰 scout:narrative: أضفت {added} عملة من الاتجاهات")

    # ---------- مهام دورية ----------
    def task_idle(self):
        if time.time() - self.last_entry_ts >= 900:
            self.rec("NO_SIGNAL", reason=f"watch={len(self.state['watch'])} open={len(self.state['positions'])}")

    def task_summary(self):
        c = self.counters
        if any(c.values()):
            self.notify(f"🦅 الصقر/الصياد/المحلل (آخر 30 دقيقة): عملات جديدة {c['pools']} | مبكرين {c['early']} | "
                        f"صيد {c['hunted']} | محافظ محللة {c['analyzed']} | موافق عليها {len(self.state['approved'])}")
            for k in c:
                c[k] = 0

    def _fmt_reasons(self, pred, top=4):
        items = sorted(((k, n) for k, n in self.skip_counts.items() if pred(k)), key=lambda kv: -kv[1])[:top]
        return " | ".join(f"{REASON_AR.get(k, k)} {n}" for k, n in items)

    def task_scan_report(self):
        n, A, now = self.n.get, self.state["agents"], time.time()
        mins = Cfg.SCAN_REPORT_MIN
        ok = self.seen_ok
        L = [f"🔎 تقرير السرب — آخر {mins:g} دقيقة", ""]

        L.append(f"🛰 Scanner: لقيت {n('pools', 0)} عملة جديدة وحطيت {n('added:scanner', 0)} منها بالمراقبة. "
                 f"المراقبة الآن {len(self.state['watch'])} عملة.")

        rs = self._fmt_reasons(lambda k: k in STATIC_KEYS)
        rg = self._fmt_reasons(lambda k: k.startswith("rug:"))
        L.append(f"🛡 Safety: فحصت {len(self.scan_checked)} عملة، مرّ {len(ok['safety'])}."
                 + (f" رفضت: {rs}." if rs else ""))
        L.append(f"   RugCheck: مرّ {len(ok['rug'])}." + (f" رفضت: {rg}." if rg else ""))

        re_ = self._fmt_reasons(lambda k: k in ENTRY_KEYS)
        near = list(self.near.values())[-3:]
        L.append(f"🎯 Entry: من {len(ok['safety'])} اللي مرّت الأمان، {len(ok['entry'])} قبلتها للدخول."
                 + (f" رفضت: {re_}." if re_ else ""))
        if near:
            L.append("   أقرب وحدة فاتتني: " + "، ".join(f"{s_} ({REASON_AR.get(r.split('(')[0], r)})" for s_, r in near))

        rr = self._fmt_reasons(lambda k: k.startswith("risk:"))
        L.append(f"⚖️ Risk: سمحت لـ {len(ok['risk'])} عملة." + (f" منعت: {rr}." if rr else "")
                 + f" مفتوح {len(self.state['positions'])}/{Cfg.MAX_OPEN}.")
        L.append(f"   صفقات: فتحت {n('entries', 0)} | جنيت TP1 {n('tp1', 0)} | سكّرت {n('exits', 0)} "
                 f"(ربحان {n('wins', 0)} / خسران {n('losses', 0)}) | ربح اليوم ${self.day()['pnl']:+.2f}")

        pipe = A.get("pipeline", {}).get("alive", False)
        if pipe:
            L.append(f"🦅 الصقر: سجّلت المبكرين في {n('early_pools', 0)} عملة ({n('early_wallets', 0)} محفظة). "
                     f"أتابع {len(self.state['wallets'])} محفظة.")
            hn = "، ".join(self.hunt_notes[:5])
            L.append(f"🏹 الصياد: صدت {n('hunted', 0)} عملة طلعت x{Cfg.HUNTER_MULT:g}+" + (f" ({hn})" if hn else "") + ".")
            L.append(f"🧮 المحلل: حللت {n('analyzed', 0)} محفظة.")
            L.append(f"👑 الحاكم: وافقت على {n('gov_approved', 0)} وسحبت {n('gov_revoked', 0)}. "
                     f"المعتمدة الآن {len(self.state['approved'])}/{Cfg.MAX_WALLETS}.")
            L.append(f"🔫 القناص: أضفت {n('added:pipeline', 0)} عملة اشترتها محافظ معتمدة.")
        else:
            L.append("🦅 السلسلة (الصقر→الصياد→المحلل→الحاكم→القناص): متوقفة ☠️ (pipeline ميت)")

        if Cfg.X_BEARER:
            xs = [f"{a}: {n('added:' + a, 0)}" for a in X_AGENTS if a in A]
            L.append("🐦 ايجنتات X (عملات أضافوها): " + " | ".join(xs) + f" | صرفنا اليوم ${self.state['x']['spent']:.2f}")

        rp = []
        for name, a in A.items():
            grace = (Cfg.PIPE_GRACE_HOURS if name == "pipeline" else Cfg.GRACE_HOURS) * 3600
            left = max(0, grace - (now - a["window_start"])) / 3600
            rp.append(f"{name} {'✅' if a['alive'] else '☠️'} ${a['window_pnl']:+.2f} (باقي {left:.0f}س)")
        L.append("☠️ Reaper: " + " | ".join(rp))

        self.notify("\n".join(L))
        self.skip_counts.clear()
        self.scan_checked.clear()
        self.period_seen.clear()
        for v in self.seen_ok.values():
            v.clear()
        self.near.clear()
        self.hunt_notes.clear()
        self.n.clear()

    def task_save(self):
        self.save()

    # ---------- التشغيل ----------
    def start_msgs(self, seconds):
        self.state["sessions"] += 1
        x_line = "مفعّلة" if Cfg.X_BEARER else "مطفية (ما فيه X_BEARER)"
        self.notify(f"🚀 البوت شغال\nالوضع: محاكاة (PAPER)\nمدة الجلسة: {seconds / 60:.0f} دقيقة")
        self.notify("🧠 السرب شغال\n• Scanner → Safety → Entry → Risk\n"
                    "• الصقر → الصياد → المحلل → الحاكم → القناص\n"
                    f"• ايجنتات X (ماسك/ترامب/CA/روايات): {x_line}\n"
                    "• Reaper يراجع الكل ويقتل اللي ما يربح")

    def finish(self):
        self.save()
        self.notify(f"🏁 نهاية الجلسة\nمفتوحة: {len(self.state['positions'])} | ربح اليوم: ${self.day()['pnl']:+.2f}\n"
                    + self.agents_text())

    def run(self, seconds):
        def _stop(*_):
            self.stop = True
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        self.start_msgs(seconds)
        now = time.time()
        end = now + seconds
        tasks = [
            ["prices", 5, now, self.task_prices],
            ["watch", 20, now + 3, self.task_watch],
            ["discover", 90, now, self.task_discover],
            ["trades", 30, now + 20, self.task_trades],
            ["hunter", 600, now + 300, self.task_hunter],
            ["analyst", 600, now + 330, self.task_analyst],
            ["reaper", 600, now + 60, self.task_reaper],
            ["x_elon", 60, now + 10, self.task_x_elon],
            ["x_trump", 60, now + 25, self.task_x_trump],
            ["x_ca", 1800, now + 40, self.task_x_ca],
            ["x_narr", 3600, now + 50, self.task_x_narrative],
            ["tg", 10, now + 5, self.tg_poll],
            ["idle", 900, now + 900, self.task_idle],
            ["summary", 1800, now + 1800, self.task_summary],
            ["save", 60, now + 60, self.task_save],
        ]
        if Cfg.SCAN_REPORT_MIN > 0:
            iv = Cfg.SCAN_REPORT_MIN * 60
            tasks.append(["scan_report", iv, now + min(iv, 120), self.task_scan_report])
        try:
            while time.time() < end and not self.stop:
                t = time.time()
                for task in tasks:
                    if t >= task[2]:
                        task[2] = t + task[1]
                        try:
                            task[3]()
                        except Exception:
                            log.exception("task %s failed", task[0])
                self.run_gt()
                time.sleep(0.5)
        finally:
            self.finish()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if not Cfg.PAPER:
        print("التنفيذ الحقيقي غير مضاف عمداً. شغّل بـ PAPER=1 (محاكاة).")
        sys.exit(1)
    seconds = Cfg.RUN_SECONDS
    if len(sys.argv) > 2 and sys.argv[1] == "--seconds":
        seconds = int(sys.argv[2])
    Bot().run(seconds)


if __name__ == "__main__":
    main()
