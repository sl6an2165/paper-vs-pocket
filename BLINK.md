# Read-only Solana Action (Blink)

**Status: live as of 7 Dec 2026, 17:31 Dubai time (UTC+4); big-wallet fix and self-refreshing data added 7 Dec 2026, 18:45 Dubai time.** The Cloudflare Worker in `worker/` hosts the public Action. The Python server in `blink/server.py` is still available for local use.

- Action URL: https://paper-vs-pocket.paper-vs-pocket.workers.dev/api/actions/liquidity-check
- Manifest: https://paper-vs-pocket.paper-vs-pocket.workers.dev/actions.json
- Try it: https://dial.to/?action=solana-action:https%3A%2F%2Fpaper-vs-pocket.paper-vs-pocket.workers.dev%2Fapi%2Factions%2Fliquidity-check
- Inspector: paste the Action URL into https://www.blinks.xyz/inspector

The live page has a Blink section with the dial.to button, the Actions URL and a copy button: https://sl6an2165.github.io/paper-vs-pocket/#blink

Deploy and redeploy steps are in [DEPLOY.md](DEPLOY.md).

`blink/server.py` is a working, spec-following [Solana Action](https://solana.com/docs/advanced/actions) that never asks anyone to sign anything. It runs locally. The public HTTPS host is the Worker above (GitHub Pages cannot host it, because Actions need POST).

## Endpoints

| Method | Path | What it returns |
|---|---|---|
| GET | `/actions.json` | rules mapping `/liquidity-check` to the API path |
| GET / OPTIONS | `/api/actions/liquidity-check` | Action metadata: icon, title, description, two linked actions |
| POST | `/api/actions/liquidity-check?mint={mint}` | `type: "post"` with `links.next` as an inline `completed` action: "SYMBOL: $X on paper, $Y in pools", gap, estimated $1k and $10k exit cost, flags |
| POST | `/api/actions/liquidity-check?wallet=me` | the same for the caller's own wallet, using the `account` the Blink client sends in the POST body: paper vs pocket |

All responses carry the CORS headers the spec requires: `Access-Control-Allow-Origin: *`, `Access-Control-Allow-Methods: GET,POST,PUT,OPTIONS`, and `Access-Control-Allow-Headers: Content-Type, Authorization, Content-Encoding, Accept-Encoding`. They also send `X-Action-Version` and `X-Blockchain-Ids`.

Why `post`: in the Actions spec a `post` linked action "contains nothing to sign" and the client renders `links.next`. Using an inline `completed` action means the blink simply shows the result. There is no transaction and no message signing.

## Where the numbers come from

- **Token check (`?mint=`).** The Worker reads `docs/blink-data.json` from GitHub Pages at request time (10-minute edge cache). The daily run writes that file with the same numbers as the page, so no redeploy is needed. Fallbacks, in order: the page's embedded JSON, then a live CoinGecko lookup (the answer says which source it used). A token that is not in the snapshot is also looked up live.
- **Wallet check (`?wallet=me`).** Live: Solana `getBalance` and `getTokenAccountsByOwner` (both token programs), then CoinGecko `tokens/multi` in batches of 30. Native SOL is priced first, then the largest raw balances, up to 300 mints. If the wallet has more, the answer says how many smaller ones were left unpriced, so the totals can only be higher. It is a live check: balances, CoinGecko prices and pool depth are read at request time, so its totals can differ from the saved wallet check on the page, which comes from an earlier run. For example, on 11 Dec 2026 the Blink gave toly.sol $13.94M on paper against $142.41k pocket, while the saved check on the page (9 Dec 2026, 17:29 UTC) shows $1.09M against $167.0k. The balances were almost the same (1,115 mints held now, 1,114 in the saved check; one new mint, at position 189 in the pricing order). The gap came from CoinGecko prices: $TZU, KABO and $SOS had no CoinGecko price in the recorded responses of 5 and 7 Dec, but CoinGecko returned prices for them on 11 Dec, while the token side of their pools was worth about $0.09, $0.02 and $0.72. Together with PIF and USE they add about $12.95M of paper value and about $0 of pocket value. The 300-mint limit is not the cause: the saved check priced every mint it held.

## Try it locally

```bash
python3 blink/server.py --port 8787
curl -s localhost:8787/api/actions/liquidity-check
curl -s -X POST "localhost:8787/api/actions/liquidity-check?mint=8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv" -d '{"account":"<any address>"}'
```

The token check works with no key, from the latest published snapshot. Live lookups for other mints, and the wallet check, need `COINGECKO_DEMO_API_KEY` on the server.

Tested on 5 Dec 2026 against the local server: the metadata, both POST types and the OPTIONS CORS headers. Tested on 7 Dec 2026 against the live Worker: health, metadata, USDC token POST, and a wallet POST with a public account; nothing to sign, and no secret in the response.

## Hosting

The public host is the Cloudflare Worker in `worker/`: see [DEPLOY.md](DEPLOY.md).

The steps below are only if you want to host the Python server instead.

Any small Python host or serverless function with HTTPS works. Steps:
1. Deploy `blink/server.py` with `COINGECKO_DEMO_API_KEY` set as a server secret, and `PVP_PUBLIC_URL` pointing at the GitHub Pages site (for `icon.png`).
2. Serve `actions.json` at the domain root.
3. Check it with the Blinks Inspector, then share `https://<host>/liquidity-check`.

GitHub Pages alone cannot host it, because Actions need POST.
