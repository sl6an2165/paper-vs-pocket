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
- The keyless quote is named "Jupiter's Metis Swap API" on the page (the box is titled "Jupiter check · Metis Swap API (Powered by Jupiter)"), as clause 2.3 asks. The footer says the project is not affiliated with or endorsed by Jupiter.
- Sultan should still read the licence once before go-live.

## Pool-fee APIs for the Best pair tab (added 10 Dec 2026)

The Best pair loss estimate includes each pool's fee. CoinGecko's pool data has no fee field, so the fee is read from the pool's own DEX, keyless, read-only (`poolfees.py`). Order: the DEX's API, then a tier in the pool name, then an assumed 0.25%. Each call is capped (12 per run), spaced 0.5 s, times out at 15 s and falls back cleanly; a fee read is kept in the pairs snapshot (`fee_at`) and reused for 7 days, a stale one up to 30 days when the API fails.

| API | Endpoint (batched) | Field used | Limits and terms I could find (read 10 Dec 2026) |
|---|---|---|---|
| Orca | `api.orca.so/v2/solana/pools?addresses=a,b,...` (30 per call) | `feeRate` (hundredths of a basis point); `adaptiveFeeEnabled` marks adaptive pools | Docs call it public with no auth and say an excess gets HTTP 429; no number published. Terms of Use (orca.so/terms-of-use): no clause about API use, automation or data reuse. The OpenAPI file's licence name is empty. No attribution asked. |
| Raydium v3 | `api-v3.raydium.io/pools/info/ids?ids=a,b,...` (50 per call) | `feeRate` (a fraction; for CPMM pools it already includes the creator fee); `hasDynamicFee` marks dynamic pools | Anonymous; Cloudflare applies progressive per-IP limits (HTTP 429 with Retry-After), no number published; bulk `ids` calls are what the docs recommend. The licence page says the REST APIs run under implicit terms: reasonable use, no abuse, no warranty, a public good, and heavy commercial use should be coordinated with the team. The docs text is CC-BY-4.0 and the SDK GPL-3.0 (neither is used or copied). |
| Meteora DLMM | `dlmm.datapi.meteora.ag/pools?filter_by=pool_address=a || pool_address=b` (20 per call) | `pool_config.base_fee_pct`; `dynamic_fee_pct` is the volatility part, so **every** DLMM fee is shown as a base fee | The docs state 30 requests per second for the DLMM data API. The Terms of Service (docs.meteora.ag/resources/legal/terms-of-service) forbid automated access to "the App" and say nothing specific about the published Data API; no data licence or attribution clause found. Meteora pools that are not DLMM (Dynamic AMM, DAMM v2) are not served by this API and fall back. |

About 6 requests a day in total, one run, no key. None of the three asks for attribution; the page names each source on the pool line ("from Orca's public API"). Sultan should still read the Meteora and Raydium terms once before go-live, since neither grants an explicit data licence.

**Coverage (10 Dec live run, 20 tokens, 202 pool rows):** 150 rows (74%) have a fee read from a DEX: Orca 55 of 55, Raydium 47 of 47 (CLMM and standard), Meteora 48 of 49 (the one left, USDC / USDT, is not a DLMM pool: the API answers "Pool not found"). The other 52 rows are on venues with no public fee API used here (PumpSwap 17, ZeroFi 9, Byreal 9, pump.fun 4, HumidiFi 3, PancakeSwap v3 Solana 3, Jupiter Lend 2, Meteora DLMM Pro 2, Hadron 1, Manifest 1, one non-DLMM Meteora pool 1) and show "(incl. an assumed 0.25% fee)". 78 rows carry "base fee, can be higher".

## Market-maker venues (soft wording instead of the wash warning)

A small pool turned over hundreds of times a day is how a proprietary AMM works, so these venues get the soft flag "HIGH TURNOVER, typical of market-maker venues" in place of the wash-trading warning. The list (matched on the dex id) is in METHODOLOGY.md under "High turnover on a market-maker venue", with its sources (DefiLlama's Prop AMM category, Helius and DL News). It changes no eligibility and no choice of pool.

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
