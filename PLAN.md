# Anchorline Capital pilot: audit, architecture decisions, schema, phases

Written 15 Dec 2026. Evidence tags: **[Verified]** = read in the code or run in the offline test; **[Untested]** = needs real keys; **[Gap]** = missing.

## 1. Audit of the existing repository

`bot.py` (about 500 lines, standard library only), `test_bot.py` (offline fake broker, fake model, fake clock; passes), `web/index.html` (three views), `.github/workflows/bot.yml` (scheduler).

| Brief requirement | State | Evidence |
|---|---|---|
| Alpaca paper only | Done | Endpoint hard-coded to `paper-api.alpaca.markets`; not configurable, not read from env |
| Every position tied to a news event, reason, link | Done | Trade record carries headline, url, published time, reason, source, confidence, score |
| Sell within 3 trading days | Done | `exit_day` clamped 1 to 3; trading days counted from the Alpaca calendar; everything sold after 14:00 NY on 18 Dec |
| Max 10% per stock, cash never runs out | Done | Size = min(4.5% equity, 9.5% equity, spare cash minus 1%); 1% slippage room; oversize positions are sold |
| At least 20 completed trades | Plausible | 8 buys a day over Tue to Fri gives headroom; Monday 14 Dec is lost **[Gap, unfixable]** |
| Autonomous | Untested | GitHub Actions cron plus a 10 minute loop; never run against real services |
| Source trust learned after each close | Done (offline) | Trust moves up to 0.05 by return minus SPY return; clamped 0.2 to 1.0 |
| Daily email before the US open, also on quiet days | Done (offline) | Sent once per trading day from 08:00 NY (6:30 PM IST) with a stated reason on quiet days |
| Karthik's emailed change is followed | Done (offline) | Sender check plus Gmail's own DKIM/SPF/DMARC verdict; model parses; code clamps; vague emails can only reduce risk |
| Three dashboard views | Done | Karthik, family (equal 1/14 share, labelled as an assumption), Anand |
| Daily running cost | Partial | Model cost only; hosting counted as zero (free tiers) |
| Two links that open | **[Gap]** | Vercel login wall is on, so evaluators cannot open the dashboard |

### Defects found while reading the code (none fixed before this audit)

1. **Orphan position after a crash.** The order is sent to Alpaca, but the trade is written to state only at the end of the pass. If the process dies in between, the next pass retries, Alpaca rejects the duplicate `client_order_id`, and the position exists at the broker with no record, no time exit and no news reason. **[Gap, Phase 1]**
2. **One bad price kills the whole batch.** `snap["prevDailyBar"]["c"]` raises `KeyError` inside `pick`, which aborts every buy that pass. **[Gap, Phase 1]**
3. **No immutable audit chain.** Rejections are kept as the last 200 skips; fills, exits and trust changes are not logged as events; config overwrites lose the previous value. **[Gap, Phase 1]**
4. **Deploy storm.** Each 10 minute state commit redeploys Vercel (about 60 deploys a day, close to the free limit of 100). **[Gap, Phase 1]**
5. **Orders are never checked against positions.** Nothing detects a broker position the state does not know about. **[Gap, Phase 1]**

## 2. Architecture decisions

| # | Decision | Why | Cost accepted |
|---|---|---|---|
| A1 | Keep the single Python process, standard library only. Do **not** move to Next.js, FastAPI, Postgres, Celery or Redis | The blueprint stack needs an always-on host, a database host, a queue and several credentials. Each is a new way to fail overnight, and none is free to run. The deadline is 16 Dec 11:59 PM IST and one trading day is already lost | Less impressive on a stack slide |
| A2 | The model proposes, code vetoes. The model never sees an order endpoint | Brief says money limits must hold; the veto layer is plain code with tests | Model cannot size or time trades |
| A3 | Alpaca is the source of truth for orders, fills and positions. State is a cache that `reconcile()` corrects | Blueprint rule; protects against partial fills and dropped writes | One extra API call per open trade per pass |
| A4 | Scheduler = GitHub Actions cron, five start times, one serialized job (`concurrency: pilot`), loop every 10 minutes | Free, always on, survives one dropped schedule | Cron can start late; US open is 14:30 UTC so the 13:07 and 15:07 starts both cover it |
| A5 | Storage = the repository. `web/data.json` (current state) and `web/audit.jsonl` (append-only, hash-chained) | No database host to pay for, secure or lose; the dashboard reads the same files | Not queryable; one writer only (the workflow); schema in section 4 is logical, with a migration path to Postgres/Supabase after the pilot |
| A6 | Dashboard = static page on Vercel reading `data.json` from raw GitHub, with the deployed copy as fallback. State commits carry `[skip ci]` | Avoids a redeploy every 10 minutes while the page still shows fresh data | Up to 5 minutes of GitHub caching |
| A7 | Email security = exact sender AND the first `Authentication-Results` header from `mx.google.com` showing a pass for the school domain | A forged From line must not change risk settings | A legitimate email sent from outside the school domain is ignored and shown as ignored |
| A8 | Risk changes are asymmetric: vague emails may only reduce risk; clear ones may loosen within hard bounds | Protects against prompt injection through email | A badly worded loosening request is not applied (it is logged) |
| A9 | Family shares are equal, 1/14 each, shown as an assumption | Brief gives no ownership split | Must be replaced if Karthik emails a split |

## 3. Component map (blueprint to code)

