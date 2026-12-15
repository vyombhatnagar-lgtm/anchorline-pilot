"""Offline check of the whole loop with a fake broker, model and clock. python test_bot.py"""
import email, email.policy, json, os, tempfile
from datetime import datetime
import bot


class Broker:
    def __init__(self):
        self.orders, self.cash, self.price = {}, 100000.0, {"SPY": 600.0, "ZZZ": 50.0}
        self.broken = set()  # symbols whose snapshot lacks yesterday's close
        self.day, self.n = "2026-12-14", 0

    def call(self, path, body=None, method=None, base=None, **q):
        if path == "/v2/account":
            return {"equity": str(self.cash + sum(float(o["qty"]) * self.price[o["symbol"]] for o in self.held())),
                    "cash": str(self.cash)}
        if path == "/v2/calendar":
            return [{"date": f"2026-12-{d}"} for d in (14, 15, 16, 17, 18)]
        if path == "/v2/clock":
            return {"is_open": True}
        if path == "/v2/stocks/snapshots":
            return {s: {"latestTrade": {"p": self.price[s]}, **({} if s in self.broken else {"prevDailyBar": {"c": self.price[s] / 1.01}})}
                    for s in q["symbols"].split(",") if s in self.price}
        if path == "/v2/positions":
            return [{"symbol": o["symbol"], "qty": o["qty"]} for o in self.held()]
        if path == "/v2/orders:by_client_order_id":
            return next(o for o in self.orders.values() if o.get("client_order_id") == q["client_order_id"])
        if path.startswith("/v2/positions/"):
            return {"qty": next(o["qty"] for o in self.held() if o["symbol"] == path.split("/")[-1])}
        if method == "DELETE":
            return {}
        if body:
            if body.get("client_order_id") and any(o.get("client_order_id") == body["client_order_id"] for o in self.orders.values()):
                raise RuntimeError("422 client_order_id must be unique")
            self.n += 1
            p, oid = self.price[body["symbol"]], f"o{self.n}"
            self.cash += (1 if body["side"] == "sell" else -1) * float(body["qty"]) * p
            self.orders[oid] = {**body, "id": oid, "status": "filled", "filled_qty": body["qty"], "filled_avg_price": str(p),
                                "filled_at": self.day + "T19:00:00Z",
                                "legs": [{"id": oid + "s", "type": "stop", "status": "held"}] if body["side"] == "buy" else []}
            return self.orders[oid]
        return self.orders[path.split("/")[-1]]

    def held(self):
        sold = [o["symbol"] for o in self.orders.values() if o["side"] == "sell"]
        return [o for o in self.orders.values() if o["side"] == "buy" and o["symbol"] not in sold]


def check_llm():
    os.environ.pop("MODEL", None)
    real = bot.http
    down = set()

    def fake(url, body, headers):
        if any(d in url for d in down):
            raise OSError("backend down")
        return {"usage": {"prompt_tokens": 1000000, "completion_tokens": 0}, "choices": [{"message": {"content": "```json\n[1]\n```"}}]}
    bot.http = fake
    os.environ.pop("OPENROUTER_KEY", None)
    for key, price in (("sk-x", 0.10), ("AIza-x", 0.30), ("sk-or-x", 0.30)):
        os.environ["LLM_KEY"], state = key, {"costs": {}}
        assert bot.llm(state, "s", "u") == [1] and list(state["costs"].values()) == [price]
    os.environ["LLM_KEY"], os.environ["OPENROUTER_KEY"], state = "AIza-x", "sk-or-y", {"costs": {}}
    down.add("generativelanguage")  # Gemini is down: OpenRouter answers
    assert bot.llm(state, "s", "u") == [1]
    down.add("openrouter")  # both down: the failure is raised, not swallowed
    try:
        bot.llm(state, "s", "u")
        raise SystemExit("both backends down must raise")
    except RuntimeError as e:
        assert "gemini" in str(e) and "openrouter" in str(e), e  # every backend's failure is named
    calls, slept = [], []
    def flaky(url, *a, **k):
        calls.append(url)
        if len(calls) < 3:
            raise RuntimeError("HTTP 503 from x")  # overloaded twice, then fine
        return {"usage": {"prompt_tokens": 1, "completion_tokens": 1}, "choices": [{"message": {"content": "[2]"}}]}
    bot.http, real_sleep, bot.time.sleep = flaky, bot.time.sleep, slept.append
    os.environ["LLM_KEY"] = "AIza-x"
    assert bot.llm({"costs": {}}, "s", "u") == [2] and len(calls) == 3 and slept == [0, 4, 12][:3], (calls, slept)
    bot.time.sleep = real_sleep
    os.environ.pop("LLM_KEY"), os.environ.pop("OPENROUTER_KEY")
    try:
        bot.llm(state, "s", "u")
        raise SystemExit("no key must raise")
    except RuntimeError:
        pass
    bot.http = real


