# Deploying the hosted, keyless check (Cloudflare Worker)

**Status: live as of 7 Dec 2026, 17:31 Dubai time (UTC+4); updated 7 Dec 2026, 18:45 Dubai time** (big-wallet fix, self-refreshing Blink data). The Worker and the read-only Blink are hosted on the free Cloudflare Workers plan.

- Worker: https://paper-vs-pocket.paper-vs-pocket.workers.dev
- Health: `GET /health` returns `{"ok":true,"key_configured":true,"rpc_configured":true}`
- Blink: https://paper-vs-pocket.paper-vs-pocket.workers.dev/api/actions/liquidity-check
- Test the Blink: https://dial.to/?action=solana-action:https%3A%2F%2Fpaper-vs-pocket.paper-vs-pocket.workers.dev%2Fapi%2Factions%2Fliquidity-check
- Also in the [Blinks Inspector](https://www.blinks.xyz/inspector)

The public page at https://sl6an2165.github.io/paper-vs-pocket/ is pointed at this Worker. The wallet box reads "Check any Solana address now (no key needed)". Daily `make live` keeps that URL baked in (Makefile default `PVP_PROXY_URL`, not a secret).

## What it does

One small Worker that:
- **Proxies CoinGecko** with a server-side key, so visitors can check any wallet with no key. Only two read paths are allowed: `/onchain/networks/solana/tokens/multi/{≤30 mints}?include=top_pools&include_composition=true` and `/onchain/networks/solana/tokens/{mint}[/info]`. Everything else gets a 403. Answers are cached at the edge (5 minutes for prices, 12 hours for `/info`) under a cache key with no secret in it. Each client IP gets 30 requests a minute (HTTP 429 after that).
- **Relays read-only Solana RPC.** It takes one request at a time and allows only `getBalance`, `getTokenAccountsByOwner` (base64, the two token programs), `getAccountInfo` (base64) and `getTokenLargestAccounts`. `sendTransaction` and everything else are refused.
- **Serves the read-only Blink** (Solana Action): `GET /actions.json` and `GET|OPTIONS|POST /api/actions/liquidity-check?mint=…` or `?wallet=me`. There is nothing to sign.
  - **Token answers need no redeploy.** The Worker reads `docs/blink-data.json` from GitHub Pages at request time (10-minute edge cache). `pvp.py --live` writes that file next to the page, so the daily run refreshes the Blink. If that file is missing it reads the page's embedded JSON, and if both fail it asks CoinGecko live. There is no bundled copy to go stale.
  - **Wallet answers price native SOL first, then the largest balances** (`MAX_MINTS`, default 300 = 10 CoinGecko calls, inside the free plan's 50 outgoing requests per call). Anything over the limit is stated in the answer. The page does the same with 600.

The key never reaches the browser and is never echoed in a response.

## Secrets

| Name | Required | What |
|---|---|---|
| `COINGECKO_DEMO_API_KEY` | yes | CoinGecko Demo (or paid) API key |
| `SOLANA_RPC_URL` | for the wallet route | A Solana RPC URL that accepts server requests, for example a free-tier Helius or QuickNode endpoint. The public `api.mainnet-beta.solana.com` refuses requests from Cloudflare Workers ("Your IP or provider is blocked"; seen in local `wrangler dev` on 7 Dec 2026). Without it, the token check and the Blink token route still work. |

## Daily routine: nothing to add

The daily `make live` rewrites `docs/index.html` and `docs/blink-data.json`; pushing `docs/` is enough. Redeploy the Worker (`cd worker && npx wrangler deploy`) only when `worker/src/` changes.

## Exact commands (redeploy)

Run these from `worker/`, on a machine signed in to the same Cloudflare account. The free Workers plan is enough. Pipe secrets via stdin; never put them in a file in git or print them.

```bash
cd worker
npm install
npm test
# first time only: npx wrangler login
# pipe the key, not an `export VAR=` line:
#   python3 -c '...' | npx wrangler secret put COINGECKO_DEMO_API_KEY
npx wrangler secret put COINGECKO_DEMO_API_KEY
npx wrangler secret put SOLANA_RPC_URL
npx wrangler deploy
```

Live URL (account subdomain `paper-vs-pocket`):

```bash
W=https://paper-vs-pocket.paper-vs-pocket.workers.dev
curl -s $W/health                              # {"ok":true,"key_configured":true,"rpc_configured":true}
curl -s -X POST "$W/api/actions/liquidity-check?mint=EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v" -d '{"account":"11111111111111111111111111111111"}'
```

Then open the Blink at https://dial.to/?action=solana-action:https%3A%2F%2Fpaper-vs-pocket.paper-vs-pocket.workers.dev%2Fapi%2Factions%2Fliquidity-check or paste `$W/api/actions/liquidity-check` into the Blinks Inspector.

## Point the page at it

`make live` already passes `--proxy-url $(PVP_PROXY_URL)`, and the Makefile defaults that to the live Worker URL above. To rebuild and publish:

```bash
cd ..   # repo root
make live
# or: python3 pvp.py --live --proxy-url https://paper-vs-pocket.paper-vs-pocket.workers.dev
git add docs && git commit -m "Use hosted keyless check" && git push
```

With the URL set, the wallet box reads "Check any Solana address now (no key needed)", and the key and RPC fields are hidden.

## Local test without an account

```bash
cd worker && npm install
printf 'COINGECKO_DEMO_API_KEY=%s\n' "<your key>" > .dev.vars   # .dev.vars is git-ignored
npx wrangler dev --local --port 8799
curl -s localhost:8799/health
```

## Checks on 7 Dec 2026 (Dubai time)

Live Worker (17:30–17:31 Dubai time), after deploy and secrets:

- `GET /health`: `{"ok":true,"key_configured":true,"rpc_configured":true}`
- `GET /cg/onchain/networks/solana/tokens/EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v` and the allow-listed `tokens/multi` path: HTTP 200, USDC data from CoinGecko
- A disallowed CoinGecko path (`/cg/coins/bitcoin`): 403 `path not allowed`
- `POST /rpc` `getBalance` (read-only, Helius): HTTP 200, sane JSON-RPC result
- `POST /rpc` `sendTransaction`: 403 `method or params not allowed`
- `GET /actions.json`, Blink GET metadata (CORS and Action headers present)
- Blink POST `?mint=EPjFW…` (USDC): "USDC: $8.18B on paper, $302.82M in pools" plus flags, from the published snapshot
- Blink POST `?wallet=me` with a sample public account: paper vs pocket from live CoinGecko + RPC
- No response body or header leaked the CoinGecko key or the RPC URL

Earlier local `wrangler dev --local` results from 7 Dec 2026 are unchanged: allow-list, CORS, rate limit (429 after 30 requests a minute), and the public mainnet RPC refusing Worker IPs without `SOLANA_RPC_URL`.

## Big-wallet fix and Blink freshness, 7 Dec 2026 (Dubai time)

- **Cause of the toly.sol bug.** The live checks priced `Object.keys(amounts).slice(0, 150)`: the first 150 mints in the order the RPC returned the accounts, with native SOL added after the cut. toly.sol holds 1,114 tokens, so SOL was dropped and the $824k SPDR position (account 181) fell just outside the cut. The page showed about $2.2k against the saved $1.05M. Python's `check_wallet` had the same ordering (hidden by its 1,500 limit).
- **Fix.** Native SOL first, then the largest raw balances (`prioritizeMints` in the Worker and page, `wallet.prioritize` in Python). Both token programs were already read. Raw balance ignores decimals and price, so it is a heuristic; on toly.sol the top 150 by raw balance hold 86% of the saved paper value, 300 hold 90%.
- **Results (Dubai time, 18:40 onward).** Saved Dec 5 check: $1,047,233 paper, $159,227 pocket. Python, all 1,112 tokens priced: $1,073,018 paper, $157,385 pocket. Browser through the Worker, SOL plus the 599 largest balances: $1.08M paper, $162.4k pocket. Blink `?wallet=me`, SOL plus the 299 largest: $1.07M paper, about $153.6k pocket (14.4% kept).
