# Anchorline news-driven pilot

Paper trading only. The broker address is fixed to Alpaca's paper endpoint. Nothing here is investment advice.

## How it works
| Step | What happens |
|---|---|
| Read | Benzinga news (through Alpaca), SEC 8-K filings, Federal Reserve releases (context only) |
| Judge | A model says buy or pass for each item, with a reason. Trust in the source times confidence must reach 0.5 |
| Guard | Code, not the model: 4.5% per buy, 10% ceiling per stock, cash stays above zero, 8 new buys a day, no chasing (+8%), no stock under $5 |
| Exit | 4% stop and 6% target held at the broker, otherwise sold on trading day 2 |
| Learn | Each source (feed and event type) gains or loses up to 0.05 trust from the trade's return against SPY |
| Email | Changes accepted only from the investment head's address when Gmail confirms the domain. Unclear wording can only reduce risk |
| Report | One email each trading day from 8:00 am New York (6:30 pm IST) |
| Audit | `web/audit.jsonl`: every rejection, order, fill, exit, trust change and email, each line hashed with the one before it. `PLAN.md` has the design |
| Dashboard | `web/`: Karthik (`?view=karthik`), families (`?view=family&f=1`), Mr Anand (`?view=anand`) |

## Setup (about 30 minutes)
1. **Alpaca:** create a paper account at alpaca.markets and generate paper API keys.
2. **Email:** make a new Gmail address. Turn on 2-step verification, then create an app password.
3. **Model:** use a Gemini key (aistudio.google.com) or an OpenAI key (platform.openai.com) as `LLM_KEY`. Set a spend limit.
   Optionally add an OpenRouter key (`sk-or-...`) as the secret `OPENROUTER_KEY`: if the first backend fails, the bot tries it.
4. **GitHub:** create a **public** repository and upload these files, keeping the folders (`.github/workflows/bot.yml` included).
5. In the repo, open Settings, Secrets and variables, Actions. Add secrets `ALPACA_KEY`, `ALPACA_SECRET`,
   `LLM_KEY`, `EMAIL_USER`, `EMAIL_PASSWORD`. Never put keys in a file.
6. **Vercel:** import the repo, set Root Directory to `web`, deploy. Add the link as the Actions variable `DASHBOARD_URL`.
7. In the Actions tab, run the `pilot` workflow with **check** ticked and read its log for any FAIL line.

## Before Monday
- Send a test email **from the investment head's address** if you can, and check the dashboard shows it as verified.
  If you cannot, this check stays untested until the first real email.
- Do not place manual trades in the paper account: the evaluator reads every order.

## Judgement calls to defend
- "Sold within three trading days": sold on day 2, leaving day 3 as a margin if a run fails.
- A clear email may loosen a limit (up to 25% per stock); an unclear one can only tighten. Cash never goes below zero.
- Family shares are assumed equal (one fourteenth). The brief does not give them.
- Model cost is estimated from token counts at list price. GitHub and Vercel free tiers are counted as zero.

## Known limits
- GitHub can delay scheduled runs. Stops and targets still work because Alpaca holds them; the day-2 sell waits for the next run.
- The dashboard and repository are public, so anyone with the link can see the paper portfolio and every view.
- Prices come from the free IEX feed, which covers only part of the market.
