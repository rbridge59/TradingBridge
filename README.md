# TradingBridge

A share platform you host yourself. Every trading day it ranks the FTSE 100 and a list of smaller, fast-growing companies, suggests which shares to buy, and says when to sell them. You try the suggestions with practice money, and the app keeps an honest record of whether they work.

It does not place real trades, and nothing it says is financial advice. No model can reliably pick winning shares. Look at the **Track record** page before you consider acting on a suggestion with real money.

## Run it

You need [Docker](https://docs.docker.com/get-docker/).

```sh
cp .env.example .env      # then open .env and set TB_PASSWORD
docker compose up -d --build
```

Open <http://localhost:8080> and sign in. The first start downloads about ten years of prices, which takes a few minutes. After that it updates itself every trading day in the evening, skipping weekends and bank holidays.

To look around with made-up prices first, set `TB_PROVIDER=demo` in `.env`.

Other devices on your home network can use `http://<your computer's address>:8080`. That connection isn't encrypted, so don't open the port to the internet. To use it away from home, put it behind a VPN such as Tailscale, or a reverse proxy with HTTPS.

Your data is in the `data` Docker volume. `docker compose down -v` deletes it.

## iPhone and iPad app

The app in [`ios`](ios) shows the same pages as the website and uses the same server and practice account. It needs a Mac with Xcode 16 or later, and iOS 17 or later on the phone.

1. Open `ios/TradingBridge.xcodeproj` in Xcode.
2. Select the TradingBridge project, then the TradingBridge target, and choose your Apple ID under **Signing & Capabilities → Team**. If Xcode says the bundle identifier is taken, change it to one of your own.
3. Connect your phone, choose it at the top of the window and press Run. The first time, the phone asks you to turn on Developer Mode and to trust your developer certificate, both in Settings.
4. Enter the server's address, such as `192.168.1.20:8080`, and your password.

With a free Apple ID, the app stops opening after seven days until you press Run again. A paid developer account extends that to a year.

Plain `http://` addresses work only on a home network or Tailscale. Anywhere else needs `https://`.

## Suggestions from Claude

Claude can study companies' results and news and make its own suggestions, next to the ones from price trends. It is off until you give it an API key, because each review costs money.

1. Create an account at [platform.claude.com](https://platform.claude.com), which is separate from a Claude subscription, and buy some credit.
2. Set a monthly spending limit there, then create an API key.
3. Put the key in `.env` as `ANTHROPIC_API_KEY` and run `docker compose up -d`.

Once a week the server picks 20 shares: any of Claude's own ideas still running, then those with the best price trends. For each one Claude searches the web for the latest results and news, then answers buy, hold or avoid with a conviction from 1 to 5, its reasons, the risks and its sources. Shares it rates a buy with a conviction of 3 or more become ideas, at most ten at a time. They use the same maximum buying price and stop level as the others, and are also sold when a later review says avoid.

If Claude says to avoid a share that another method suggests, or that you hold, the app shows a warning next to it and before you buy it. The warning doesn't change the other method's ideas or its track record, and goes after four weeks unless Claude says it again.

- **Cost.** The first full review came to $5.23 by the app's own sums, so expect about $5 to $6 a week. The Today page adds up what each month has cost, from the prices in [`research.py`](tradingbridge/research.py). `TB_CLAUDE_MODEL=claude-sonnet-5-6` costs about half as much.
- **It can't be tested on past prices.** Claude may already know what happened to these companies, so a test would flatter it. The track record of live suggestions is the only fair evidence, and it takes many months.
- **It can be wrong.** It may misread a report or miss news. The app only lists sources that really appeared in Claude's search results, so check them.
- The company names and price trends are sent to Anthropic. Your password, holdings and trades are not.

It doesn't run with `TB_PROVIDER=demo`, whose prices are made up. The review rules are in [`reviews.py`](tradingbridge/reviews.py).

## How the price-trend ideas are chosen

1. **Forecast.** Each share is placed in order on six measures: 12-month, 6-month and 1-month return, how much the price swings, distance from its 200-day average, and closeness to its 12-month high. A ridge regression learns from past prices how those places related to the next 60 trading days, and forecasts how far each share will beat or lag the average share.
2. **Buy** at the next day's opening price if the share is in the top 10%, its forecast is positive and it is above its 200-day average. Skip it if it opens more than a typical day's range above the last close. At most ten ideas run at once.
3. **Sell** at the next opening price when either:
   - it closes at or below its stop level, which sits 8% to 20% below its highest close since buying (wider for jumpier shares) and only ever rises; or
   - it drops out of the top 40% of the rankings.

The rules are in [`strategy.py`](tradingbridge/strategy.py), with the settings at the top.

## Emerging shares

The app also suggests smaller, fast-growing companies. They come from a second list, 145 companies in the FTSE 250, and have their own section on the Today page. **Shares → See emerging shares** lists every company that is growing fast enough.

1. **Growing.** Yearly sales must have grown by 10% a year or more, on average over up to three years, and grown in the latest one. New sales figures are looked up once a week.
2. **Ranked.** The growing companies (34 in December 2026) are placed in order by the same price forecast as above, learned from the smaller companies' own prices.
3. **Bought and sold** by the same rules as above, with ten more places. A company that stops growing fast is sold as well.

- **Costs are higher.** The spread is taken as 0.25% on each trade instead of 0.1%. That is an estimate, and it can be wider for the smallest companies.
- **Growth isn't always good news.** Sales also jump when a company buys another one, and they say nothing about profit.
- **Left out:** investment trusts and property companies, whose yearly figures follow the value of what they own, and a few companies without usable prices. The list of who and why is in [`markets/uk.json`](tradingbridge/markets/uk.json).

The rules are in [`emerging.py`](tradingbridge/emerging.py). For how they did on past prices, see [the results](#emerging-shares-so-far).

## Jumps and breakouts

**Shares → See the latest jumps and breakouts** lists unusual moves on the latest day. The idea comes from [Humbled Trader's TradingView and Claude scanner](https://www.humbledtrader.com/blog/tradingview-claude-ai-scanner/), changed to suit daily prices: that one watches US shares minute by minute, and this one runs once after the London close.

- **Breakouts** opened at least 1% up, closed above the day before's highest price, and were already above their 200-day average.
- **Jumps** opened at least 3% away from the last close, up or down. Usually there is news behind it. Sometimes it is a fault in the free prices.

These are things to read about, not suggestions, and they don't affect the ranking. The page tests what happened after every past breakout. On real prices from late 2017 to December 2026, buying at the next opening price, after tax and the spread but before dealing fees:

| Sold after | Breakouts | Average return | Average share, same days | Beat the average share |
|---|---|---|---|---|
| 1 week | 5,106 | -0.51% | +0.13% | 40% |
| 1 month | 5,067 | -0.05% | +0.58% | 45% |
| 3 months | 4,949 | +1.88% | +1.87% | 47% |

So breakouts weren't worth buying. Buying only on days the tracker rose didn't help: -0.46%, -0.10% and +1.46%. The rules are in [`scan.py`](tradingbridge/scan.py).

Each share's page also links to its live charts and news on TradingView, which doesn't need an account.

## Alerts on your phone

The server can send you a Telegram message when there is a new idea, advice to sell, a limit warning, or a jump in a share you hold. Each piece of news is sent once, and quiet days send nothing.

1. In Telegram, write to [@BotFather](https://t.me/BotFather), send `/newbot` and follow its questions. It gives you a token. Anyone with the token controls the bot, so treat it like a password.
2. Put it in `.env` as `TB_TELEGRAM_TOKEN` and run `docker compose up -d`.
3. Send your new bot any message, then run `docker compose exec tradingbridge python -m tradingbridge.alerts`. Copy the `TB_TELEGRAM_CHAT` number it prints into `.env` and run `docker compose up -d` again.
4. Open **Jumps and breakouts** on the website and press **Send a test message**.

The messages pass through Telegram, which can read them. They name shares, including ones you hold, and a limit warning says how far your practice account has fallen or how much of it is in one share. Amounts of money you hold are never sent. Alerts are off with `TB_PROVIDER=demo`.

## Your habits and limits

**Portfolio → Check your trading habits and limits** looks at how you trade rather than which shares you pick. It uses only your practice trades, on your own server.

- **Habits.** It checks whether you buy again soon after a loss, buy bigger after a loss, buy and sell when the app says, and how the size of your gains compares with your losses. A check says "Not enough yet" until there are enough trades to mean something.
- **Limits.** Choose how far the account may fall from its highest value and how much of it may go into one share. Both start at 15%. The app warns you at 70% of the way to the first, past either one, and before an order that would break one. It never blocks an order.

The rules are in [`habits.py`](tradingbridge/habits.py).

## What the results do and don't tell you

- The test on past prices uses the same buying and selling code as the live suggestions. Each forecast uses only prices from before the day it was made, and a test in the suite checks that.
- Costs are included: 0.5% stamp duty on purchases, 0.1% for the spread on each trade, and a £5 dealing fee. Set `TB_COMMISSION` to your broker's fee. A few overseas companies are exempt from stamp duty, but the app charges it on all of them.
- The past test uses today's FTSE 100 members, so companies that fell out of the index are missing. That makes every share-picking result look better than it would have been. Compare "Following every suggestion" with "A little of every share", which has the same flaw.
- Live suggestions are saved on the day they are made and never edited or removed. They are the best evidence, and it takes many months to gather enough. The Track record page says it is too early to judge until 30 have finished, which is a minimum and not proof.
- The page also splits the past test into months when the tracker rose, fell or stayed flat, because a method can look good only because the market went up.

### Results so far

Tested on real prices from March 2020 to December 2026, after costs:

| | Growth a year | Worst fall |
|---|---|---|
| Following every suggestion | 7.1% | -28% |
| FTSE 100 tracker fund | 9.9% | -14% |
| A little of every share | 15.1% | -21% |

So the method does not beat the market yet: 49% of its top picks beat the average share, about the same as a coin toss. Small details matter: an earlier version showed 6.2% a year, and the only change was how two shares with exactly the same measure are put in order.

It fell less than the market in bad months but missed much of the rise in good ones. The average month, grouped by what the tracker did (within 1% either way counts as flat):

| Market | Months | Every suggestion | Tracker | Every share |
|---|---|---|---|---|
| Rising | 42 | +2.0% | +3.1% | +3.8% |
| Flat | 16 | -0.3% | +0.2% | +0.5% |
| Falling | 22 | -1.3% | -3.1% | -3.0% |

Two simpler methods were tried on the same prices. Ranking by 12-month return alone gave 13.3% a year, nearly all of it in the second half of the period. Ranking by return, closeness to the high and calmness gave 3.1%. Neither beat owning every share. Buying [breakouts](#jumps-and-breakouts), with and without a rising market, was tried later and didn't beat the average share either. Keep a tally of every method tried here: the more that are tried on the same prices, the more likely one looks good by luck.

### Emerging shares so far

Tested on real prices from April 2024 to December 2026, after costs:

| | Growth a year | Worst fall |
|---|---|---|
| Following every suggestion | 19.0% | -20% |
| FTSE 250 tracker fund | 11.4% | -16% |
| A little of every smaller company | 12.6% | -19% |

That looks good, but it is weak evidence:

- **Two companies made all of the gain.** Without Pan African Resources and Ceres Power, the same rules lost 0.7% a year.
- Only 37% of the 87 finished trades beat the tracker, and 52% of the top picks beat the average smaller company. A coin toss would get 50%.
- The test covers under three years, because the price source has only four years of sales figures. Results are counted from 120 days after a company's year end, so the test never uses them before they were published, but the figures may have been corrected since.
- It uses today's FTSE 250 members, so companies that shrank, failed or were taken over are missing, and ones that did well enough to join are included.

The same price rules without the sales check were also tried on nearly the same list, from March 2020. They grew 11.2% a year, against 10.8% for the tracker and 13.1% for a little of every one, with a fall of 47% on the way. A looser version that bought from the top 25% of growing companies gave about the same result as the one used. Add these to the tally above.

## Prices

Daily prices come from Yahoo Finance's public chart service. It is free and needs no key, but it is unofficial, for personal use, and can change or limit requests without notice. The yearly sales figures come from the same place. If it stops working, the app keeps its last prices, says so, and tries again every 30 minutes. To use another source, add a class with a `fetch` method to [`providers.py`](tradingbridge/providers.py).

## Another market

The market is one file, [`markets/uk.json`](tradingbridge/markets/uk.json): the list of shares, currency, opening hours, holidays, costs and tracker fund to compare with. Copy it, change it, and set `TB_MARKET` to the new file's name. Bank holidays in England are worked out by rule for every year; put a one-off closure, such as one for a coronation, in `extra_holidays` as `"2027-05-10"`. Set `holidays` to `""` for a market outside the UK and list its closing days in `extra_holidays`. The `emerging` part, with the smaller companies, can be left out. The FTSE 100 list is correct as of 21 December 2026 and leaves out three members that London prices in dollars or euros: Compass Group, IHG and Metlen. The FTSE 250 list is from the same date. Both need updating when the indexes change each quarter.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TB_PASSWORD` | made up, saved in the data folder | Password for signing in |
| `TB_PROVIDER` | `yahoo` | `yahoo` or `demo` |
| `TB_MARKET` | `uk` | Market file to use |
| `TB_COMMISSION` | `5` | Dealing fee per trade |
| `ANTHROPIC_API_KEY` | none | Turns on suggestions from Claude |
| `TB_CLAUDE_MODEL` | `claude-opus-5-6` | Claude model that studies the shares |
| `TB_TELEGRAM_TOKEN` | none | Your Telegram bot's token, for alerts |
| `TB_TELEGRAM_CHAT` | none | The Telegram chat to send alerts to |
| `TB_PORT` | `8080` | Port for Docker Compose |
| `TB_DATA_DIR` | `data` | Where the database goes, when run without Docker |

## API

The website and the iOS app use the same JSON API under `/api/v1`. `POST /api/v1/login` with `{"password": "…"}` returns a token to send as `Authorization: Bearer <token>`. The full description is at `/openapi.json`.

## Development

Needs [uv](https://docs.astral.sh/uv/).

```sh
TB_PROVIDER=demo TB_PASSWORD=dev uv run uvicorn --factory tradingbridge.app:build --reload --port 8080
TB_PASSWORD=dev uv run python tests/demo_server.py   # made-up prices and a stand-in for Claude
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The website is plain HTML, CSS and JavaScript in [`tradingbridge/web`](tradingbridge/web), with no build step.
