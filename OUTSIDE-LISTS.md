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

## Pool fees for the Best pair tab: public on-chain data only (added 10 Dec 2026, moved on-chain the same day)

The Best pair loss estimate includes each pool's fee. CoinGecko's pool data has no fee field, so the fee is read from **public on-chain data only**: each Orca, Raydium and Meteora DLMM pool's own account on Solana, read with the JSON-RPC method `getMultipleAccounts` through the RPC the run already uses (`--rpc`: the optional `SOLANA_RPC_URL`, else the public mainnet RPC `api.mainnet-beta.solana.com`). **No DEX website or DEX API is called**: not Meteora's (`dlmm.datapi.meteora.ag` is no longer used), not Orca's, not Raydium's. Order: the pool's account on-chain, then a tier in the pool name, then an assumed 0.25%. About 3 RPC calls a run (100 accounts per call, plus one for the Raydium configs), capped at 8, 0.5 s apart, 15 s timeout; a fee read is kept in the pairs snapshot (`fee_at`) and reused for 7 days, a stale one up to 30 days when the RPC fails. These are Solana RPC calls, not CoinGecko calls. Account layouts, checks, SDK sources and the verification against the old API values are in METHODOLOGY.md, "Pool fees read on-chain".

**Why on-chain.** Meteora's [Terms of Service](https://docs.meteora.ag/resources/legal/terms-of-service) define the "Site" as meteora.ag "and each of their subdomains" and forbid using "any robot, spider, site search/retrieval application, or other device to retrieve or index any portion of the App" and accessing or using "the App by automated means". `dlmm.datapi.meteora.ag` is a subdomain, so a daily automated call to it was arguably covered; Sultan asked for a workaround on 10 Dec 2026, and the call was dropped. Orca and Raydium were moved too, so the whole tab rests on one public source:

| | DEX API (until 10 Dec 2026) | On-chain (now) |
|---|---|---|
| Terms | Meteora: arguably barred (above). Orca: [Terms of Use](https://www.orca.so/terms-of-use) could not be read as text (the page is script-rendered); not verified. Raydium: REST APIs run under "implicit terms of service … reasonable rate limits, no abuse", heavy commercial use to be coordinated ([licence page](https://docs.raydium.io/resources/license)); no explicit data licence from any of the three | Public blockchain state served by a Solana RPC; no DEX server is contacted and no DEX terms of site or API use apply to the call. Layouts are taken from Raydium's Apache-2.0 programs, Orca's Apache-2.0 program (commit of Aug 2024) and Meteora's public DLMM SDK and IDL |
| Calls per run | about 6 (Orca 30, Raydium 50, Meteora 20 pools per call), three hosts | about 3 to one host (100 accounts per call) |
| Reliability | three hosts, each with its own undocumented 429 limits | one RPC, already used by the trust checks; the public RPC is rate-limited and Solana says it is not for production use, so `SOLANA_RPC_URL` can point at a provider; a failure falls back to the stored fee, then the name, then the assumption |
| Accuracy | what each API reports | what the program charges, read from the account it uses; on 10 Dec all 133 distinct pools gave the same fee and flag as the APIs (Meteora DLMM 41 of 41, Orca 47 of 47, Raydium 44 of 44) |

**Remaining terms notes for Sultan.** (1) Meteora's Terms define the "App" as the Site **and the Smart Contracts**. Reading a pool's account from a Solana RPC sends nothing to Meteora's program or servers (no transaction, no Meteora host), so it is not "use" of the App in the ordinary sense, but the wording is broad and has not been tested; Sultan decided on 10 Dec 2026, 20:48 Dubai: "Well its for a submission not a business, should be fine.", so on-chain fees stay for all three DEXes, Meteora included; `--no-pairs-fees` still turns the fee reads off if needed (every fee is then the name fee or the assumed 0.25%). (2) The public Solana RPC is rate-limited and meant for development; the daily run already uses it for the trust checks. (3) Orca's code since 27 Feb 2025 is under the non-commercial "Orca License"; nothing of it is copied or run, and the layout is cited from the earlier Apache-2.0 commit. (4) Meteora's dlmm-sdk repository has no LICENSE file (its TypeScript package says ISC); only the layout and formula are used.

**Coverage (10 Dec 2026 snapshot, 20 tokens, 202 pool rows):** 150 rows (74%) have a fee read on-chain: Orca 55 of 55, Raydium 47 of 47 (CLMM, CPMM and AMM v4), Meteora 48 of 49 (the one left, USDC / USDT, is a Dynamic AMM pool, not DLMM, and is rejected by the owner check). The other 52 rows are on venues not read here (PumpSwap 17, ZeroFi 9, Byreal 9, pump.fun 4, HumidiFi 3, PancakeSwap v3 Solana 3, Jupiter Lend 2, Meteora DLMM Pro 2, Hadron 1, Manifest 1, one non-DLMM Meteora pool 1) and show "(incl. an assumed 0.25% fee)". 78 rows carry "base fee, can be higher".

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