def main():
    os.environ["EMAIL_PASSWORD"] = "test"
    check_llm()
    b, sent = Broker(), []
    syms = [f"AA{chr(65 + i)}" for i in range(30)]
    b.price.update({s: 100.0 for s in syms})
    b.broken.add("AAD")
    items = [{"id": s, "feed": "sec-8k", "headline": s, "text": "x", "url": "https://x/" + s, "symbols": [s], "time": ""} for s in syms]
    clock = {"t": datetime(2026, 12, 14, 10, 0, tzinfo=bot.NY)}
    bot.STATE = os.path.join(tempfile.mkdtemp(), "data.json")
    bot.alpaca, bot.send, bot.inbox, bot.now = b.call, lambda *a, **k: sent.append(a), lambda s: None, lambda: clock["t"]
    bot.time.sleep = lambda x: None
    bot.gather = lambda s: ([i for i in items if i["id"] not in s["seen"]], [])
    bot.llm = lambda s, system, user: [{"id": x, "symbol": x, "buy": True, "confidence": 0.9, "kind": "earnings", "reason": "r"}
                                       for x in syms]

    bot.run()
    s = bot.load()
    assert len(s["trades"]) == 8, "daily limit"
    assert all(t["qty"] * 100 <= 0.045 * 100000 for t in s["trades"]), "position size"
    assert b.cash > 0 and len(sent) == 1 and "Nothing" in sent[0][1]
    assert "AAD" not in {t["symbol"] for t in s["trades"]}, "a broken snapshot must reject that item only"
    assert any(k["symbol"] == "AAD" and "no usable price" in k["why"] for k in s["skips"])
    assert bot.verify_audit() >= 8 + 1, "every order and rejection is in the ledger"

    keep = {t["order_id"] for t in s["trades"]}  # a crash after the orders but before the save loses the records
    s["trades"], s["seen"] = [], []
    bot.save(s)
    bot.run()
    s = bot.load()
    assert {t["order_id"] for t in s["trades"]} == keep and len(b.orders) == 8, "duplicates are adopted, not re-ordered"
    assert not any(e["where"] == "orphan position" for e in s["errors"])

    b.price[syms[0]] = 110.0  # first stock beats a flat market
    b.day, clock["t"] = "2026-12-15", datetime(2026, 12, 15, 14, 30, tzinfo=bot.NY)
    bot.run()  # places the day-2 sells
    bot.run()  # records the fills
    s = bot.load()
    done = [t for t in s["trades"] if t["status"] == "closed"]
    assert len(done) == 8 and done[0]["exit_reason"] == "time exit on trading day 2"
    assert done[0]["pnl"] > 0 and s["trust"]["sec-8k/earnings"] != 0.85, "source trust must move"
    assert len(sent) == 2 and "BOUGHT" in sent[1][1]
    bot.run()
    assert len(sent) == 2, "one report a day"
    st = bot.load()
    assert st["series"] and {"t", "equity", "spy"} <= set(st["series"][-1]) and st["prices"], "chart data must be recorded"
    n = bot.verify_audit()
    assert n > 30 and {"fill", "exit_order", "closed", "trust_update", "report_sent"} <= \
        {json.loads(l)["kind"] for l in open(bot.audit_path())}
    lines = open(bot.audit_path()).read().splitlines()
    lines[5] = lines[5].replace("risk", "RISK") if "risk" in lines[5] else lines[5].replace("a", "b", 1)
    open(bot.audit_path(), "w").write("\n".join(lines) + "\n")
    try:
        bot.verify_audit()
        raise SystemExit("an edited audit line must fail verification")
    except ValueError:
        pass

    b.call("/v2/orders", {"symbol": "ZZZ", "qty": "5", "side": "buy"})  # a position the bot never ordered
    bot.run()
    assert any(e["where"] == "orphan position" for e in bot.load()["errors"])

    s = bot.load(); s["reports"].clear(); bot.save(s)  # no mailbox: report is kept for the dashboard, no crash
    os.environ.pop("EMAIL_PASSWORD"); n_sent = len(sent)
    bot.run()
    s = bot.load()
    assert len(sent) == n_sent and s["last_report"]["text"] and s["reports"], "no mailbox must not stop a pass"
    os.environ["EMAIL_PASSWORD"] = "test"

    c = dict(bot.DEFAULTS)
    assert bot.apply_change(c, {"vague": True, "changes": {"position_pct": 0.09, "paused": False}}) == {}
    assert bot.apply_change(c, {"vague": True, "changes": {"position_pct": 0.02}}) == {"position_pct": 0.02}
    assert bot.apply_change(c, {"vague": False, "changes": {"max_stock_pct": 9, "hack": 1, "paused": True}}) == \
        {"max_stock_pct": 0.25, "paused": True}
    assert bot.sell_reason({"config": {**c, "max_stock_pct": 0.03}}, {}, 1, 10, 0.045)

    def mail(sender, auth):
        return email.message_from_string(f"Authentication-Results: {auth}\nFrom: {sender}\n\nhi", policy=email.policy.default)
    good = "mx.google.com; dkim=pass header.i=@pg27.mesaschool.co header.s=a"
    assert bot.authentic(mail("Karthik <squad_1@pg27.mesaschool.co>", good))
    assert not bot.authentic(mail("squad_1@pg27.mesaschool.co", "mx.google.com; spf=fail; dkim=pass header.i=@evil.com"))
    assert not bot.authentic(mail("squad_1@pg27.mesaschool.co", "mx.google.com; dkim=pass header.i=@mesaschool.co.evil.com"))
    assert not bot.authentic(mail('"squad_1@pg27.mesaschool.co" <x@evil.com>', good))
    print("all checks passed")


if __name__ == "__main__":
    main()
