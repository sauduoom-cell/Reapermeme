#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py - اختبار منطق البوت بدون إنترنت وبدون انتظار (بيانات وهمية).
التشغيل:  python selftest.py
"""
import csv
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

os.environ["TG_TOKEN"] = ""
os.environ["TG_CHAT"] = ""
os.environ["X_BEARER"] = ""

import memebot as m  # noqa: E402
from memebot import Bot, Cfg, pair_info  # noqa: E402

PASSED, FAILED = 0, 0


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ✓ {name}")
    else:
        FAILED += 1
        print(f"  ✗ {name}  {extra}")


def mk_pair(mint="MINT1", sym="TST", price=0.001, liq=30000, mcap=200000, age=10,
            buys=40, sells=15, rise=30, social=True, created_ms=None):
    return {
        "chainId": "solana",
        "baseToken": {"address": mint, "symbol": sym},
        "priceUsd": str(price),
        "pairCreatedAt": created_ms if created_ms is not None else time.time() * 1000 - age * 60000,
        "liquidity": {"usd": liq}, "marketCap": mcap,
        "txns": {"m5": {"buys": buys, "sells": sells}},
        "priceChange": {"m5": rise},
        "info": {"socials": [{"type": "twitter", "url": "https://x.com/a"}]} if social else {},
    }


def new_bot():
    d = tempfile.mkdtemp()
    return Bot(os.path.join(d, "state.json"), os.path.join(d, "log.csv"), tg=False)


def iso_z(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def rows(b):
    with open(b.csv_path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


print("\n[1] Safety + Entry")
b = new_bot()
good = pair_info(mk_pair())
check("عملة سليمة تمر الأمان", b.check_static(good)[0])
check("عملة سليمة تمر الدخول", b.check_entry(good)[0])
for name, kw, key in [("سيولة قليلة", dict(liq=15000), "low_liq"),
                      ("سيولة/قيمة سوقية < 8%", dict(liq=30000, mcap=1_000_000), "liq_pct"),
                      ("عمر < 3 دقايق", dict(age=2), "too_young"),
                      ("عمر > 60 دقيقة", dict(age=61), "too_old"),
                      ("بدون رابط اجتماعي", dict(social=False), "no_social")]:
    ok, reason = b.check_static(pair_info(mk_pair(**kw)))
    check(f"Safety يرفض: {name}", (not ok) and key in reason, reason)
for name, kw, key in [("شراء أقل من 25", dict(buys=24, sells=5), "buys5m"),
                      ("نسبة شراء/بيع 1.5", dict(buys=30, sells=20), "ratio"),
                      ("صعود 5 دقايق = 5%", dict(rise=5), "rise_low"),
                      ("صعود 5 دقايق = 130% (متأخر)", dict(rise=130), "rise_high")]:
    ok, reason = b.check_entry(pair_info(mk_pair(**kw)))
    check(f"Entry يرفض: {name}", (not ok) and key in reason, reason)
check("Entry يقبل بدون أي بيع", b.check_entry(pair_info(mk_pair(buys=30, sells=0)))[0])

print("\n[2] صفقة كاملة: دخول -> TP1 -> وقف متحرك")
b = new_bot()
pos = b.open_position("MINT1", good, {"agent": "scanner", "hint": "t"})
q0 = pos["qty0"]
check("الكمية محسوبة بعد الانزلاق والرسوم",
      abs(q0 - Cfg.TRADE_USD * (1 - Cfg.FEE) / (0.001 * (1 + Cfg.SLIPPAGE))) < 1e-6)
b.manage_positions({"MINT1": 0.002})
check("TP1 عند x2 يبيع نص الكمية", pos["tp1"] and abs(pos["qty"] - q0 * 0.5) < 1e-6)
b.manage_positions({"MINT1": 0.003})
check("القمة تتحدث", abs(pos["peak"] - 0.003) < 1e-12)
b.manage_positions({"MINT1": 0.00226})
check("ما يطلع قبل نزول 25% من القمة", pos in b.state["positions"])
b.manage_positions({"MINT1": 0.00224})
check("الوقف المتحرك يطلع بعد نزول 25% من القمة", not b.state["positions"])
exp = 0.0
for qty, px in [(q0 * 0.5, 0.002), (q0 * 0.5, 0.00224)]:
    exp += qty * px * (1 - Cfg.SLIPPAGE) * (1 - Cfg.FEE) - Cfg.TRADE_USD * 0.5
check("الربح يطابق الحساب اليدوي مع الرسوم", abs(pos["realized"] - exp) < 1e-6, f"{pos['realized']} vs {exp}")
check("ربح الايجنت اتسجل", abs(b.state["agents"]["scanner"]["total_pnl"] - exp) < 1e-6)
types = [r["type"] for r in rows(b)]
check("السجل فيه ENTRY و TP1 و EXIT", types == ["ENTRY", "TP1", "EXIT"], str(types))

print("\n[3] وقف الخسارة والمخاطرة")
b = new_bot()
p = b.open_position("MINT2", pair_info(mk_pair(mint="MINT2")), {"agent": "scanner"})
b.manage_positions({"MINT2": 0.00076})
check("فوق وقف الخسارة ما يطلع", p in b.state["positions"])
b.manage_positions({"MINT2": 0.00074})
check("وقف الخسارة -25% يطلع بخسارة", (not b.state["positions"]) and p["realized"] < 0)
check("خسارة اليوم تتسجل", b.day()["pnl"] < 0)
b = new_bot()
for k in range(Cfg.MAX_OPEN):
    b.open_position(f"M{k}", pair_info(mk_pair(mint=f"M{k}")), {"agent": "scanner"})
check("Risk يمنع تجاوز الحد الأقصى للصفقات", b.risk_gate("scanner", "NEW")[1] == "risk:max_open")
check("Risk يمنع دخول نفس العملة مرتين", b.risk_gate("scanner", "M0")[1] == "risk:holding")
b = new_bot()
b.day()["pnl"] = -Cfg.DAILY_LOSS_LIMIT - 1
check("Risk يوقف الدخول بعد حد الخسارة اليومي", b.risk_gate("scanner", "X")[1] == "risk:daily_loss")
b = new_bot()
p = b.open_position("MINT3", pair_info(mk_pair(mint="MINT3")), {"agent": "scanner"})
for _ in range(36):
    b.manage_positions({})
check("اختفاء السعر ~3 دقايق = سحب سيولة وخسارة كاملة", (not b.state["positions"]) and p["realized"] < -9)

print("\n[4] قاعدة الموت (Reaper)")
b = new_bot()
now = time.time()
S = b.state["agents"]
S["scanner"].update(window_start=now - 49 * 3600, window_pnl=-1.0, window_trades=2)
S["pipeline"].update(window_start=now - 49 * 3600, window_pnl=-1.0, window_trades=2)
b.task_reaper()
check("scanner خسران بعد 48 ساعة يموت", not S["scanner"]["alive"])
check("pipeline عنده مهلة 96 ساعة فيعيش", S["pipeline"]["alive"])
S["pipeline"].update(window_start=now - 97 * 3600, window_pnl=2.5)
b.task_reaper()
check("pipeline رابح بعد 96 ساعة يعيش بنافذة جديدة",
      S["pipeline"]["alive"] and S["pipeline"]["window_pnl"] == 0.0)
check("الموت متسجل في CSV", any(r["type"] == "DEATH" for r in rows(b)))
b2 = new_bot()
b2.state["agents"]["scanner"].update(window_start=now - 49 * 3600, window_pnl=0.0, window_trades=0)
b2.task_reaper()
check("scanner بدون ولا صفقة ما يموت (نافذة جديدة)", b2.state["agents"]["scanner"]["alive"])
b2.state["agents"]["scanner"].update(window_start=now - 49 * 3600, window_pnl=0.0, window_trades=1)
b2.task_reaper()
check("scanner دخل صفقات وما ربح يموت", not b2.state["agents"]["scanner"]["alive"])
check("الايجنت الميت ما يضيف عملات", b.add_watch("MZ", "scanner") is False)
check("/revive يرجّعه", "رجّعت" in b.handle_cmd("/revive scanner") and S["scanner"]["alive"])

print("\n[5] GeckoTerminal: اكتشاف + تجار مبكرين")
b = new_bot()
t_now = time.time()
pools_json = {"data": [{
    "id": "solana_POOL1",
    "attributes": {"address": "POOL1", "name": "AAA / SOL", "pool_created_at": iso_z(t_now - 600),
                   "reserve_in_usd": "50000", "base_token_price_usd": "0.001"},
    "relationships": {"base_token": {"data": {"id": "solana_MINTA"}}}}]}
b.http.get = lambda url, **kw: pools_json
b.job_new_pools(1)
check("الـ pool تسجل", "POOL1" in b.state["pools"])
check("السكانر أضاف العملة للمراقبة", b.state["watch"].get("MINTA", {}).get("agent") == "scanner")
trades_json = {"data": []}
for k in range(6):
    trades_json["data"].append({"attributes": {
        "kind": "buy", "tx_from_address": f"W{k}", "volume_in_usd": str(50 + k),
        "price_to_in_usd": "0.001", "block_timestamp": iso_z(t_now - 590 + k), "tx_hash": f"tx{k}aaaaaaaaaa"}})
trades_json["data"].append({"attributes": {
    "kind": "sell", "tx_from_address": "W1", "volume_in_usd": "200", "price_from_in_usd": "0.004",
    "block_timestamp": iso_z(t_now - 100), "tx_hash": "txsellaaaaaa"}})
b.http.get = lambda url, **kw: trades_json
b.job_trades("POOL1")
P = b.state["pools"]["POOL1"]
check("الصقر سجل المشترين المبكرين", len(P["early"]) == 6 and P["early"][0]["wallet"] == "W0")
check("المحافظ المبكرة صارت متتبعة", "W3" in b.state["wallets"])
check("البيع انحسب للمحفظة", b.state["wallets"]["W1"]["coins"]["MINTA"]["sell_usd"] == 200)
b.job_trades("POOL1")
check("إعادة جلب نفس الصفقات ما تضاعف الحساب", b.state["wallets"]["W1"]["coins"]["MINTA"]["buy_usd"] == 51)

print("\n[6] الصياد")
P["created"] = t_now - 7200
P["first_price"] = 0.001
b.fetch_pairs = lambda mints: {"MINTA": mk_pair(mint="MINTA", price=0.007)}
b.task_hunter()
rep = b.state["hunter_reports"][-1] if b.state["hunter_reports"] else {}
check("الصياد التقط عملة x7", rep.get("mult", 0) >= 6)
check("أول 3 مشترين مفصولين (مطور/بندلر)", len(rep.get("first3", [])) == 3)
check("المرشحات من المحافظ الصغيرة بعد أول 3", set(rep.get("cands", [])) == {"W3", "W4", "W5"}, str(rep.get("cands")))
b.task_hunter()
check("ما يصيد نفس العملة مرتين", len(b.state["hunter_reports"]) == 1)

print("\n[7] المحلل + الحاكم")
b = new_bot()
b.state["wallets"]["WGOOD"] = {"last": t_now, "coins": {
    "M1": {"buy_usd": 50, "sell_usd": 250, "pxw": 0.05, "first_ts": t_now, "pool": "p1"},
    "M2": {"buy_usd": 40, "sell_usd": 200, "pxw": 0.04, "first_ts": t_now, "pool": "p2"}}}
b.state["wallets"]["WONE"] = {"last": t_now, "coins": {
    "M1": {"buy_usd": 50, "sell_usd": 250, "pxw": 0.05, "first_ts": t_now, "pool": "p1"}}}
res = b.analyze_wallet("WGOOD")
check("المحلل: محفظة برابحتين ومتوسط x3+ تنجح", res["pass"] and res["wins"] == 2, str(res))
check("المحلل: محفظة برابحة وحدة ترفض", not b.analyze_wallet("WONE")["pass"])
check("الحاكم يوافق على الجيدة", b.governor_decide("WGOOD", res) == "approved" and "WGOOD" in b.state["approved"])
check("الحاكم يرفض الضعيفة", b.governor_decide("WONE", b.analyze_wallet("WONE")) == "rejected")
old = Cfg.MAX_WALLETS
Cfg.MAX_WALLETS = 1
check("الحاكم يلتزم بالحد الأقصى للمحافظ", b.governor_decide("WGOOD2", res) == "full")
Cfg.MAX_WALLETS = old

print("\n[8] القناص + سحب الموافقة")
b = new_bot()
b.state["approved"]["WGOOD"] = {"points": 8, "avg": 5.0, "since": t_now}
b.register_pool("POOLS", "MINTS", "SNP", t_now - 300, 0.001, 40000)
b.ingest_trades("POOLS", [{"ts": t_now - 30, "wallet": "WGOOD", "kind": "buy", "usd": 80,
                           "price": 0.001, "tx": "txs1"}])
w = b.state["watch"].get("MINTS")
check("القناص يضيف عملة اشترتها محفظة موافق عليها", bool(w) and w["agent"] == "pipeline" and w["wallet"] == "WGOOD")
b.state["watch"]["MQ"] = {"agent": "scanner", "sym": "Q", "hint": "", "added": t_now, "wallet": None}
b.add_watch("MQ", "pipeline", "Q", hint="up")
check("ايجنت أعلى أولوية يستلم نسب الصفقة", b.state["watch"]["MQ"]["agent"] == "pipeline")
for k in range(2):
    pp = b.open_position(f"MF{k}", pair_info(mk_pair(mint=f"MF{k}")), {"agent": "pipeline", "wallet": "WGOOD"})
    b.manage_positions({f"MF{k}": 0.0007})
check("الحاكم يسحب الموافقة بعد صفقتين خاسرتين", "WGOOD" not in b.state["approved"])

print("\n[9] X (ايجنتات مدفوعة)")
check("استخراج كلمات من تغريدة", "GORK" in m.extract_keywords("Big news: $GORK is coming #doge"))
addr = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
check("استخراج عناوين سولانا", m.extract_addresses(f"CA: {addr} lets go") == [addr])
Cfg.X_BEARER = "tok"
b = new_bot()
check("ايجنتات X تتسجل لما يوجد X_BEARER", "x:elonmusk" in b.state["agents"] and "scout:ca" in b.state["agents"])
state = {"n": 0}


def fake_get(url, **kw):
    if "dexscreener" in url:
        return {"pairs": [mk_pair(mint="MGORK", sym="GORK", created_ms=time.time() * 1000)]}
    state["n"] += 1
    if state["n"] == 1:
        return {"data": [{"id": "100", "text": "hello", "created_at": iso_z(time.time() - 500)}]}
    return {"data": [{"id": "101", "text": "Launching $GORK today", "created_at": iso_z(time.time() - 30)}]}


b.http.get = fake_get
b.task_x_elon()
check("أول تشغيل يسجل نقطة البداية فقط", not b.state["watch"] and b.state["x"]["since"]["x:elonmusk"] == "100")
b.task_x_elon()
check("تغريدة جديدة تضيف عملة بنسبة x:elonmusk", b.state["watch"].get("MGORK", {}).get("agent") == "x:elonmusk")
spent = b.state["x"]["spent"]
check("تكلفة X تتحسب", spent > 0)
Cfg.X_DAILY_BUDGET_USD = spent
check("سقف الميزانية اليومية يوقف الطلبات", b.x_get("/users/1/tweets", {}) is None)
Cfg.X_BEARER = ""

print("\n[9b] مسار الدخول الكامل: مراقبة -> أمان -> دخول -> Rug -> مخاطرة")
b = new_bot()
b.register_pool("PW", "MW", "WCH", time.time() - 600, 0.001, 40000)
b.add_watch("MW", "scanner", "WCH", hint="new pool")
b.fetch_pairs = lambda mints: {"MW": mk_pair(mint="MW", sym="WCH")}
b.dex_ok = True
b.http.get = lambda url, **kw: {"rugged": False, "mintAuthority": None, "freezeAuthority": None,
                                "risks": [{"name": "Low liquidity", "level": "warn"}]}
b.task_watch()
check("عملة تمر كل الفلاتر وتدخل صفقة", len(b.state["positions"]) == 1 and "MW" not in b.state["watch"])
check("الصفقة منسوبة للايجنت الصح", b.state["positions"][0]["agent"] == "scanner")
b = new_bot()
b.add_watch("MR", "scanner", "RUG")
b.fetch_pairs = lambda mints: {"MR": mk_pair(mint="MR", sym="RUG")}
b.http.get = lambda url, **kw: {"rugged": False, "mintAuthority": "SomeKey", "risks": []}
b.task_watch()
check("RugCheck يرفض لو mint authority مفتوحة", not b.state["positions"] and "MR" not in b.state["watch"])
b = new_bot()
b.add_watch("MD", "scanner", "DNG")
b.fetch_pairs = lambda mints: {"MD": mk_pair(mint="MD", sym="DNG")}
b.http.get = lambda url, **kw: {"risks": [{"name": "Top holders", "level": "danger"}]}
b.task_watch()
check("RugCheck يرفض أي خطر بمستوى danger", not b.state["positions"])
b = new_bot()
b.add_watch("MU", "scanner", "UNA")
b.fetch_pairs = lambda mints: {"MU": mk_pair(mint="MU", sym="UNA")}
b.http.get = lambda url, **kw: None
b.task_watch()
check("RugCheck ما يرد = ما نشتري (ونعيد المحاولة)", not b.state["positions"] and "MU" in b.state["watch"])

print("\n[10] تلقرام + حفظ الحالة + وضع حقيقي")
b = new_bot()
b.open_position("MINT1", good, {"agent": "scanner"})
check("/status يرد", "الحالة" in b.handle_cmd("/status"))
check("/wallets يرد", "المحافظ" in b.handle_cmd("/wallets"))
check("/agents يرد", "scanner" in b.handle_cmd("/agents"))
b.save()
b2 = Bot(b.state_path, b.csv_path, tg=False)
check("الصفقات المفتوحة تنحفظ وترجع بالجلسة الجاية", len(b2.state["positions"]) == 1)
Cfg.PAPER = False
try:
    m.main()
    refused = False
except SystemExit:
    refused = True
Cfg.PAPER = True
check("الوضع الحقيقي مرفوض (محاكاة فقط)", refused)

print(f"\nالنتيجة: {PASSED} نجح، {FAILED} فشل")
sys.exit(1 if FAILED else 0)
