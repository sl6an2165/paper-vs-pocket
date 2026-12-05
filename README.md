# Paper vs Pocket

**What Solana tokens are worth on paper, and what you could actually get out of the pools today.**

Wallets and screeners show *price × balance* and *FDV*. Neither tells you what a sale would pay. Paper vs Pocket uses CoinGecko onchain data to compare every token's headline valuation with the token-side liquidity in **all** of its pools, estimates the cost of exiting $1k and $10k, flags tokens whose ticker imitates a major asset (USDT, USDC, SOL, JUP and others), and checks any Solana wallet read-only: *paper value vs pocket value*.

- **Live page:** [sl6an2165.github.io/paper-vs-pocket](https://sl6an2165.github.io/paper-vs-pocket/) (GitHub Pages from `docs/`)
- **Run it without a key in about a second:** `make demo` (or `./demo.sh`) rebuilds the page from recorded real CoinGecko and Solana RPC responses.
- Educational, not investment advice. Data provided by [CoinGecko](https://www.coingecko.com/en/api?utm_source=paper-vs-pocket&utm_medium=referral).

![Case file](preview/1-case-file.png)

## What it found (snapshot 5 Dec 2026, 11:24–11:47 UTC)

| Case | On paper (FDV) | Token held in all its pools | What else the data shows |
|---|---|---|---|
| "USDC" `8ru8EnAh…Cvxz`: same ticker, not the canonical USDC mint, not in CoinGecko's coin list | **$1.00B** | **$47.12** | main pool TVL $876.7M, of which $7.91 is the other side; 24h volume $118.8k from 1 buy and 5 sells |
| "ՍЅᎠТ" `8dusxw…DzFv`: reads as USDT, uses Armenian, Cyrillic and Cherokee letters | **$85.49B** | **$6.6k** | main pool TVL $24.5M, of which $0.10 is the other side; 24h volume $76.5M from 1 buy and 1 sell |
| JESUS `HbPtyJ…fxgN` | **$14.21M** | **$536.70** | main pool TVL $13.76M, of which $135 is the other side; a $10k sale is estimated to lose about 95% |

Wallet check on **toly.sol** (`86xCnPeV69n6t3DnyGvkKobf9FdN2H9oiVDdaMpo2MMY`, a public address resolved through SNS): **$1.05M on paper vs about $159k estimated if each holding were sold into its pools (15%)**. Leave out its 1,694 SOL and it's $953k on paper vs about $65k. 953 of its 1,112 tokens have no CoinGecko price at all. Most of the gap is one token: SPDR shows $823.7k on paper, but its main pool holds only $13.8k of cash on the other side, so the estimate is capped at about $9.9k.

These numbers describe public data at one moment. A gap is a reason to look closer, not proof that anyone did anything wrong.

## Features

1. **Case file.** The most extreme valuation-vs-liquidity gaps in each snapshot, at the top of the page, with links to check every number on GeckoTerminal.
2. **Lookalike alert.** Folds Unicode lookalike letters to Latin (NFKC plus a hand-checked confusables map) and compares the token's mint with the canonical Solana mint from CoinGecko `/coins/list?include_platform=true`. Three levels: lookalike letters; same ticker but not in CoinGecko's coin list; same ticker but a different CoinGecko-listed coin (for example a bridged version).
3. **Top gaps.** About 60 Solana tokens from CoinGecko's top pools by 24h volume, sortable and searchable, with flags (GAP, EXIT10k, THIN POOL, SUSPECT TOP POOL, BONDING CURVE, CONCENTRATED and more).
4. **Check a wallet.** Read-only, with your address only. Balances come from Solana RPC (`getBalance`, `getTokenAccountsByOwner` for the Token and Token-2022 programs). Each holding is priced and scored with CoinGecko. You see paper vs pocket per token and for the whole wallet.
5. **Daily history.** Every live run saves `history/YYYY-MM-DD.csv` and `snapshots/YYYY-MM-DD.json`. The page shows how each token's gap and liquidity move over time, and which tokens lost the most liquidity since the day before.
6. **Shareable links.** `#token=<mint>` opens a token card and `#wallet=<address>` opens a wallet result. `?section=wallet` (or `case`, `lookalike`, `gaps`, `history`) shows one section only, for embeds.
7. **Read-only Solana Action (Blink).** `blink/server.py` serves a spec-compliant Action with two buttons, *Check token* and *Check my wallet*. It uses the `post` type, so nothing is ever signed. See [BLINK.md](BLINK.md).

| Wallet check | Shareable token card | Mobile |
|---|---|---|
| ![wallet](preview/2-wallet-check.png) | ![token](preview/3-share-token.png) | ![mobile](preview/4-mobile.png) |

## Setup

You need Python 3.9 or newer. There is nothing to install: it uses the standard library only.

```bash
git clone https://github.com/sl6an2165/paper-vs-pocket.git
cd paper-vs-pocket

make demo        # no key, no network: rebuilds report/index.html from recorded real responses
make test        # 27 unit tests + synthetic test mode
```

For live data you need your own free CoinGecko Demo key ([get one here](https://www.coingecko.com/en/api/pricing)). Put it in your shell, not in a file:

```bash
cp .env.example .env          # then paste your key into .env (git-ignored), or export it instead:
read -s -p "CoinGecko key: " COINGECKO_DEMO_API_KEY; export COINGECKO_DEMO_API_KEY; echo

make live                                   # screener + lookalikes; writes docs/index.html and history/
make wallet ADDR=<any Solana address>       # adds a read-only wallet check to the page
make blink                                  # local read-only Solana Action on http://127.0.0.1:8787
```

Windows: run the `python3 pvp.py ...` commands from the Makefile directly (`python` instead of `python3`).

**Budget.** A full live run uses about 15 CoinGecko calls, and repeat runs within 6 hours are served from `cache_data/`. Every run stops at 40 calls and at our own 3,000-a-month cap (the Demo plan allows 10,000). The key is sent only in the `x-cg-demo-api-key` header. It is never printed, logged or written to disk, and the tests check this.

**Daily run.** Schedule `make live` once a day, for example with cron at 10:00 local time, then commit `docs/`, `history/` and `snapshots/`. The page's history fills in from there.

## How CoinGecko API is used

CoinGecko data is the core of every number on the page.

| Endpoint | Used for |
|---|---|
| `GET /onchain/networks/solana/pools?sort=h24_volume_usd_desc&page=1..10` | discover the most-traded Solana tokens (pools under $1k TVL are skipped as wash-trading noise) |
| `GET /onchain/networks/solana/trending_pools` | add trending tokens |
| `GET /onchain/networks/solana/tokens/multi/{up to 30 mints}?include=top_pools&include_composition=true` | FDV, market cap, price, decimals, `total_reserve_in_usd` (token-side liquidity across all pools), launchpad status, and the main pool's two sides. Also used to price every wallet holding |
| `GET /coins/list?include_platform=true` (cached 7 days) | canonical Solana mints for USDT, USDC, SOL, JUP, BONK, WIF, JTO, PYTH, RAY, PYUSD, TRUMP and PUMP, plus which mints CoinGecko lists at all |
| `GET /onchain/search/pools?query=USDT|USDC&network=solana` | find same-ticker tokens outside the top pools for the lookalike alert |

Attribution: "Data provided by CoinGecko" appears in the header badge, next to each table and in the footer. "On-chain data provided by GeckoTerminal" sits under the onchain tables. Links follow the [attribution guide](https://brand.coingecko.com/resources/attribution-guide). Not affiliated with or endorsed by CoinGecko.

## How Solana is used

- **Onchain wallet data.** `getBalance` and `getTokenAccountsByOwner` for both SPL Token (`Tokenkeg…`) and Token-2022 (`Tokenz…`), in base64. The account layout is decoded in Python (`wallet.py`) and in the browser (BigInt base58). Native SOL is scored as wrapped SOL.
- **Every token is a Solana mint**, every pool is a Solana DEX pool (Raydium, Orca, Meteora, PumpSwap and others), and canonical mints are Solana platform addresses.
- **Solana Action / Blink.** A read-only Action (`blink/server.py`, `actions.json`) that returns the result as an inline `completed` action. "Check my wallet" uses the `account` field the Blink client sends, so the user's wallet checks itself without signing anything.
- No private key, seed phrase or signature is ever requested.

## Methodology (short)

Estimated loss selling $T = T / (R + T), where R is the USD value of the token held in its pools. This is constant-product maths at a consistent mid price, ignoring fees and MEV, so real losses are usually higher. In the wallet check, what you get is also capped at the cash on the other side of the pools. Concentrated-liquidity pools make it rough, and those rows are flagged. Gap = valuation (FDV preferred) / R. Full details, limits and thresholds are in [METHODOLOGY.md](METHODOLOGY.md) and on the page.

## Repository layout

```
pvp.py            screener, lookalike scan, wallet orchestration, CLI (--test | --demo | --live)
wallet.py         Solana RPC reader + paper-vs-pocket scoring
lookalike.py      Unicode skeletons + canonical-mint classification
page.py           the self-contained public page (no external scripts, fonts or images)
blink/server.py   read-only Solana Action
docs/             GitHub Pages output (index.html, icon.png)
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
