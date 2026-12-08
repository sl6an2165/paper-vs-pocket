# Methodology (same text as the "Methodology" box in the report)
**Purpose:** compare the headline valuation of a Solana token with the money actually in DEX pools, and estimate what a USD 1,000 or USD 10,000 sale would lose. Educational only; not investment advice; not a recommendation to buy, sell or hold anything.

**Inputs (CoinGecko API, Demo plan, GeckoTerminal onchain data)**
- Valuation = `market_cap_usd` if present, otherwise `fdv_usd`.
- Token-side liquidity (all pools) = `total_reserve_in_usd` (token side only, across all its pools).
- Main pool = the token's most liquid pool (`include=top_pools`), with its token-side and quote-side dollar values (`include_composition=true`). If those two values are missing, the pool is assumed balanced (half the TVL on each side).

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
recommendation, and a high score is not a reason to buy anything. **Educational, not investment advice.** The page, the README findings block, the Blink
(Python server and Cloudflare Worker) and the wallet check all show the same score, from one rule table (`trustmeter.py`; a JavaScript twin in
`worker/src/trustmeter.js` is pinned to it by `tests/trust_meter_cases.json`).

**How it is calculated.** Start at 100. Subtract the points below for each flag that applies. Clamp to 0–100. Every card lists the flags that moved the score and by how
many points, with a plain-English chip coloured red, amber or green (each chip also carries a symbol and the number, so colour is never the only signal).

| Rule | Points |
|---|---|
| Lookalike of a major token | −35 |
| Pool liquidity not counted | −50 |
| Pool value is circular | −20 |
| Liquidity swings wildly | −20 |
| Paired with another lookalike | −10 |
| Top pool is mostly the other token | −10 |
| Mint authority still set | −10 |
| Freeze authority still set | −10 |
| Concentrated-liquidity pool | −5 |
| Valuation 100,000×+ the money in pools | −30 |
| Valuation 1,000×+ the money in pools | −20 |
| Valuation 100×+ the money in pools | −10 |
| Selling $10k loses 50%+ | −20 |
| Selling $10k loses 10%+ | −10 |
| Mint authority revoked | 0 (shown as a green check) |
| No freeze authority | 0 (shown as a green check) |
| Valuation under 100× the pools | 0 (shown as a green check) |
| Selling $10k loses under 10% | 0 (shown as a green check) |

Bands: 80–100 Higher; 50–79 Mixed; 25–49 Low; 0–24 Very low.

Only the largest valuation-gap tier and the largest exit-cost tier apply. Mint and freeze rows appear only for tokens we read on-chain (every lookalike and the biggest flagged
gaps, up to 15 per run); other tokens are scored on pool data only and the card says so. Established issuers (for example Circle for USDC) keep mint and freeze authority by design,
so a deduction there is a data-quality note, not an accusation.

**Hard cap.** A lookalike or impostor mint (ticker reads as a major asset, mint is not the one CoinGecko lists) can never score above 24, which is inside the red band, however much liquidity it shows.

**Liquidity only earns credit when it can be trusted.** The valuation-gap and exit-cost rows are only used when pool liquidity is credited. It is *not* credited, and one flat
"Pool liquidity not counted" deduction replaces those rows, when any of these is true:

1. the mint is a lookalike;
2. the other side of its main pool is another lookalike (that side is not money a seller could receive);
3. the main pool's TVL is circular (CIRCULAR TVL);
4. the other side of its main pool is not a real asset (SOL, USDC, USDT, or any Solana token CoinGecko lists in `/coins/list?include_platform=true`) *and* that pool holds at least half of the token's token-side liquidity across all pools (if that share is unknown, it is treated as holding most of it).

Because of this, a fake token with $500M of apparent liquidity scores below a genuine token with little (`tests/test_trustmeter.py` pins this case).

**Not scored.** A token whose pool partner is unknown (and that has no lookalike or circular flag), or for which nothing could be measured, shows "Not scored". A missing score is never shown as 100.
The Blink only scores tokens that are in the latest published snapshot; its live fallback for other mints does not show a score.

**What it is not.** It does not look at holders, team, audits, social signals or price direction, and the thresholds are the author's arbitrary starting points, not industry standards.
A low score means "check the mint and the pools before relying on any number here", not "this is a scam".

## Which holdings get priced first (wallet check)

CoinGecko prices at most 30 tokens per call, and a big wallet can hold over a thousand mostly worthless airdrops. So the wallet check prices native SOL first (scored as wrapped SOL), then the mints with the largest raw balances, until its limit (Python 1,500; the page 600 through the hosted proxy; the Blink 300). Raw balance is a heuristic: it ignores decimals and price. On toly.sol's 1,114 tokens the 150 largest balances held 86% of the value from a full check, and the 300 largest 90%. Holdings past the limit are listed as "not priced (limit)" and counted as $0, so the totals can only be understated. Before 7 Dec 2026 the cut was made in account order, which dropped native SOL and most of the value of long wallets.
