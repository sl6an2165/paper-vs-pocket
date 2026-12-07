# Deploying the hosted, keyless check (Cloudflare Worker)

**Status: code ready, hosting pending.** Nothing is deployed. No hosting account has been created. The Worker in `worker/` has been tested locally with `wrangler dev --local` (7 Dec 2026, Dubai time) and by its unit tests (`cd worker && npm test`).

## What it does

One small Worker that:
- **Proxies CoinGecko** with a server-side key, so visitors can check any wallet with no key. Only two read paths are allowed: `/onchain/networks/solana/tokens/multi/{≤30 mints}?include=top_pools&include_composition=true` and `/onchain/networks/solana/tokens/{mint}[/info]`. Everything else gets a 403. Answers are cached at the edge (5 minutes for prices, 12 hours for `/info`) under a cache key with no secret in it. Each client IP gets 30 requests a minute (HTTP 429 after that).
- **Relays read-only Solana RPC.** It takes one request at a time and allows only `getBalance`, `getTokenAccountsByOwner` (base64, the two token programs), `getAccountInfo` (base64) and `getTokenLargestAccounts`. `sendTransaction` and everything else are refused.
- **Serves the read-only Blink** (Solana Action): `GET /actions.json` and `GET|OPTIONS|POST /api/actions/liquidity-check?mint=…` or `?wallet=me`. There is nothing to sign.

The key never reaches the browser and is never echoed in a response.

## Secrets

| Name | Required | What |
|---|---|---|
| `COINGECKO_DEMO_API_KEY` | yes | CoinGecko Demo (or paid) API key |
| `SOLANA_RPC_URL` | for the wallet route | A Solana RPC URL that accepts server requests, for example a free-tier Helius or QuickNode endpoint. The public `api.mainnet-beta.solana.com` refuses requests from Cloudflare Workers ("Your IP or provider is blocked"; seen in local `wrangler dev` on 7 Dec 2026). Without it, the token check and the Blink token route still work. |

## Exact commands

Run these from `worker/`, on a machine where you are happy to sign in to Cloudflare. The free Workers plan is enough.

```bash
cd worker
npm install                                   # installs wrangler locally (no account needed)
npm test                                      # 7 unit tests, no network
npx wrangler login                            # opens a browser: sign in to YOUR Cloudflare account
npx wrangler secret put COINGECKO_DEMO_API_KEY  # paste the key when asked (never put it in a file in git)
npx wrangler secret put SOLANA_RPC_URL        # optional: provider RPC URL for the wallet route
npx wrangler deploy                           # prints https://paper-vs-pocket.<your-subdomain>.workers.dev
```

Check it:

```bash
W=https://paper-vs-pocket.<your-subdomain>.workers.dev
curl -s $W/health                              # {"ok":true,"key_configured":true,"rpc_configured":true}
curl -s -X POST "$W/api/actions/liquidity-check?mint=EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v" -d '{"account":"11111111111111111111111111111111"}'
```

Then paste `$W/api/actions/liquidity-check` into the Blinks Inspector (https://www.blinks.xyz/inspector) or https://dial.to to see the Blink.

## Point the page at it

The page uses the Worker only when a URL is configured. Otherwise it keeps the current behaviour, where visitors paste their own key and RPC URL.

```bash
cd ..   # repo root
PVP_PROXY_URL=https://paper-vs-pocket.<your-subdomain>.workers.dev make live
# or: python3 pvp.py --live --proxy-url https://paper-vs-pocket.<your-subdomain>.workers.dev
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

Results from 7 Dec 2026 (Dubai time):
- `/health`, `/actions.json`, the Blink GET and OPTIONS (all CORS and Action headers present), the Blink token POST (6FUs: "$109.13B on paper, $20.75 in pools" plus flags and on-chain red flags) and `/cg/…/tokens/multi/…`: all OK.
- A disallowed CoinGecko path and `sendTransaction`: 403.
- The rate limit: 429 after 30 requests a minute.
- `/rpc`: refused by the public mainnet RPC, as described above.