| Blueprint component | Where | State |
|---|---|---|
| News, SEC, Economic collectors | `benzinga()`, `sec()`, `fed()`, `gather()` | Done, untested live |
| Market data | `snapshots()` (Alpaca IEX feed) | Done, untested live |
| AI research engine | `llm()`, `DECIDE_PROMPT` | Done, untested live |
| Source intelligence | `trust_of()`, `learn()` | Done |
| News-to-stock mapping | Verdict `symbol` must be named in the item | Done (simple) |
| Signal engine | score = confidence x trust, bar 0.5 | Done (simple; weights not calibrated) |
| Risk engine | `pick()`, `sell_reason()`, `BOUNDS` | Done; Phase 1 hardens it |
| Execution | `entries()`, `exits()` (bracket orders) | Done; Phase 1 adds duplicate recovery |
| Position manager, reconciliation | `reconcile()`, `exits()` | Done; Phase 1 adds orphan detection |
| Learning engine | `learn()` | Done |
| Policy manager, email agent | `inbox()`, `apply_change()`, `report_text()`, `send()` | Done; Phase 1 records previous values |
| Audit engine | `audit()`, `verify_audit()` | **Phase 1** |
| Scheduler | `.github/workflows/bot.yml` | Done |
| Dashboard API | `data.json` plus `index.html` | Done; Phase 3 extends Karthik's view |
| Database | `data.json`, `audit.jsonl` | Decision A5 |

## 4. Logical schema

Stored as JSON documents under the same names. Money is stored as plain numbers rounded to cents; an exchange-grade build would use decimals.

```sql
-- current state: web/data.json
config(key text pk, value json, version int, changed_at ts, changed_by text, previous json);
sources(source text pk,            -- "feed/kind", e.g. "sec-8k/earnings"
        trust real check (trust between 0.2 and 1.0), start_trust real);
trades(order_id text pk,           -- Alpaca parent order id
       client_id text unique,      -- "al-<hash of news id + symbol>"; blocks duplicate orders
       symbol text, status text check (status in ('open','closed','cancelled')),
       entry_date date, qty int, entry_price real, spy_entry real,
       news_id text, headline text, url text not null, published ts,
       reason text not null,       -- the written reason
       source text references sources, confidence real, score real, trust real,
       exit_order_id text, exit_reason text, exit_date date, exit_price real,
       pnl real, excess real, trust_after real);
skips(date, symbol, headline, url, why);                       -- rejected opportunities
emails(date, from_addr, subject, result text, applied json, previous json, version int);
equity(date pk, equity real);                                  -- one point per trading day
costs(date pk, model_usd real);  reviewed(date pk, items int);
errors(date, where_, error);     reports(date pk);

-- immutable history: web/audit.jsonl, one JSON object per line
audit(seq, ts_utc, kind, entity, data json, prev_hash, hash);  -- hash = sha256(prev_hash + body)
-- kinds: rejected, order_submitted, order_recovered, fill, exit_order, closed,
--        trust_update, email, policy_change, report_sent, orphan_position
```

Audit chain per trade: `order_submitted` (news id, source, score, reason, url) to `fill` to `exit_order` to `closed` (pnl, excess) to `trust_update`.

## 5. Phased checklist

Status is only ticked after the test named next to it passes.

**Phase 0: unblock (you).** Needs the keys, and I cannot enter them.
- [ ] Alpaca paper key pair generated and kept
- [ ] Gemini or OpenAI key created
- [ ] Spare Gmail: 2-step verification on, app password created
- [ ] Five GitHub secrets saved
- [x] `DASHBOARD_URL` repository variable saved
- [ ] Vercel Authentication off (waiting for your "yes, make it public")
- [ ] Connection test run (workflow dispatch with "check"): every line OK

**Phase 1: safe money path and audit ledger (done offline, 15 Dec).** Ticked = the offline test fails when the fix is removed (checked by breaking each fix in a scratch copy). The policy-version item stays unticked: the code is written, but `test_bot.py` stubs the inbox, so nothing exercises it yet.
- [x] Duplicate `client_order_id` recovers the existing order instead of leaving an orphan. Test: wipe state, rerun, no new orders, 8 trades restored
- [x] A bad price snapshot rejects one item, not the batch. Test: item with no `prevDailyBar` is skipped, others still buy
- [x] Broker positions with no trade record are flagged. Test: manual order raises `orphan position`
- [x] Hash-chained audit ledger plus verifier. Test: full run verifies; edited line fails
- [ ] Policy changes keep previous values and a version number. Test: applied email shows `previous`
- [ ] State commits do not redeploy Vercel. Workflow now commits with `[skip ci]` and the page reads GitHub directly; **confirmed live only after the first run**

**Phase 2: first live day (Tue 15 Dec or Wed 16 Dec).** All **[Untested]** until here.
- [ ] Connection test all OK
- [ ] First report email arrives at the spare Gmail and squad_1
- [ ] First real order placed and filled; trade appears on the dashboard with its link
- [ ] Fix whatever real data breaks (news fields, snapshot fields, bracket legs)

**Phase 3: dashboard.** Karthik view gets an audit trail table, a risk panel (exposure per stock, open count, cash), and data age. Family view gets a ledger note. No redesign.

**Phase 4: learning and policy.** Calibrate the 0.5 bar after seeing real scores; acknowledge accepted emails back to Karthik; test an emailed change end to end from a second account.

**Phase 5: submission pack (before 16 Dec 11:59 PM IST).** Both links open from a logged-out browser; paper key pair; system email address; README current; final audit-chain verification.

## 6. Known limits (stated, not hidden)

- Monday 14 Dec is lost, so reaching 20 trades is tight but feasible.
- Nothing has run against Alpaca, the news feeds, Gmail or the model yet.
- The signal score is confidence times trust. The blueprint's five-term formula is an uncalibrated guess and is not used.
- Free-tier hosting is counted as zero cost.
