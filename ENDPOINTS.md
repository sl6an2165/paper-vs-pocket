# Endpoints used

All CoinGecko calls go to `https://api.coingecko.com/api/v3` with the `x-cg-demo-api-key` header (Demo plan).

| Endpoint | Calls per live run | Cache |
|---|---|---|
| `/onchain/networks/solana/pools?sort=h24_volume_usd_desc&page=N` | up to 10 | 6 h |
| `/onchain/networks/solana/trending_pools?page=1` (with `--include-trending`) | 1 | 6 h |
| `/onchain/networks/solana/tokens/multi/{≤30 mints}?include=top_pools&include_composition=true` | 2 for 60 tokens, plus 1 per 30 wallet tokens not already fetched | 6 h |
| `/coins/list?include_platform=true` | 1 | 7 days |
| `/onchain/search/pools?query=USDT|USDC&network=solana&include=base_token,quote_token` | 2 | 6 h |
| `/onchain/networks/solana/tokens/{mint}/info` (holder count, top-10 share; trust signals) | up to 15, only when the RPC holder read fails | 12 h |

Solana JSON-RPC (default `https://api.mainnet-beta.solana.com`, no key): `getBalance`, and `getTokenAccountsByOwner` with `encoding: base64` for `TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA` and `TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb`. Cached for 10 minutes. The public endpoint refuses `getTokenAccountsByOwner` from browsers, so the in-page live checker asks for an RPC URL that accepts browser requests.

Measured on 5 Dec 2026: a full screener run uses about 15 calls; checking toly.sol (1,112 tokens) used about 38 more.

## On-chain trust signals (added 7 Dec 2026)

- Solana RPC `getAccountInfo` (base64) on each checked mint: the program owner (SPL Token or Token-2022), mint authority, freeze authority, supply and decimals.
- Solana RPC `getTokenLargestAccounts` for top-1 and top-10 share of supply. The public endpoint often answers HTTP 429 for this method, so after the first 429 the run stops asking and uses CoinGecko `/tokens/{mint}/info` instead.
- Pyth Hermes `https://hermes.pyth.network/v2/price_feeds?asset_type=crypto` (no key, cached 24 h), matched by symbol only.
- Measured on 7 Dec 2026: 13 tokens checked used 13 CoinGecko `/info` calls.
