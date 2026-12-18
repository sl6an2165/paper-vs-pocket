# Methodology (same text as the "Methodology" box in the report)
**Purpose:** compare the headline valuation of a Solana token with the money actually in DEX pools, and estimate what a USD 1,000 or USD 10,000 sale would lose. Educational only; not investment advice; not a recommendation to buy, sell or hold anything.

**Inputs (CoinGecko API, Demo plan, GeckoTerminal onchain data)**
- Valuation = `fdv_usd` (Solana-mint fully diluted valuation) when present, otherwise `market_cap_usd`. CoinGecko market cap can include other networks, so it is shown separately and never preferred (rows are flagged MC EXCEEDS FDV when it is 1.5× FDV or more).
- Token-side liquidity (all pools) = `total_reserve_in_usd` (token side only, across all its pools).
- Main pool = by default CoinGecko's top pool for the token (`include=top_pools`, ranked by reported TVL), with its token-side and quote-side dollar values (`include_composition=true`). If those two values are missing, the pool is assumed balanced (half the TVL on each side). When that pool looks fake, the main pool is chosen by real liquidity instead (next section).

**How the main pool is chosen.** Anyone can seed a pool with a worthless token and a made-up price, and CoinGecko ranks `top_pools` by reported TVL, so a fake pool can sit on top (SOL's top pool was MONERO/SOL: $1.89B TVL, $179k of SOL). The check runs **only** when the existing SUSPECT TOP POOL test fires (the token's own side is under 1% of the pool's TVL). Then:
1. For the token we ask CoinGecko for its pools twice (sorted by 24h volume, and unsorted) and for the composition of up to 30 of them (`/onchain/networks/solana/tokens/{mint}/pools` and `/pools/multi/{addresses}?include_composition=true`): 3 calls.
2. A pool's **real liquidity** is the USD on the sides whose price a pool cannot set for itself: the other side if it is wrapped SOL, USDC or USDT, plus the token's own side if the token is one of those three. A pool's own price for its own token is never trusted.
3. The pool with the most real liquidity replaces CoinGecko's pool only if it holds **at least $10,000** of it, **at least 2×** what CoinGecko's pool holds, and is not itself a suspect pool.
4. For any token other than SOL, USDC and USDT, if the winner holds **less than 25%** of all the real liquidity found, the liquidity is fragmented, there is no clear main pool, and CoinGecko's pool is kept (`main_pool_source` = `fragmented_kept`).
5. If a lookup fails for any reason (rate limit, timeout, no data, call budget), CoinGecko's pool is kept and the row says `lookup_failed`; a failed lookup never stops a run or changes a token to "Not scored".
At most 3 tokens are re-checked per run (wrapped SOL, USDC and USDT first, because a valuation can be faked, then the rest by valuation; tokens with lookalike lettering are skipped), so this adds at most 9 calls to a run, and a lookup is skipped unless 20 calls are still left for everything that runs after it (lookalike search, trust signals, wallets) and none when no top pool is suspect. Every row records `main_pool_source`: `coingecko_top` (kept, nothing suspect), `real_liquidity` (replaced), `lookup_failed` or `fragmented_kept`. The $10,000, 2× and 25% limits are **arbitrary** starting points, not industry standards. The replacement changes only which pool's size, age, DEX and other side are used; the gap, the all-pool liquidity and the exit estimates are unchanged. For the reference assets (wrapped SOL, USDC, USDT) the gap is not meaningful: their valuation is a supply figure (wrapped supply on Solana for wrapped SOL, issued supply for USDC and USDT), not a claim about pool liquidity. The token drawer says so in one line.

**Formulas**
- Gap = valuation / token-side liquidity (all pools). Valuation prefers Solana-mint FDV; CoinGecko market cap can include other chains.
- Constant-product estimate at a consistent mid price: selling T dollars of the token into a pool whose token side is worth R pays T x R / (R + T). Loss % = T / (R + T). Worked example: R = 50,000: T = 1,000 -> 1.96%; T = 10,000 -> 16.67% (unit-tested). The other side's USD value from the API is not used, because live composition figures can disagree with the pool price and produced negative "losses".
- "Best case (split)": same formula with R = max(`total_reserve_in_usd`, main pool token side).
- Reserves under $1 are unusable. If total reserve is dust but the main pool has real depth, the main-pool token side is used. Discovery skips pools with TVL under $1,000 (wash-traded empty books).
- Liquidity change = percent change of usable token-side reserve against the most recent earlier daily snapshot (needs daily runs).

**Assumptions and limits (be upfront about them)**
1. Pool fees, network fees, MEV, slippage settings and later price moves are ignored. Real losses are usually higher.
2. Orca, Raydium CLMM and Meteora DLMM pools use concentrated liquidity, so TVL is not the depth near the current price. They are flagged CONCENTRATED using a keyword guess on the DEX id (`clmm`, `dlmm`, `orca`, `whirlpool`, `concentrated`); the guess is unverified and may miss pools.
3. Non-graduated bonding-curve tokens are flagged and not scored.
4. The "best case" assumes the other pools are balanced; only the token side of the total reserve is known.
5. Token list = tokens appearing in the top pools by 24h volume (and trending/new pools if requested). It is a snapshot, not all of Solana.
6. Valuations rely on CoinGecko/GeckoTerminal supply data, which can be wrong or manipulated.
7. Flag thresholds are the author's arbitrary starting points: gap above 100x, 10k loss above 10%, main-pool TVL under USD 50,000, liquidity down more than 20% vs last snapshot. They are constants at the top of `pvp.py`.

Data provided by CoinGecko: https://www.coingecko.com/en/api

## Wallet check (added 5 Dec 2026)

- Balances: Solana RPC `getBalance` plus `getTokenAccountsByOwner` for the Token and Token-2022 programs, in base64 (the public endpoint refuses `jsonParsed` for this call). Bytes 0–32 are the mint and bytes 64–72 the amount (u64, little-endian). Empty accounts are counted but not scored. Native SOL is added to wrapped SOL.
- Paper value = amount × CoinGecko `price_usd` (amount uses CoinGecko's `decimals`).
- Pocket value = R × P / (R + P), where P is the paper value and R is the token-side liquidity across all pools (the same R as the screener). This is the constant-product proceeds of selling the whole position at once into a consistently priced pool. It can never exceed R. Selling slowly or across venues could do better, and fees, MEV and concentrated liquidity could do worse.
- Cap: pocket value can never exceed the cash on the other side of the pools, estimated as the main pool's other side × (R ÷ main-pool token side). Without this, a pool that is "deep" only in the token itself (for example SPDR: $87.7k of SPDR in pools, but $13.8k of cash on the other side of its main pool) would look sellable. The cap is skipped when the main pool has no composition data.
- Tokens CoinGecko does not index, or that have no price, count as $0 and are listed as such. Ungraduated bonding-curve tokens also count as $0 because pool maths does not apply.
- Each holding is priced on its own. Selling several holdings into shared pools at once would pay a little less than the sum.

## Lookalike alert (added 5 Dec 2026)

- Skeleton = NFKC normalisation, zero-width characters removed, Cyrillic, Greek, Armenian and Cherokee lookalikes folded to Latin (a hand-checked map in `lookalike.py`), then upper-case letters and digits only.
- Protected symbols map to CoinGecko coin ids (USDT→tether, USDC→usd-coin, SOL→wrapped-solana, JUP, BONK, WIF, JTO, PYTH, RAY, PYUSD, TRUMP, PUMP). The canonical mint is that coin's `platforms.solana` in `/coins/list?include_platform=true`.
- Levels: 3 = lookalike letters and not the canonical mint; 2 = same plain ticker, not canonical, not in CoinGecko's coin list; 1 = same ticker, but a different coin that CoinGecko lists (for example a bridged version). This is information, not an accusation.
- **Scope of "none".** The scan looks at the run's top tokens by 24h volume (60) plus a pool search for the protected tickers. When it finds nothing the page says "No lookalikes this run: none among today's top 60 by volume", with no empty table headers. It does not mean no lookalike exists anywhere on Solana.
- **Watchlist (added 11 Dec 2026).** A lookalike drops off the table on the first day it is not among the day's top tokens. `lookalike_watchlist.json` keeps a case file for every mint that the lookalike detection itself caught on an earlier published page, so the page still shows them under "Watchlist: detected as lookalikes on earlier runs". It is generated by `python3 watchlist.py --build` from every published page (docs/index.html on the first-parent history of origin/main), so it is not edited by hand; `tests/test_watchlist.py` checks that the committed file is exactly what the generator builds. A published run is counted once per snapshot time: 18 commits changed the page, but there are 10 published runs (5 Dec 11:57 UTC; 7 Dec 06:08, 11:33, 13:31, 14:41; 8 Dec 06:10, 12:44; 9 Dec 06:09, 17:23; 10 Dec 11:42). The history files (`history/*.csv`) record only the general UNUSUAL SYMBOL flag, which is also set on tokens that do not read as a protected asset, and `snapshots/*.json` hold only reserve and valuation; neither says what the lookalike detection caught, so only the published pages decide.
  The generator finds three mints: the two "ՍЅᎠТ" mints that read as USDT, `8dusxw…3DzFv` and `6FUsoD…AuJjD` (in the top 60 by 24h volume on 9 of 10 published runs, detected as a lookalike each time; first seen 5 Dec 2026, 15:57 Dubai time, last seen 9 Dec 2026, 21:23 Dubai time; not in the top 60 on the 10 Dec run), and `8ru8En…Cvxz`, a plain "USDC" ticker that is not the canonical USDC mint (detected as a lookalike on 1 published run, 5 Dec 2026, 15:57 Dubai time, through the extra USDT/USDC pool search, outside that run's top 60 by 24h volume; not in the top 60 and not in the lookalike list on any later published run, starting with 7 Dec 06:08 UTC). Each entry records the first and last time it was detected (the JSON keys `first_flagged_utc` and `last_flagged_utc`, kept as they are), on how many published runs it was in the top 60 (`in_top_runs`), the published commits, the reason (ticker, letters, the canonical mint it is not) and its figures frozen from the last page that detected it, dated. The watchlist is display only: it is not refreshed, it never joins the day's lookalike list, and it never feeds a score or a flag. On-chain checks did not exist on 5 Dec, so the 8ru8En entry has no red-flag line; its liquidity trust score (10/100) is computed by today's scoring code from that page's data.

## Case file (added 5 Dec 2026)

Tokens with a valuation of at least $1M and a gap above 1,000×, most extreme first, at most three, with one card per main pool (two lookalikes paired in one pool are shown once).

## Unstable numbers (added 7 Dec 2026)

- **UNSTABLE**: the largest daily reading of a token's token-side liquidity (R) is 50× or more the smallest (zero readings ignored) across the daily runs in `history/`. Changed from 100× on 8 Dec 2026: the USDT lookalike `6FUsoD…` swung 99.6× between daily runs and was not labelled, although its latest reading was far above what GeckoTerminal showed in its pools.
- **CIRCULAR TVL**: the main pool's TVL is at least $100k, but its other (quote) side is under 0.1% of it. That TVL is mostly the token itself, priced by the token's own price. It is a separate label and does not by itself make a token UNSTABLE.
- The case file now ranks by persistence: tokens whose gap stayed at or above 1,000× on two or more days come first, then the smallest gap seen, then today's gap. Each card shows the range (min to max) of R and the gap across days.
- Example: the USDT lookalike `8dusx…` showed $769M of R on 6 Dec and about $6.6k on 5 and 7 Dec.

## On-chain red flags (added 7 Dec 2026)

Checked for flagged, lookalike and case-file tokens (up to 15 per run, cached 12 h):
- **Mint authority still set**: more of the token can be created at any time.
- **Freeze authority still set**: the issuer can freeze holders' balances. Established issuers (for example Circle's USDC) also keep these authorities, so this is context, not a verdict.
- **Top-1 holder ≥ 20% or top-10 ≥ 80% of supply.** One of these accounts may be a liquidity pool.
- **Pyth**: Pyth price-feed metadata has no mint address, so feeds are matched by symbol. For a lookalike or non-canonical mint the page says the real asset has a Pyth feed and that the feed does not describe this mint.

## Liquidity trust meter

A rule-based 0–100 data-quality score, built only from checks the tool already makes. It is not a verdict, a prediction or a
recommendation, and a high score is not a reason to rely on any token. **Educational, not investment advice.** The page, the README findings block, the Blink
(Python server and Cloudflare Worker) and the wallet check all show the same score, from one rule table (`trustmeter.py`; a JavaScript twin in
`worker/src/trustmeter.js` is pinned to it by `tests/trust_meter_cases.json`).

**How it is calculated.** Start at 100. Subtract the points below for each flag that applies. Clamp to 0–100. Every card lists the flags that moved the score and by how
many points, with a plain-English chip coloured red, amber, green or grey (each chip also carries a symbol and the number, so colour is never the only signal).

| Rule | Points |
|---|---|
| Lookalike of a major token | −35 |
| Pool liquidity not counted | −50 |
| Liquidity swings wildly | −25 |
| Pool value is circular | −20 |
| Top 10 holders own 90%+ | −10 |
| Paired with another lookalike | −10 |
| Top pool is mostly the other token | −10 |
| Thin main pool | −10 |
| Main pool under 7 days old (liquidity untested) | −10 |
| Ticker uses unusual letters | −10 |
| Mint authority still set | −10 |
| Freeze authority still set | −10 |
| Concentrated-liquidity pool | −5 |
| Valuation 100,000×+ the money in pools | −25 |
| Valuation 1,000×+ the money in pools | −20 |
| Valuation 100×+ the money in pools | −10 |
| Selling $10k loses 50%+ | −25 |
| Selling $10k loses 10%+ | −10 |
| Mint authority revoked | 0 (shown as a green check) |
| No freeze authority | 0 (shown as a green check) |
| Valuation under 100× the pools | 0 (shown as a green check) |
| Selling $10k loses under 10% | 0 (shown as a green check) |
| Stablecoin issuer keeps authority by design | 0 (grey note) |
| Native asset, no mint or freeze authority | 0 (grey note) |

Bands: 80–100 Lower concern; 50–79 Mixed; 25–49 High concern; 0–24 Very high concern.

Only the largest valuation-gap tier and the largest exit-cost tier apply, and only when pool liquidity is credited (see below). Bands are neutral descriptions of how many data-quality flags a token has, not instructions.

**Hard cap.** A lookalike or impostor mint (ticker reads as a major asset, mint is not the one CoinGecko lists) can never score above 24, which is inside the red band, however much liquidity it shows.
Only **12 canonical tickers are checked for lookalikes**: USDT, USDC, SOL, JUP, BONK, WIF, JTO, PYTH, RAY, PYUSD, TRUMP and PUMP. A token that imitates any other ticker is not detected as a lookalike here; the other rules still apply to it.

**Unchecked tokens are capped at 79 (Mixed).** Mint authority, freeze authority and top-holder concentration are read on-chain only for every lookalike and the biggest flagged gaps (up to 15 per run), not for all tokens.
A token without those reads is marked **unchecked** (a visible chip next to the score) and can never score above 79, so pool numbers alone cannot put it in the top band. Each run states how many tokens were checked (for example "15 of 60").
Wrapped SOL, USDC and USDT are exempt from the cap and from the mint/freeze deductions: their authorities are known and by design (the issuer keeps authority; wrapped SOL has none), shown as a grey note worth 0 points
("issuer keeps authority by design"). Because they are exempt, they are scored from pool data alone. The cap is a known limit: an old, large token with no flag and no on-chain read scores 79 whether it is genuine or not.

**Liquidity only earns credit when it can be trusted.** The valuation-gap and exit-cost rows are only used when pool liquidity is credited. It is *not* credited, and one flat
"Pool liquidity not counted" deduction replaces those rows (that deduction is never smaller than the most the gap and exit rows can cost together, so losing the credit can never raise a score), when any of these is true:

1. the mint is a lookalike;
2. the other side of its main pool is another lookalike (that side is not money a seller could receive);
3. the main pool's TVL is circular (CIRCULAR TVL);
4. the main pool is under 7 days old (a −10 "Main pool under 7 days old" row is added when this is the reason, so it is not stacked on reasons 1 to 3);
5. the main pool is thin (the THIN POOL flag, TVL under $50,000; it also has its own −10 row);
6. the other side of its main pool is not a real asset *and* that pool holds at least half of the token's token-side liquidity across all pools (if that share is unknown, it is treated as holding most of it).

Rows 4 to 6 only apply when the pool carries at least half of the token's liquidity (or the share is unknown): a token whose main pool is a young side-pool that holds a sliver of its liquidity (SOL, for example) is not penalised for it.

**What counts as a "real" other side.** Wrapped SOL, USDC or USDT, or a Solana token CoinGecko lists (`/coins/list?include_platform=true`) with a market value of at least **$10,000,000**. For a partner token we already analyse, that is the snapshot valuation (the Solana-mint FDV when available, otherwise market cap, the same rule as the main table); for any other partner it is CoinGecko's market cap from one extra `/coins/markets` call per run.
A listed token with no known value does not count, and without a CoinGecko list nothing outside SOL, USDC and USDT is guessed. The $10M threshold is **arbitrary**, like the other thresholds here: it was chosen so major listed tokens pass while a
token a few hundred thousand dollars can move does not. It is not an industry standard; change `OTHER_SIDE_MIN_MCAP_USD` in `trustmeter.py` (and the JS twin) to test another value.

**Why USDC can score below USDT.** Established assets are scored on their main pool's data. USDC's and SOL's main pool is now the pool holding the most real liquidity (see above); in the 9 Dec data that is a concentrated-liquidity Orca pool, which costs 5 points ("Concentrated-liquidity pool"): 95. On that day USDT's main pool had no such flag, so it scored 100; USDT is scored the same way, so it shows 95 on a day when its own main pool is a concentrated-liquidity pool (18 Dec 2026). That describes the pool's data in one snapshot, not the asset; the grey issuer note is worth 0 points. If the main-pool lookup fails in a run, CoinGecko's top pool is kept and a fake top pool can add "Top pool is mostly the other token" (−10), which is how USDC and SOL showed 85 before this check existed.

**Not scored vs unchecked.** "Not scored" means the token is not in the daily snapshot (or has too little data), so no score exists. "Unchecked" means a score exists but the on-chain checks were not run, so it is capped at 79. The two are shown differently on the page and explained in a legend under each table.

Other rules added by the audit: a token whose top 10 holders own 90% or more of supply loses 10 points (read on-chain, so unchecked tokens never trigger it); the ticker flag UNUSUAL SYMBOL (letters from several scripts) loses 10.

Because of all this, a fake token with $500M of apparent liquidity scores below a genuine token with little (`tests/test_trustmeter.py` pins this and the audit's fuzz cases).

**Not scored.** A token whose pool partner is unknown (and that has no lookalike or circular flag and is not SOL, USDC or USDT), or for which nothing could be measured, shows a grey "Not scored" chip. A missing score is never shown as 100.
The Blink only scores tokens that are in the latest published snapshot; its live fallback for other mints does not show a score.

**What it is not.** It does not look at team, audits, social signals or price direction, and the thresholds are the author's arbitrary starting points, not industry standards.
A lower score means "check the mint and the pools before relying on any number here", not "this is a scam".


## Outside lists (added 9 Dec 2026)

Chips from other public lists, next to a token. Each card shows one summary line ("Outside lists: 1 flag · 2 not on a list"); tap it to see the chips. **Information only: they never change a score** (the trust meter and every number on the page are identical with or without them; `tests/test_outside.py` checks that).

| Source | What the chip says | How it is read |
|---|---|---|
| CoinGecko coin list | "CoinGecko: on the coin list" / "Not on CoinGecko's coin list" | The Solana mints in the list the lookalike scan already downloads (0 extra calls). |
| Jupiter Token API v2 | "Jupiter: verified" / "Not on Jupiter verified list" / "Jupiter: audit flags it suspicious" | `GET https://api.jup.ag/tokens/v2/search?query=<mints>`, up to 100 mints per request, at most 2 requests per run, keyless (0.5 requests/s). Fields `isVerified` and `audit.isSus`. `isSus` counts only when the field is present and a boolean: a token with no audit data gets no suspicious chip (missing is not the same as false). Shown with "Powered by Jupiter". |
| `community_reports.json` | "Community-reported (reviewed)" | Only entries added by hand after review. The page shows that a report was reviewed and links the public issue; it never repeats the reporter's wording. |

**RugCheck was removed (10 Dec 2026).** RugCheck publishes no good / warning / danger bands, so the "RugCheck: good / warning / danger" chip was our own invention, and it marked well-known tokens (RAY, JitoSOL, WETH, JLP, TRUMP, BIRB) as "danger". No RugCheck call is made any more.

Every call is capped, spaced and cached for 6 hours; if a call fails a cached answer up to 7 days old is used, and if there is none that source's chips are missing for the run (the run never stops). Being on or off a list says little by itself: new real tokens are often unlisted, and a token flagged by one list can be fine.

## Community reports (added 9 Dec 2026)

The "Report a fake" link opens a GitHub issue form (mint address, the token it imitates, what you saw, links). **Report tokens, not people**: reports that name or accuse a person are closed and edited. Blank issues are turned off, so every report goes through the form. **Nothing submitted appears on the page.** Each report is reviewed by hand and approved by adding an entry to `community_reports.json` (mint, who reviewed, review date, link to the public issue). Only those entries produce the "Community-reported (reviewed)" chip. The label means **reported and reviewed**, not "proven scam": a report can be wrong, a reviewer can be wrong, and an entry can be removed. An entry without a reviewer and a review date is ignored. The page never shows a reporter's reason text as a claim; it links the public issue instead.

**Dispute or removal.** The footer has a "Dispute or remove a label" link (a second issue form: which label, why it is wrong, whether to correct it, remove it, or remove the token from the page). A label that cannot be backed up is removed. A later version could open submissions and verification to more people; that is not built.

## Best pair and the slippage meter (added 9 Dec 2026, revised 10 Dec 2026; real pool fees, Jupiter comparison, backfill and market-maker wording added 10 Dec 2026)

A separate tab. It does not change any score. Every figure is the **estimated loss if the size were sold into that one pool**; a real trade may be split across pools by a router.

- **Tokens.** The 20 largest by 24h volume in the day's snapshot (not lookalikes, not rows with no usable liquidity, same-asset pools or a bonding curve), plus wrapped SOL, **that have at least one eligible pool** (see "Best pool at a size"). A token whose pools are all flagged or empty is left out and the next token by volume takes its place (up to 12 more are looked at), as far as the call cap allows; the tab names the tokens it skipped. If the cap runs out first the tab lists fewer than 20 rather than padding with tokens that have no pool to compare. A token can still show "No pool qualifies at this size" in older snapshots. **One entry per ticker:** when several mints share a ticker (for example STRN or ACR) only one is kept: the real SOL / USDC / USDT mint if it is one of them, otherwise the one with the most money in its main pool, then the most volume. The kept token says "other tokens also use this ticker" and lists the hidden mints; the card always shows the mint.
- **Pools.** CoinGecko's pools for each token by 24h volume (up to 20, the 12 largest shown), grouped by what the token is paired with: USDC, USDT, SOL, other.
- **Estimated loss (fee included).** The pool takes its fee first: `t = trade x (1 - fee)`, it pays `t x R / (R + t)`, and the loss is `1 - payout / trade`. With a zero fee this is `trade / (R + trade)`, the estimate used everywhere else on the page. R is how much of this token the pool holds: half the pool's value, or the amount reported when the pool's split was fetched, whichever is smaller (a lopsided pool is never favoured). **Fee, in this order:** (1) **the pool's own account on Solana** (public on-chain data, read through Solana RPC; see "Pool fees read on-chain" below): Orca Whirlpool `fee_rate`, Raydium CLMM / CPMM `AmmConfig.trade_fee_rate` (plus the CPMM creator fee when the pool has it on) and AMM v4 `swap_fee_numerator / swap_fee_denominator`, and Meteora DLMM `base_factor x bin_step x 10 x 10^base_fee_power_factor`; (2) a fee tier at the end of the pool name (for example "USDC / USDT 0.01%"); (3) **0.25% assumed**. CoinGecko's pool data has no fee field. On the page the words after the loss say "(fee included)" when the fee was read, "(fee included: base fee, can be higher)" when it was read but the pool's fee moves with the market, and "(incl. an assumed 0.25% fee)" when it was assumed (`pairs.fee_note`, JS twin `pmFeeNote`); each pool line says where the fee came from. The assumption is a default, not a measurement. Network fees and MEV are ignored, and concentrated-liquidity pools (Orca Whirlpool, Raydium CLMM, Meteora DLMM) can differ.
- **Which fees are "base fee, can be higher".** Orca adaptive-fee pools (the trade pays the base `fee_rate` plus a volatility part), Raydium CLMM pools with a dynamic fee (`dynamic_fee_info` set), and **every** Meteora DLMM pool: DLMM adds a variable fee on top of the base fee when the market is volatile (`get_total_fee` = base + variable, capped at 10%), so its fee is always shown as a base fee. The loss uses the base fee. Fees read on-chain are kept on each pool in the pairs snapshot and reused for 7 days (so a repeat run asks for nothing it already knows; fees read from a DEX API before 10 Dec 2026 are not reused but read again on-chain); a failed call falls back to a fee read on-chain up to 30 days ago, then to the name, then to the assumption. Calls are batched (100 accounts per `getMultipleAccounts`), capped at 8 per run (about 3 are needed), 0.5 s apart and time out after 15 s; one failure ends the fee reads for the run. A figure of 10% or more is ignored. Pools on other venues (PumpSwap, Byreal, PancakeSwap, HumidiFi, Meteora DLMM Pro, DAMM and so on) are not read and keep the name fee or the assumption. Coverage and terms are in [OUTSIDE-LISTS.md](OUTSIDE-LISTS.md).
- **Bands.** Under 1% Low, 1% to under 3% Moderate, 3% to under 10% High, 10% or more Very high. These are labels for a number, not advice.
- **Share of volume.** The trade size as a percent of the pool's 24h volume.
- **Volume far above the pool.** When a pool's 24h volume is more than **100 times** its total value, the pool is flagged "VOLUME FAR ABOVE POOL" and the token card shows a warning: that pattern can come from wash trading or very fast turnover, so the volume figure is unreliable. 100x is an arbitrary starting point (a normal busy pool turns over a few times a day; one example, a pool worth $171k with $28M of volume, was 163x). It is a reason to look closer, not proof of anything.
- **High turnover on a market-maker venue.** On venues where one market maker quotes its own inventory (Solana's "proprietary AMMs"), a small pool turned over hundreds of times a day is how the venue works, so the same 100x test gives the soft flag "HIGH TURNOVER" and the wording "High turnover, typical of market-maker venues" instead of the wash-trading warning. The flag does not change which pool is eligible or cheapest, and the volume figure is still not a measure of depth. Venues treated this way (matched on the dex id, case and punctuation ignored): **HumidiFi, SolFi (and SolFi V2), ZeroFi, Tessera V, GoonFi, BisonFi, Scorch, WhaleStreet, Hadron, Quantum, Quay, AlphaQ, Aquifer and Obric**. Sources: DefiLlama's "Prop AMM" category for Solana (13 protocols on 10 Dec 2026: BisonFi, Scorch, SolFi, ZeroFi, GoonFi, HumidiFi, WhaleStreet, HadronFi, QuantumAMM, Quay, Tessera V, AlphaQ, Aquifer), Helius's "Solana's Proprietary AMM Revolution" (25 Aug 2025: SolFi, Obric, Tessera V, HumidiFi, GoonFi, ZeroFi) and DL News (7 Aug 2025: Wintermute confirms it runs Tessera V). Only HumidiFi, ZeroFi and Hadron appear among GeckoTerminal's Solana dex ids today; the rest are matched in case they are added. It is a judgement about a venue, not a verdict on any pool: the list is in `pairs.PROP_AMM_KEYS` and a venue can be added by editing it.
- **Best pool at a size** = the pool with the lowest estimated loss at that size, among pools paired with USDC, USDT or SOL (a sale into any other token returns that token and needs a second swap) that carry none of: SUSPECT POOL (very little of this token in the pool), LOOKALIKE PARTNER, UNKNOWN PARTNER (not SOL/USDC/USDT and not on CoinGecko's list), NO TRADING, and that are not priced more than 10% from the median.
- **Price out of line** = a pool of at least $10,000 whose price differs by more than 2% from the liquidity-weighted median price of the token's pools (pools of at least $10,000 with no blocking flag; at least two needed). 2% is an arbitrary starting point, like the other thresholds; a pool out of line can be thin, stale or fake, and it is a reason to look closer, not proof.
- **Weak pairing flags** reuse the page's rules: THIN POOL (under $50,000), NEW POOL (under 7 days), SUSPECT POOL, LOOKALIKE PARTNER, UNKNOWN PARTNER, plus NO TRADING, OTHER QUOTE, VOLUME FAR ABOVE POOL and (market-maker venues only) HIGH TURNOVER.
- **Quote from Jupiter's Metis Swap API (optional, shown in its own box titled "Jupiter check · Metis Swap API (Powered by Jupiter)").** `GET https://api.jup.ag/swap/v1/quote` (keyless): a $100 reference quote and then $1k and $10k, selling the token into USDC (USDT for USDC itself). The box compares each size with **the $100 quote from Jupiter's Metis Swap API** (how much less per dollar the larger route returns), not with CoinGecko's price. Fees are inside both quotes. It is a quote from Jupiter's Metis Swap API at the time shown, nothing is swapped.
- **Best single pool next to the Jupiter route (like for like).** Under each token's headline the page shows: "Price impact vs a $100 sale, fees left out: best single pool 1.75% · Jupiter route 0.01% (sold through 2 pools)". Both numbers use the same yardstick:
  - *Best single pool* is the price impact of selling the chosen size into the cheapest eligible pool, measured against a $100 sale into the same pool, fee left out: `(size − 100) / (side + size)` (`impact_vs_ref` in `pairs.py`, twin `pmImpact` in `pairmath.js`). The headline "About X lost" above it is unchanged and still includes the pool fee.
  - *Jupiter route* is `vs_small_pct`: the quote from Jupiter's Metis Swap API for the size, against the $100 quote from the same API, `1 − (out(size)/size) / (out($100)/100)`. A fee proportional to size cancels out of this ratio, which is why the single-pool figure leaves the fee out too. CoinGecko's price is not used, so a wrong CoinGecko price can no longer push the figure negative (the old basis gave USDC −0.34% at $10k; it is 0.00% now).
  - Values are shown as they are, signed, to two decimals (one above 10%). Nothing is clamped to "<0.01%": SOL at $10k shows 0.02%. A small negative value (a big quote that pays slightly better per dollar than the $100 quote, e.g. SPCX −0.03% on 10 Dec) is shown with its minus sign.
  - The page says how many pools the route sells the token into: the distinct pools (`ammKey`) of the route legs whose input is the token itself (`split_pools`). Legs that come after, such as SOL → USDC, are a second hop, not a split. "Jupiter splits the sale across pools, so the single-pool figure overstates what a trade through it pays" appears only when `split_pools` is 2 or more **and** the single pool is at least 1 point and at least 2x above the route. This is stricter than counting every distinct pool in `routePlan`: GTA 7 VII's route has 2 distinct pools, but in a row (Pump.fun AMM for the token → SOL, then BisonFi for SOL → USDC), so the sale is not split; there the page shows 13.3% vs 14.0% "(one pool, then a second hop)" and no sentence. On the 10 Dec data at $10k the sentence shows for CASH (5.62% vs 0.00%, 2 pools), WBTC (1.75% vs 0.01%, 2 pools) and WETH (1.22% vs 0.01%, 2 pools).
  - Limits: the route figure is only recorded at $1k and $10k. It is one quote at one moment; it includes whatever Jupiter's route does beyond a simple proportional fee (for example tick-by-tick concentrated-liquidity pricing), while the single-pool figure is the page's constant-product estimate from the pool's reserves. Below $100 there is no figure. The $100 quote itself has a little price impact, so both figures are slightly below the impact against a zero-size trade. A route quote that returns under half the value is not shown. The single-pool method is not hidden or replaced.
- **Cost.** Built by the daily run (`make live`), because the Best pair tab is **on by default** (`--no-pairs` leaves it out), with its own cap of 25 CoinGecko calls: at most 23 pool lists (20 tokens plus the backfill; a list already fetched for the main-pool check is reused from the cache) while 2 calls are kept back, then up to 4 composition checks = 25 at most. Pool fees: about 3 Solana RPC calls (`getMultipleAccounts`; not CoinGecko calls, counted on their own and not against `DAILY_COINGECKO_BUDGET`). Jupiter: at most 64 quotes per run, 2.1 s apart. Total CoinGecko calls per day: the daily run alone about 23 to 32 (23 on 9 Dec, 32 on 10 Dec); with `--pairs` that plus at most 25 = at most about 57, still far inside the Demo plan's 10,000 a month (and the page's own 3,000 cap). **Combined daily budget: 57 calls, a hard limit** (`DAILY_COINGECKO_BUDGET` in `pvp.py`, the only place the number is written). The main run keeps its own limit of 40. A larger `--max-calls` is held to 57 for the main run (`main_call_limit`), so `--max-calls 80` cannot go over. The Best pair run gets min(25, 57 − calls the main run already made): 25 on a normal day (the main run used 32 on 10 Dec), 17 when the main run uses all 40. If nothing is left (0 or less) the Best pair run is skipped and the last pairs snapshot is carried forward, with its own timestamp; the page still marks it old after 48 hours and hides it after 7 days. Retries after an error are requests too, so they respect the same limits. Cache hits cost nothing.
- **How fresh is it?** The tab is refreshed daily when the budget allows (it is rebuilt by the daily run when the combined CoinGecko budget leaves room for it). If a pairs run fails or is switched off (`--no-pairs`), the last pairs snapshot is carried forward unchanged, with its own timestamp. A partial run does not overwrite a full one: the pool lists stop after 3 failures in a row (`POOL_LIST_BREAKER`, so a CoinGecko outage does not burn the budget), and a run with fewer than 20 tokens keeps the last full snapshot instead while that is under 7 days old (`choose_pairs_snapshot` in `pvp.py`); if there is none, the short run is published and the tab says "Short list: N of 20 tokens this time". In every case the tab shows "Snapshot: <date, Dubai time>" at the top. After **48 hours** the tab is labelled "Best pair (old data)" and a warning says the figures may no longer hold; after **7 days** the tab is hidden. The check runs in the browser against the current time, so a page nobody rebuilt still ages correctly.

## Pool fees read on-chain (added 10 Dec 2026)

The Best pair tab's pool fees come from **public on-chain data only**: each pool's own account on Solana, read with the JSON-RPC method `getMultipleAccounts` (base64) through the RPC the run already uses (`--rpc`: the optional `SOLANA_RPC_URL`, else the public mainnet RPC). No DEX website or DEX API is called. Until 10 Dec 2026 the fees came from Orca's, Raydium's and Meteora's public APIs; Meteora's Terms of Service define its Site as meteora.ag "and each of their subdomains" and forbid retrieval "by robot … or automated means", so the Meteora API was dropped, and Orca and Raydium were moved on-chain too (see OUTSIDE-LISTS.md for why).

**Checks before any byte is used** (`poolfees.py`): the account's owner must be the DEX's program; its size must be the layout's size; Anchor accounts must start with their discriminator (`sha256("account:<Name>")[:8]`); a Raydium config must belong to the same program as its pool. A pool that fails any check, a missing account, an RPC error or a figure of 10% or more leaves the pool on the fee in its name or the **assumed 0.25%** (labelled "assumed").

| DEX | Program | Account (bytes) | Field and offset | Fee |
|---|---|---|---|---|
| Meteora DLMM | `LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo` | `LbPair` (904) | `base_factor` u16 @8, `base_fee_power_factor` u8 @34, `bin_step` u16 @80 | `base_factor x bin_step x 10 x 10^power` over 1e9; base fee, can be higher |
| Orca | `whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc` | `Whirlpool` (653) | `tick_spacing` u16 @41, `fee_tier_index` u16 @43, `fee_rate` u16 @45 | `fee_rate / 10,000` %; adaptive when `fee_tier_index != tick_spacing` |
| Raydium CLMM | `CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK` | `PoolState` (1544) then `AmmConfig` (117) | pool: `amm_config` @9, `dynamic_fee_info` @1096 (80 bytes); config: `trade_fee_rate` u32 @47 | `trade_fee_rate / 10,000` %; dynamic (can be higher) when `dynamic_fee_info` is not all zero |
| Raydium CPMM | `CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C` | `PoolState` (637) then `AmmConfig` (236) | pool: `amm_config` @8, `enable_creator_fee` @390; config: `trade_fee_rate` u64 @12, `creator_fee_rate` u64 @108 | `(trade + creator if on) / 10,000` % |
| Raydium AMM v4 | `675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8` | `AmmInfo` (752, no discriminator; `status` @0 must be 1-7) | `swap_fee_numerator` u64 @176, `swap_fee_denominator` u64 @184 | `100 x numerator / denominator` % |

**Sources followed** (read 10 Dec 2026; only layouts and formulas are used, no code is copied, compiled or run):

- **Meteora DLMM** — [MeteoraAg/dlmm-sdk](https://github.com/MeteoraAg/dlmm-sdk) at commit `1532e540db41ac405dbf4c5bb2ddfceaa1f98ff1`: `idls/dlmm.json` lines 7067-7120 (`LbPair`: `parameters` first, `bin_step`) and 8530-8618 (`StaticParameters`: `base_factor` first, `base_fee_power_factor` at +26); `commons/src/extensions/lb_pair.rs` lines 136-144 (`get_base_fee` = `base_factor * bin_step * 10 * 10^base_fee_power_factor`), 146-176 (the variable fee) and 178-184 (`get_total_fee`, capped at `MAX_FEE_RATE`); the same formula in `ts-client/src/dlmm/helpers/fee.ts` lines 10-15; `FEE_PRECISION = 1,000,000,000` in `commons/src/constants.rs` line 24. Licence: the repository has **no LICENSE file** and GitHub reports none; `ts-client/package.json` declares "ISC". Since only the public layout and a formula are used, no licence condition is triggered, but it is noted here.
- **Orca Whirlpool** — [orca-so/whirlpools](https://github.com/orca-so/whirlpools) at commit `b798444af8728ea97801f29775ab1cd90263c032` (31 Aug 2024, Apache-2.0): `programs/whirlpool/src/state/whirlpool.rs` lines 14-26 and 60. Code from 27 Feb 2025 on is under the non-commercial "Orca License", so the layout is cited from the Apache-2.0 commit; the adaptive-fee rule (a fee tier index different from the tick spacing) is from Orca's public program documentation (`initialize_adaptive_fee_tier`: "InvalidFeeTierIndex - If the provided fee_tier_index is same to tick_spacing").
- **Raydium** — Apache-2.0 for all three programs ([docs.raydium.io/resources/license](https://docs.raydium.io/resources/license)). [raydium-clmm](https://github.com/raydium-io/raydium-clmm) at `6d7a0f82d2f293c553c69aaf943377367c6c4cc6`: `programs/amm/src/states/pool.rs` lines 60-150, `states/config.rs` lines 13-35, `states/pool_fee.rs` lines 218-223, `instructions/swap.rs` lines 456-466 and 562-568 (a swap pays `amm_config.trade_fee_rate`, plus the dynamic part when set). [raydium-cp-swap](https://github.com/raydium-io/raydium-cp-swap) at `3d69122790e97cd6aff24e8ba95940793773f58c`: `programs/cp-swap/src/states/pool.rs` lines 67-127, `states/config.rs` lines 8-38. [raydium-amm](https://github.com/raydium-io/raydium-amm) at `9c54069c6bd86d52cd6622705b98c274ee33ba4a`: `program/src/state.rs` lines 222-234 (`AmmStatus`), 430-450 (`Fees`), 603-641 (`AmmInfo`).

**Verification (10 Dec 2026, about 20:11 Dubai time (UTC+4), slots 479,862,300 to 479,862,325, public mainnet RPC, 3 calls).** Every pool in the recorded Best pair snapshot (`fixtures/pairs/pairs.json`, read from the DEX APIs on 10 Dec 2026 at 11:58 UTC) was read on-chain and decoded with `poolfees.py`: Meteora DLMM **41 of 41** distinct pools equal the old API `base_fee_pct` (none uses `base_fee_power_factor`), Orca **47 of 47** equal the old API `feeRate` and adaptive flag, Raydium **44 of 44** (34 CLMM, 7 CPMM, 3 AMM v4) equal the old API `feeRate` and dynamic flag. The one "meteora" pool that is not DLMM (USDC / USDT `32D4zR…`, owned by the Dynamic AMM program) is rejected by the owner check and stays assumed, as before. Real account bytes for 11 pools (4 Meteora DLMM with bin steps 4, 20, 10 and 80, 2 Orca of which 1 adaptive, 2 Raydium CLMM of which 1 dynamic, 1 CPMM with the creator fee on, 1 AMM v4, and the non-DLMM Meteora pool) and their 3 Raydium configs are kept in `tests/fixtures_poolfees_accounts.json` and decoded in `tests/test_poolfees.py`. Because every value matched, the recorded snapshot's fee labels now name the on-chain source (its `fees.note` says so); no fee value changed. The exact pools Auditor spot-checked by hand on 10 Dec were not written down, but they were drawn from this same snapshot, which is checked here in full.

**Cost.** One `getMultipleAccounts` per 100 pools plus one per 100 distinct Raydium configs: 3 calls for the 10 Dec snapshot (133 distinct pools, 12 configs), at most 8 per run. They are Solana RPC calls; `DAILY_COINGECKO_BUDGET` (57) does not change and does not include them. The run log prints "Pool fees: N Solana RPC calls" and the pairs payload keeps `fees.calls` and `calls.pool_fees`.

## Burn addresses (wallet check)

The Solana System Program address (`1111...1111`) and the incinerator (`1nc1nerator...`) hold tokens that nobody can move. The wallet check (Python, the hosted page, the Worker and the Blink) now says so and checks nothing, instead of printing a "paper" and "pocket" value for burned tokens.

## Which holdings get priced first (wallet check)

CoinGecko prices at most 30 tokens per call, and a big wallet can hold over a thousand mostly worthless airdrops. So the wallet check prices native SOL first (scored as wrapped SOL), then the mints with the largest raw balances, until its limit (Python 1,500; the page 600 through the hosted proxy; the Blink 300). Raw balance is a heuristic: it ignores decimals and price. On toly.sol's 1,114 tokens the 150 largest balances held 86% of the value from a full check, and the 300 largest 90%. Holdings past the limit are listed as "not priced (limit)" and counted as $0, so the totals can only be understated. Before 7 Dec 2026 the cut was made in account order, which dropped native SOL and most of the value of long wallets.

## Secrets scan (added 11 Dec 2026)

`.gitleaks.toml` keeps every default gitleaks rule on and adds one allowlist entry: a finding whose whole match is a `pubkey":"<base58, at most 44 characters>"` JSON field (a Solana address) is not reported. Those fields fill the recorded RPC fixtures (`fixtures/recorded/rpc_*.json`), and gitleaks 8.18 to 8.23 report each one as a `generic-api-key`; gitleaks 8.24 and later already skip them.

| gitleaks | working tree, without / with the config | git history, without / with the config |
|---|---|---|
| 8.18.4 (Ubuntu ships 8.18) | 1,107 / 0 | 2,218 / 0 |
| 8.21.2 | 1,107 / 0 | 2,218 / 0 |
| 8.30.1 (latest, 11 Dec 2026) | 0 / 0 | 0 / 0 |

`tests/test_gitleaks.py` proves the real rules still fire. It builds made-up keys at run time, in a temporary folder, and scans them with the config: a GitHub token and a UUID-style `api_key` hidden inside an `rpc_*.json` fixture, a base58 `api_key` in another JSON file, two keys in a Python file, and an 88-character Solana secret key. All six are reported with every version above; only the address fields are not. Run it with `GITLEAKS=/path/to/gitleaks python3 tests/test_gitleaks.py`; without a binary the scan tests are skipped and the pattern tests still run.

Limits: the entry is matched by shape, not by path, because gitleaks before 8.25 cannot require a path and a pattern together. So a value that looks exactly like a Solana address in a `pubkey` (or bare `key`) JSON field would not be reported anywhere in the repo. Keys under any other name, of any other shape, and every other rule are unaffected.
