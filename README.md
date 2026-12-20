# Paper vs Pocket

**What Solana tokens are worth on paper, and what you could actually get out of the pools today.**

Wallets and screeners show *price × balance* and *FDV*. Neither tells you what a sale would pay. Paper vs Pocket uses CoinGecko onchain data to compare every token's headline valuation with the token-side liquidity in **all** of its pools, estimates the cost of exiting $1k and $10k, detects tokens whose ticker imitates a major asset (USDT, USDC, SOL, JUP and others), and checks any Solana wallet read-only: *paper value vs pocket value*.

- **Live page:** [sl6an2165.github.io/paper-vs-pocket](https://sl6an2165.github.io/paper-vs-pocket/) (GitHub Pages from `docs/`)
- **Demo video (under 3 minutes):** [YouTube](https://youtu.be/0m8jske9L9Y)
- **Run it without a key in about a second:** `make demo` (or `./demo.sh`) rebuilds the page from recorded real CoinGecko and Solana RPC responses.
- **Also on the page:** a **Best pair** tab (where is it cheapest to sell a token, USDC, USDT or SOL, with a slippage meter and "price out of line" checks), **outside-list chips** (Jupiter, CoinGecko's coin list; information only, never part of a score), a **Report a fake** form (tokens, not people; reviewed by hand) and a dispute form. See [METHODOLOGY.md](METHODOLOGY.md).
- Educational, not investment advice. Data provided by [CoinGecko](https://www.coingecko.com/en/api?utm_source=paper-vs-pocket&utm_medium=referral).

![Case file: MONERO and Starknet, headline valuation vs the token held in all its pools, with the liquidity trust meter](preview/1-case-file.png)

<!-- AUTO:FINDINGS START (rewritten by `make live` from the published page data; do not edit by hand) -->

## 30-second tour (figures from the live page, snapshot 20 Dec 2026, 10:03 Dubai time (UTC+4) / 06:03 UTC)

1. **A token worth $85.56B on paper with as little as $6.6k in its pools (UNSTABLE: range $6.6k to $769.20M over 6 daily runs, latest $7.3k):** [open the card](https://sl6an2165.github.io/paper-vs-pocket/#token=8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv). The ticker reads as USDT but is not CoinGecko's canonical USDT mint. The card leads with its Liquidity trust meter (0/100, Very high concern), then shows the gap, the day-to-day range, the UNSTABLE / CIRCULAR TVL labels, on-chain red flags, and a GeckoTerminal link on every number.
2. **A real wallet, paper vs pocket:** [toly.sol](https://sl6an2165.github.io/paper-vs-pocket/#wallet=86xCnPeV69n6t3DnyGvkKobf9FdN2H9oiVDdaMpo2MMY) holds $1.09M on paper, with about $167.0k estimated if it sold into the pools (saved check, 9 Dec 2026, 21:29 Dubai time (UTC+4)). Tick "Exclude native SOL" to see the rest.
3. **Fake "USDT" tickers:** [the lookalike alert](https://sl6an2165.github.io/paper-vs-pocket/#lookalike) lists 2 tokens whose ticker reads as a major stablecoin but whose mint is not the canonical one.

## What it found (live page snapshot 20 Dec 2026, 10:03 Dubai time (UTC+4) / 06:03 UTC)

The page is rebuilt from a live CoinGecko run each day, and this block is rewritten from the same data. Every number on the page links to GeckoTerminal so you can check it.

| Case | On paper | Token held in all its pools | What else the data shows |
|---|---|---|---|
| "ՍЅᎠТ" `8dusxw…3DzFv`: reads as USDT, uses Armenian, Cyrillic, Cherokee letters, not the canonical mint | **$85.56B** (FDV) | **as little as $6.6k** (range $6.6k to $769.20M over 6 daily runs, latest $7.3k) | **Liquidity trust 0/100 (Very high concern)**: pool liquidity not counted −50; lookalike of a major token −35; liquidity swings wildly −25; top 10 holders own 90%+ −10; paired with another lookalike −10; top pool is mostly the other token −10; ticker uses unusual letters −10. **UNSTABLE**: Its pool liquidity ranged $6.6k to $769.20M over 6 daily runs (116.8k×). Top 10 holders own 97.7% of supply across 676 holders (one of them may be a pool). Gap above 1,000× on 4 of 6 days. |
| "ՍЅᎠТ" `6FUsoD…AuJjD`: reads as USDT, uses Armenian, Cyrillic, Cherokee letters, not the canonical mint | **$84.98B** (FDV) | **as little as $5.50** (range $5.50 to $1.22B over 6 daily runs, latest $6.7k) | **Liquidity trust 0/100 (Very high concern)**: pool liquidity not counted −50; lookalike of a major token −35; liquidity swings wildly −25; pool value is circular −20; top 10 holders own 90%+ −10; paired with another lookalike −10; ticker uses unusual letters −10. **UNSTABLE** + **CIRCULAR TVL**: Its main pool's $1.5B TVL is almost all the token itself (other side $1.7k), so that TVL is priced by the token's own price. Its pool liquidity ranged $5.50 to $1.22B over 6 daily runs (221.8M×). Top 10 holders own 96.3% of supply across 173 holders (one of them may be a pool). Gap above 1,000× on 4 of 6 days. |
| MUSK `D4BPL1…9rN5x` | **$342.58M** (FDV) | **$45.7k** | **Liquidity trust 70/100 (Mixed)**: valuation 1,000×+ the money in pools −20; selling $10k loses 10%+ −10. Its pool liquidity ranged $45.7k to $55.2k over 2 daily runs (1.2×). |
| MONERO `Fizs9s…eMqNE` (an unrelated Solana token that shares the name); 1 other mint shares this name | **$2.12B** (FDV) | **$476.2k** | **Liquidity trust 15/100 (Very high concern)**: pool liquidity not counted −50; pool value is circular −20; top 10 holders own 90%+ −10; concentrated-liquidity pool −5. **CIRCULAR TVL**: Its main pool's $1.1B TVL is almost all the token itself (other side $119.3k), so that TVL is priced by the token's own price. Its pool liquidity ranged $476.2k to $604.4k over 2 daily runs (1.3×). |

Liquidity trust is a rule-based 0–100 data-quality score (100 minus listed deductions). Lookalike mints are capped at 24 (red band). Liquidity earns no credit next to another lookalike, a circular TVL, a thin or under-7-day-old pool, or an unknown asset. On-chain checks (mint/freeze authority, top holders) ran on 15 of 60 tokens this run; the rest are marked unchecked and cannot score above 79 (Mixed), except SOL, USDC and USDT. Only 12 canonical tickers are checked for lookalikes. The points table is in [METHODOLOGY.md](METHODOLOGY.md#liquidity-trust-meter). Educational, not investment advice.

On-chain trust signals: 15 lookalike and case-file tokens were checked. **12 show at least one red flag**. Mint authority still set: 0. Freeze authority still set: 0. Holder concentration comes from Solana RPC or, when it rate-limits, CoinGecko's onchain token info.

Wallet check on **toly.sol** (`86xCnPeV69n6t3DnyGvkKobf9FdN2H9oiVDdaMpo2MMY`, saved check 9 Dec 2026, 21:29 Dubai time (UTC+4)): **$1.09M on paper vs about $167.0k estimated if each holding were sold into its pools (15%)**. Leave out its native SOL and it's $978.7k on paper vs about $60.1k. 965 of its 1,114 tokens have no CoinGecko price.

**An honest note on unstable numbers.** UNSTABLE this snapshot (largest daily reading of pool liquidity at least 50× the smallest): ՍЅᎠТ `8dusxw…3DzFv` (pool liquidity $6.6k to $769.20M over 6 runs, 116.8k×); ՍЅᎠТ `6FUsoD…AuJjD` (pool liquidity $5.50 to $1.22B over 6 runs, 221.8M×). CIRCULAR TVL, a separate label (the main pool's TVL is priced by the token's own price): ՍЅᎠТ `6FUsoD…AuJjD`, MONERO `Fizs9s…eMqNE`, MONERO `E1hiLS…2gn7B`. CoinGecko reports pool liquidity in dollars, and for thin or self-paired pools that dollar value can swing by orders of magnitude from one day to the next. We do not hide those days: we show the range and rank the case file by gaps that held on two or more days.

These numbers describe public data at one moment. A gap or a red flag is a reason to look closer, not proof that anyone did anything wrong.

<!-- AUTO:FINDINGS END -->

## Features

1. **Case file.** The most extreme valuation-vs-liquidity gaps in each snapshot, at the top of the page, with links to check every number on GeckoTerminal.
2. **Lookalike alert.** Folds Unicode lookalike letters to Latin (NFKC plus a hand-checked confusables map) and compares the token's mint with the canonical Solana mint from CoinGecko `/coins/list?include_platform=true`. Three levels: lookalike letters; same ticker but not in CoinGecko's coin list; same ticker but a different CoinGecko-listed coin (for example a bridged version).
3. **Top gaps.** About 60 Solana tokens from CoinGecko's top pools by 24h volume, sortable and searchable, with flags (GAP, EXIT10k, THIN POOL, SUSPECT TOP POOL, BONDING CURVE, CONCENTRATED and more).
4. **Check a wallet.** Read-only, with your address only. Balances come from Solana RPC (`getBalance`, `getTokenAccountsByOwner` for the Token and Token-2022 programs). Each holding is priced and scored with CoinGecko. You see paper vs pocket per token and for the whole wallet. Native SOL is priced first, then the largest balances, so a wallet with over a thousand airdropped tokens still comes out right (toly.sol: about $1.07M on paper, saved check $1.05M). See METHODOLOGY.md.
5. **Daily history.** Every live run saves `history/YYYY-MM-DD.csv` and `snapshots/YYYY-MM-DD.json`. The page shows how each token's gap and liquidity move over time, and which tokens lost the most liquidity since the day before.
6. **Shareable links.** `#token=<mint>` opens a token card and `#wallet=<address>` opens a wallet result. `?section=wallet` (or `case`, `lookalike`, `gaps`, `history`) shows one section only, for embeds.
7. **Unstable-number labels.** **UNSTABLE** means the largest daily reading of a token's pool liquidity is 50× or more the smallest. **CIRCULAR TVL** is a separate label: the main pool's other side is under 0.1% of its TVL. The case file ranks gaps that persist for two or more days first and shows the range.
8. **On-chain trust signals (red flags).** For flagged, lookalike and case-file tokens (up to 15 per run), it reads the mint account from Solana RPC (SPL Token and Token-2022) to see whether the **mint authority** (more can be created) or **freeze authority** (balances can be frozen) is still set. It measures **top-holder concentration** with `getTokenLargestAccounts` ÷ supply, falling back to CoinGecko's `/tokens/{mint}/info` holder distribution when the public RPC rate-limits. It also checks **Pyth** price feeds by symbol: Pyth has no mint field, so the page only says "real USDT has a Pyth feed; this mint is not the canonical one" and never claims a feed covers a mint. Results are cached for 12 hours. The wording is "red flags", never a verdict.
9. **Read-only Solana Action (Blink), live.** The Cloudflare Worker serves a spec-compliant Action with two buttons, *Check token* and *Check my wallet*. It uses the `post` type, so nothing is ever signed. Try it on [dial.to](https://dial.to/?action=solana-action:https%3A%2F%2Fpaper-vs-pocket.paper-vs-pocket.workers.dev%2Fapi%2Factions%2Fliquidity-check); the [live page](https://sl6an2165.github.io/paper-vs-pocket/#blink) has a Blink section with the link and the Actions URL. Token answers read the snapshot published with the page (`docs/blink-data.json`, refreshed by every daily run, no redeploy). `blink/server.py` still runs locally. See [BLINK.md](BLINK.md).
10. **Hosted keyless check, live.** The Cloudflare Worker at https://paper-vs-pocket.paper-vs-pocket.workers.dev proxies CoinGecko with a server-side key (allow-listed paths, edge cache, 30 requests a minute per IP) and relays read-only RPC. The page's wallet box needs no key. See [DEPLOY.md](DEPLOY.md).
11. **Liquidity trust meter.** A rule-based 0–100 data-quality score on every card, built only from the checks above: start at 100, subtract listed points per flag (CIRCULAR TVL, UNSTABLE, lookalike mint, a lookalike on the other side of the pool, mint/freeze authority, the paper-to-pocket gap, the $10k exit cost). A lookalike is hard-capped inside the red band (24), a token without on-chain mint/freeze/holder reads is marked **unchecked** and capped at 79 (Mixed) except SOL, USDC and USDT, and liquidity earns no credit next to another lookalike, a circular TVL, a thin or under-7-day-old pool or an unknown asset (an asset counts as real if it is SOL, USDC, USDT or listed by CoinGecko with at least a $10M market cap, an arbitrary threshold). Only 12 canonical tickers are checked for lookalikes. The page shows how many tokens got the on-chain checks each run. Bands are Lower concern, Mixed, High concern and Very high concern. The same score appears on the page, in this README, in both Blink implementations and in the wallet check. Points table in [METHODOLOGY.md](METHODOLOGY.md#liquidity-trust-meter). Educational, not investment advice.

| Wallet check (1440 px) | Lookalike alert and watchlist (1280 px) | Watchlist on a phone (390 px) |
|---|---|---|
| ![Wallet check: toly.sol, $1.09M on paper vs $167.0k estimated](preview/2-wallet-check.png) | ![Lookalike alert with the watchlist of lookalikes detected on earlier runs](preview/3-share-token.png) | ![Watchlist on a 390 px phone](preview/4-mobile.png) |

## Setup

You need Python 3.9 or newer. There is nothing to install: it uses the standard library only.

```bash
git clone https://github.com/sl6an2165/paper-vs-pocket.git
cd paper-vs-pocket

make demo        # no key, no network: rebuilds report/index.html from recorded real responses
make test        # 374 Python unit tests (a few skip without node, Playwright with Chrome, or gitleaks; the 84 tests of ci/daily_guard.py run separately: python3 tests/test_daily_guard.py) + synthetic test mode (cd worker && npm test: 19 more)
```

For live data you need your own free CoinGecko Demo key ([get one here](https://www.coingecko.com/en/api/pricing)). Put it in your shell, not in a file:

```bash
cp .env.example .env          # then paste your key into .env (git-ignored), or export it instead:
read -s -p "CoinGecko key: " COINGECKO_DEMO_API_KEY; export COINGECKO_DEMO_API_KEY; echo

make live                                   # screener + lookalikes; writes docs/index.html and history/
make wallet ADDR=<any Solana address>       # adds a read-only wallet check to the page
make live-pairs                             # same as `make live` (the Best pair tab is on by default; own cap of 25 CoinGecko calls)
make live PVP_FLAGS=--no-pairs              # the daily run WITHOUT the Best pair tab (it is on by default)
make blink                                  # local read-only Solana Action on http://127.0.0.1:8787
```

Windows: run the `python3 pvp.py ...` commands from the Makefile directly (`python` instead of `python3`).

**Budget.** A full live run uses about 15 CoinGecko calls (plus 3 for each token whose top pool looks fake and gets its main pool re-checked, at most 3 tokens, so at most 9 more; the 9 Dec data needed 6), and repeat runs within 6 hours are served from `cache_data/`. Every run stops at 40 calls and at our own 3,000-a-month cap (the Demo plan allows 10,000). The key is sent only in the `x-cg-demo-api-key` header. It is never printed, logged or written to disk, and the tests check this.

**Best pair tab.** Built by the daily run (`make live`): it is **on by default** since 10 Dec 2026, and `make live PVP_FLAGS=--no-pairs` leaves it out. It is refreshed daily when the budget allows. If a pairs run fails, the last pairs snapshot is carried forward and the page is still written. A partial run never overwrites a full snapshot: after 3 pool-list failures in a row it stops asking, and if it found fewer than 20 tokens the last full snapshot is kept (while it is under 7 days old); otherwise the short run is published and the tab says "Short list: N of 20 tokens". It has its own cap of 25 CoinGecko calls: one pool list per token for the 20 largest tokens by volume **that have at least one eligible pool** (a token with none is left out and the next one by volume takes its place, up to 12 more looked at, as far as the cap allows; at most 23 pool lists, 2 calls kept for up to 4 composition checks; a list already fetched for the main-pool check comes from the cache). Jupiter is read keyless, capped (at most 2 token-list requests and 64 quotes) and cached; if it is down the page still builds. Pool fees come from public on-chain data only: each Orca, Raydium and Meteora DLMM pool's own account, read through Solana RPC (`getMultipleAccounts`, about 3 calls a run, batched, capped at 8, timed out at 15 s, kept in the snapshot and reused for 7 days; these are Solana RPC calls, not CoinGecko calls, and do not count against the CoinGecko budget). No DEX website or API is called. Else the fee in the pool name, else an assumed 0.25%; the card says which, and marks "base fee, can be higher" for adaptive or dynamic fees. Layouts and SDK sources are in [METHODOLOGY.md](METHODOLOGY.md), terms in [OUTSIDE-LISTS.md](OUTSIDE-LISTS.md).

**CoinGecko calls per day.** The daily run without the Best pair tab: about 23 to 32 (23 on 9 Dec, 32 on 10 Dec). With the Best pair tab (now the default): the same plus at most 25 = at most about 57. Both are far inside the Demo plan's 10,000 a month and our own 3,000 cap. A pairs run on 10 Dec with a warm cache made 21 calls. The pool-fee calls (about 6) and Jupiter quotes go to other services, not CoinGecko. **Combined daily budget: 57 calls, a hard limit** (`DAILY_COINGECKO_BUDGET` in `pvp.py`, the only place the number is written). The main run keeps its own limit of 40. The Best pair run gets min(25, 57 − calls the main run already made): 25 on a normal day (the main run used 32 on 10 Dec), 17 when the main run uses all 40. If nothing is left (0 or less) the Best pair run is skipped and the last pairs snapshot is carried forward, with its own timestamp; the page still marks it old after 48 hours and hides it after 7 days. Retries after an error are requests too, so they respect the same limits. Cache hits cost nothing.

**Daily run.** Runs by itself on GitHub; see [Automatic daily refresh](#automatic-daily-refresh-for-judges) below. `make live` passes the public Worker URL (`PVP_PROXY_URL`, defaulted in the Makefile) so the published page keeps the keyless wallet check. The page shows "Last updated … Dubai time" and a history chart with one point per daily run since 5 Dec 2026.

## Automatic daily refresh (for judges)

No bot or person runs the daily update. A scheduled **GitHub Actions** workflow does it: [`ci/daily.yml`](ci/daily.yml), installed as `.github/workflows/daily.yml`.

- **What runs:** `make live`, which builds the daily snapshot and the Best pair tab. The tests and the secrets check run before and after it, and today's `docs/`, `history/`, `snapshots/` and `README.md` are committed to `main`, which GitHub Pages serves. Each commit links the Actions run that made it.
- **When:** every day at **05:37 UTC (09:37 Dubai)**. A backup run at 07:47 UTC makes 0 API calls if today is already done.
- **Safety:**
  - At most **57 CoinGecko calls per day across all runs.** Every run records its count, and a run that can't read today's count makes no call.
  - It never commits a failed or partial run, and a failed run turns red while the live page keeps the last good snapshot.
  - Trust-check drops and rate limits show as warnings.
  - It never force-pushes, and two runs never overlap.
- **Run it by hand:** go to **Actions**, open **Daily snapshot**, and click **Run workflow**. `dry_run` skips the commit. On a day that's already done, tick `force` too.
- **The key:** the CoinGecko Demo key is a GitHub **repository secret**, given only to the one step that calls CoinGecko. It is never in the repo and never printed. Forks need their own free Demo key, or can use `make demo` with no key.

Why GitHub Actions and not a Cloudflare cron: [AUTOMATION.md](AUTOMATION.md). One-time setup: [SETUP-SECRET.md](SETUP-SECRET.md).

## Keys and plans

Short note for judges: **nothing a visitor opens needs a key or a paid plan.**

| What | Needs | Free or paid | Without it |
|---|---|---|---|
| The published page (GitHub Pages) | Nothing. It is a static file with the day's data built in | Free | Works as it is |
| `--demo` and `--test` | Nothing. They use recorded responses | Free | Work as they are |
| The daily live refresh (`make live`) | `COINGECKO_DEMO_API_KEY` | Free: the CoinGecko Demo plan, 10,000 calls a month and 100 calls a minute | No new daily snapshot; the last published page stays up |
| "Check any wallet" box and the Blink, through the hosted Worker | The same CoinGecko Demo key, stored as a Worker secret | Free (Cloudflare Workers free plan) | The saved wallet checks and the saved token snapshot are still shown |
| The Worker's wallet lookups (balances, token accounts) | `SOLANA_RPC_URL`, a Solana RPC address; the public mainnet endpoint refuses Cloudflare Workers. A free-tier Helius or QuickNode endpoint is enough | Free tier | The wallet check through the Worker cannot run; the token check and the Blink token route still work |
| Best pair pool fees (Orca, Raydium, Meteora DLMM) | No key: public on-chain data via the Solana RPC the run already uses (`--rpc`; the optional `SOLANA_RPC_URL`, else the public mainnet RPC) | Free | The card falls back to the fee in the pool name or an assumed 0.25% |
| Jupiter quotes and token lists | No key | Free, public API | The Jupiter comparison is left out |

No key is committed to this repository. The tests and `make check-secrets` look for key-shaped strings.

**Daily CoinGecko budget.** One daily run (main run plus the Best pair tab) is held to **57 CoinGecko calls**, a single constant (`DAILY_COINGECKO_BUDGET`). The main run keeps its limit of 40, and a larger `--max-calls` (say 80) is held to 57, so it cannot take the day over; the Best pair run gets min(25, 57 − calls the main run already made), and is skipped, with the last pairs snapshot carried forward, when nothing is left. The scheduled workflow makes the 57 hold per UTC day across all of a day's runs: it passes what is left with `--daily-budget` (which can only lower the budget) and reads each run's count back from `--calls-ledger`, which is written even when a run fails. The free Demo plan allows 10,000 calls a month.

## How CoinGecko API is used

CoinGecko data is the core of every number on the page.

| Endpoint | Used for |
|---|---|
| `GET /onchain/networks/solana/pools?sort=h24_volume_usd_desc&page=1..10` | discover the most-traded Solana tokens (pools under $1k TVL are skipped as wash-trading noise) |
| `GET /onchain/networks/solana/trending_pools` | add trending tokens |
| `GET /onchain/networks/solana/tokens/multi/{up to 30 mints}?include=top_pools&include_composition=true` | FDV, market cap, price, decimals, `total_reserve_in_usd` (token-side liquidity across all pools), launchpad status, and the main pool's two sides. Also used to price every wallet holding |
| `GET /onchain/networks/solana/tokens/{mint}/pools` (sorted by 24h volume, and unsorted) and `GET /onchain/networks/solana/pools/multi/{up to 30 addresses}?include_composition=true` | only for a token whose top pool looks fake (the SUSPECT TOP POOL test): find the pool holding the most real SOL, USDC or USDT, 3 calls per token, at most 3 tokens per run; skipped unless 20 calls remain for the rest of the run |
| `GET /coins/list?include_platform=true` (cached 7 days) | canonical Solana mints for USDT, USDC, SOL, JUP, BONK, WIF, JTO, PYTH, RAY, PYUSD, TRUMP and PUMP, plus which mints CoinGecko lists at all |
| `GET /onchain/search/pools?query=USDT|USDC&network=solana` | find same-ticker tokens outside the top pools for the lookalike alert |
| `GET /onchain/networks/solana/tokens/{mint}/info` (cached 12 h) | holder count and top-10 holder share, used for the concentration red flag when the public RPC rate-limits |

Attribution: "Data provided by CoinGecko" appears in the header badge, next to each table and in the footer. "On-chain data provided by GeckoTerminal" sits under the onchain tables. Links follow the [attribution guide](https://brand.coingecko.com/resources/attribution-guide). Not affiliated with or endorsed by CoinGecko.

## How Solana is used

- **Onchain wallet data.** `getBalance` and `getTokenAccountsByOwner` for both SPL Token (`Tokenkeg…`) and Token-2022 (`Tokenz…`), in base64. The account layout is decoded in Python (`wallet.py`) and in the browser (BigInt base58). Native SOL is scored as wrapped SOL.
- **Every token is a Solana mint**, every pool is a Solana DEX pool (Raydium, Orca, Meteora, PumpSwap and others), and canonical mints are Solana platform addresses.
- **On-chain trust signals.** `getAccountInfo` on each flagged mint, decoded byte by byte in `trust.py` (mint authority COption at 0–36, supply at 36–44, decimals at 44, freeze authority at 46–82; identical for Token-2022), plus `getTokenLargestAccounts` for top-holder concentration. Pyth Hermes (`/v2/price_feeds`) is matched by symbol only.
- **Solana Action / Blink.** A read-only Action, live at https://paper-vs-pocket.paper-vs-pocket.workers.dev/api/actions/liquidity-check (`blink/server.py` locally), that returns the result as an inline `completed` action. "Check my wallet" uses the `account` field the Blink client sends, so the user's wallet checks itself without signing anything.
- No private key, seed phrase or signature is ever requested.

## Methodology (short)

Estimated loss selling $T = T / (R + T), where R is the USD value of the token held in its pools. This is constant-product maths at a consistent mid price, ignoring fees and MEV, so real losses are usually higher. In the wallet check, what you get is also capped at the cash on the other side of the pools. Concentrated-liquidity pools make it rough, and those rows are flagged. Gap = valuation (FDV preferred) / R. Full details, limits and thresholds are in [METHODOLOGY.md](METHODOLOGY.md) and on the page.

## Repository layout

```
pvp.py            screener, lookalike scan, wallet orchestration, CLI (--test | --demo | --live)
wallet.py         Solana RPC reader + paper-vs-pocket scoring
lookalike.py      Unicode skeletons + canonical-mint classification
page.py           the self-contained public page (no external scripts or fonts)
trust.py          on-chain red flags: mint/freeze authority, holder concentration, Pyth feed check
mainpool.py       picks the main pool by real liquidity when CoinGecko's top pool looks fake (3 extra calls per such token)
trustmeter.py     liquidity trust meter: the one rule table and scoring function (JS twin: worker/src/trustmeter.js)
worker/           live Cloudflare Worker: keyless CoinGecko proxy, read-only RPC relay, Blink (DEPLOY.md)
blink/server.py   read-only Solana Action
docs/             GitHub Pages output (index.html, icon.png, og.png)
ci/daily.yml      the scheduled daily refresh (installed as .github/workflows/daily.yml; AUTOMATION.md)
ci/daily_guard.py per-day call budget, output, day-over-day and path checks the daily workflow runs before it commits
history/          one CSV per daily live run
snapshots/        daily liquidity snapshots (drives "liquidity vs previous day")
wallets/          saved wallet checks (JSON + CSV)
fixtures/         synthetic test sample + recorded/ real responses for make demo
tests/            unit tests (no key, no network)
```

## Built during the hackathon

Everything in this repo was written from 1 Dec 2026 onward for the CoinGecko × Superteam "Long Tail" hackathon (Analytics, Data & Media track).

## License

MIT. See [LICENSE](LICENSE). Data © its providers. CoinGecko and GeckoTerminal data is used under their API terms with attribution.

*Educational, not investment advice. Nothing here recommends buying, selling or holding any token. Figures are estimates from public data and may be wrong.*
