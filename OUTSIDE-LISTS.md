# Outside lists: research notes (9 Dec 2026)

Question: which public Solana fake / scam / verified-token lists can the page show **without a key or sign-up**, and do their terms allow it?
Everything below was read or called on 9 Dec 2026. "Terms" are the written terms found; where none were found it says so.

## Used (built locally, information only)

| Source | Endpoint | Key / sign-up | Rate limit | Terms and reuse | What it flags | Reliability notes |
|---|---|---|---|---|---|---|
| CoinGecko coin list (our own data) | `GET /coins/list?include_platform=true` (already fetched by the lookalike scan) | the existing Demo key | counts against the existing call budget (0 extra calls) | Same CoinGecko API terms as the rest of the project; attribution is already on the page | on / off CoinGecko's Solana list | A new real token is often unlisted: "not listed" is weak evidence. |
| Jupiter Token API v2 | `GET https://api.jup.ag/tokens/v2/search?query=<mint,mint,...>` (up to 100 mints) | none for the keyless tier ([portal setup](https://developers.jup.ag/docs/portal/setup)) | keyless 0.5 requests/s per the same page | [API docs](https://developers.jup.ag/docs/token-api/); [SDK & API License Agreement](https://developers.jup.ag/docs/legal/) and [Terms of Use](https://developers.jup.ag/docs/legal/terms-of-use.md) are general and say nothing specific about displaying list data (**needs Sultan's OK before go-live**) | `isVerified`, `tags`, `audit.isSus` | Real data; on the 60-mint snapshot SOL, USDC, USDT, EURC, PYUSD were verified and the lookalike USDT mints were `unknown` + `isSus`. `lite-api.jup.ag` is being retired (Jupiter's notice: 30 Oct 2026); use `api.jup.ag`. |
| RugCheck | `GET https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary` | none: "most endpoints are public"; keys only for paid features ([RugCheck API docs](https://fluxrpc.com/docs/rugcheck)) | free plan: cached reports, "limited requests per second", one at a time; the docs and pricing page disagree on the number, so the code stays at 1 request per 1.2 s and 20 tokens per run | No written terms found (`rugcheck.xyz/terms` is a JavaScript page with no readable text) (**needs Sultan's OK before go-live**) | risk score, risk list, LP lock | Score bands used: raw score under 1,000 good, 1,000 to 5,000 warning, over 5,000 danger (RugCheck's published bands). Treat as one opinion. |
| `community_reports.json` | local file | n/a | n/a | Sultan's own reviewed entries | "Community-reported (reviewed)" | Empty until Sultan adds an entry. |

## Rejected, and why

| Source | Why not |
|---|---|
| GoPlus token security API | The free tier works keyless, but its terms ask for an API key for production use and a "Powered by" logo; not used without Sultan's OK. |
| Birdeye | API key and sign-up required. |
| SolanaFM | Unmaintained. |
| `solana-labs/token-list`, `jup-ag/token-list` | Archived (jup-ag/token-list archived, last push 21 Apr 2025, no licence file); stale. |
| `jup-ag` banned-token CSV | Archived, unlicensed, last changed 2024. |
| `dappradar/scamTokenList` | EVM tokens, not Solana. |

## Proposal (not implemented): should any list affect the score?

No, not yet. All three are third-party opinions with unclear reuse terms and different error profiles; "unverified on Jupiter" describes most new honest tokens too. If Sultan wants one signal to count, the least risky is **Jupiter `audit.isSus = true`** as a "Other lists flag it" item of about -10 with an explanatory chip, because it needs a deliberate flag by the source and had no hits on SOL, USDC or USDT. It would change scores (so tests, the README block, the Worker twin and the video's numbers would all need to move together). Do not add it before submission without a re-run of the frozen numbers.
