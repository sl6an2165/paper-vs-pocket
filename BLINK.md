# Read-only Solana Action (Blink)

**Status: code ready, hosting pending.** There are two implementations. `blink/server.py` (Python, local) and `worker/` (Cloudflare Worker, ready to deploy with the exact commands in [DEPLOY.md](DEPLOY.md)). Neither is publicly hosted yet.

`blink/server.py` is a working, spec-following [Solana Action](https://solana.com/docs/advanced/actions) that never asks anyone to sign anything. It runs locally today. To be used as a public Blink it needs a public HTTPS host, which is **not** set up yet (see "Hosting" below).

## Endpoints

| Method | Path | What it returns |
|---|---|---|
| GET | `/actions.json` | rules mapping `/liquidity-check` to the API path |
| GET / OPTIONS | `/api/actions/liquidity-check` | Action metadata: icon, title, description, two linked actions |
| POST | `/api/actions/liquidity-check?mint={mint}` | `type: "post"` with `links.next` as an inline `completed` action: "SYMBOL: $X on paper, $Y in pools", gap, estimated $1k and $10k exit cost, flags |
| POST | `/api/actions/liquidity-check?wallet=me` | the same for the caller's own wallet, using the `account` the Blink client sends in the POST body: paper vs pocket |

All responses carry the CORS headers the spec requires: `Access-Control-Allow-Origin: *`, `Access-Control-Allow-Methods: GET,POST,PUT,OPTIONS`, and `Access-Control-Allow-Headers: Content-Type, Authorization, Content-Encoding, Accept-Encoding`. They also send `X-Action-Version` and `X-Blockchain-Ids`.

Why `post`: in the Actions spec a `post` linked action "contains nothing to sign" and the client renders `links.next`. Using an inline `completed` action means the blink simply shows the result. There is no transaction and no message signing.

## Try it locally

```bash
python3 blink/server.py --port 8787
curl -s localhost:8787/api/actions/liquidity-check
curl -s -X POST "localhost:8787/api/actions/liquidity-check?mint=8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv" -d '{"account":"<any address>"}'
```

The token check works with no key, from the latest `docs/index.html` snapshot. Live lookups for other mints, and the wallet check, need `COINGECKO_DEMO_API_KEY` on the server.

Tested on 5 Dec 2026 against the local server: the metadata, both POST types and the OPTIONS CORS headers.

## Hosting (not done)

The recommended route is the Cloudflare Worker in `worker/`: see [DEPLOY.md](DEPLOY.md). The steps below are for hosting the Python server instead.

Any small Python host or serverless function with HTTPS works. Steps:
1. Deploy `blink/server.py` with `COINGECKO_DEMO_API_KEY` set as a server secret, and `PVP_PUBLIC_URL` pointing at the GitHub Pages site (for `icon.png`).
2. Serve `actions.json` at the domain root.
3. Check it with the Blinks Inspector, then share `https://<host>/liquidity-check`.

GitHub Pages alone cannot host it, because Actions need POST.
