# Outside lists: research notes (9 Dec 2026)

Question: which public Solana fake / scam / verified-token lists can the page show **without a key or sign-up**, and do their terms allow it?
Everything below was read or called on 9 Dec 2026. "Terms" are the written terms found; where none were found it says so.

## Used (built locally, information only)

| Source | Endpoint | Key / sign-up | Rate limit | Terms and reuse | What it flags | Reliability notes |
|---|---|---|---|---|---|---|
| CoinGecko coin list (our own data) | `GET /coins/list?include_platform=true` (already fetched by the lookalike scan) | the existing Demo key | counts against the existing call budget (0 extra calls) | Same CoinGecko API terms as the rest of the project; attribution is already on the page | on / off CoinGecko's Solana list | A new real token is often unlisted: "not listed" is weak evidence. |
| Jupiter Token API v2 | `GET https://api.jup.ag/tokens/v2/search?query=<mint,mint,...>` (up to 100 mints) | none for the keyless tier ([portal setup](https://developers.jup.ag/docs/portal/setup)) | keyless 0.5 requests/s per the same page | [API docs](https://developers.jup.ag/docs/token-api/); [SDK & API License Agreement](https://developers.jup.ag/docs/legal/) and [Terms of Use](https://developers.jup.ag/docs/legal/terms-of-use.md) are general and say nothing specific about displaying list data (**needs Sultan's OK before go-live**) | `isVerified`, `tags`, `audit.isSus` | Real data; on the 60-mint snapshot SOL, USDC, USDT, EURC, PYUSD were verified and the lookalike USDT mints were `unknown` + `isSus`. `lite-api.jup.ag` is being retired (Jupiter's notice: 30 Oct 2026); use `api.jup.ag`. |
| `community_reports.json` | local file | n/a | n/a | Hand-reviewed entries (the page never repeats a reporter's wording) | "Community-reported (reviewed)" | Empty until an entry is added. |

## Removed

| Source | Why |
|---|---|
| RugCheck (`/v1/tokens/{mint}/report/summary`) | Removed 10 Dec 2026. RugCheck publishes no good / warning / danger bands, so a "RugCheck: good / warning / danger" chip was our invention; it labelled RAY, JitoSOL, WETH, JLP, TRUMP and BIRB "danger". Its terms page was also unreadable and its rate limits were documented inconsistently. No call is made. |

## Credit and licence notes for Jupiter

- "Powered by Jupiter" (linking to jup.ag) is shown wherever Jupiter data is shown (token chips, the Best pair routed-quote box, the footer), as the licence asks (clause 8.4).
- The keyless quote is named "Jupiter's Metis Swap API" on the page (the box is titled "Quote from Jupiter's Metis Swap API (Powered by Jupiter)"), as clause 2.3 asks. The footer says the project is not affiliated with or endorsed by Jupiter.
- Sultan should still read the licence once before go-live.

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

No, not yet. These are third-party opinions with unclear reuse terms and different error profiles; "unverified on Jupiter" describes most new honest tokens too. If Sultan wants one signal to count, the least risky is **Jupiter `audit.isSus = true`** as a "Other lists flag it" item of about -10 with an explanatory chip, because it needs a deliberate flag by the source and had no hits on SOL, USDC or USDT. It would change scores (so tests, the README block, the Worker twin and the video's numbers would all need to move together). Do not add it before submission without a re-run of the frozen numbers.
