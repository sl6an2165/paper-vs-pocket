// Liquidity trust meter: a rule-based 0-100 data-quality score. JavaScript twin of trustmeter.py.
// Keep the two in step: tests/trust_meter_cases.json holds the expected answers and both languages are tested against it.
// This file is an ES module for the Worker and is inlined (without `export`) into the page by page.py.
export const MINUS = "\u2212";
export const LOOKALIKE_CAP = 24;
export const UNCHECKED_CAP = 79;
export const MATERIAL_POOL_SHARE = 0.5;
export const YOUNG_POOL_DAYS = 7;
export const TOP10_PCT = 90;
export const ESTABLISHED = {"So11111111111111111111111111111111111111112": "NATIVE_OK", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "ISSUER_OK", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "ISSUER_OK"};
export const TRUST_RULES = [
  ["LOOKALIKE", "Lookalike of a major token", -35, "", "The ticker reads like a major asset (USDT, USDC, SOL and others) but the mint is not the one CoinGecko lists. Compare the mint, not the ticker. Scores for lookalikes are capped inside the red band."],
  ["NOT_CREDITED", "Pool liquidity not counted", -50, "", "Liquidity only counts when it can be trusted: a real other side, a pool that is not circular, thin or brand new. Here it is not, so the gap and exit-cost checks get no credit."],
  ["UNSTABLE", "Liquidity swings wildly", -25, "UNSTABLE", ""],
  ["CIRCULAR", "Pool value is circular", -20, "CIRCULAR TVL", ""],
  ["TOP10", "Top 10 holders own 90%+", -10, "", "Ten wallets hold at least 90% of the supply (one of them may be a pool). Needs the on-chain holder check."],
  ["OTHER_LOOKALIKE", "Paired with another lookalike", -10, "", "The other token in its main pool is itself a lookalike with no real value, so that side is not money a seller could receive."],
  ["SUSPECT", "Top pool is mostly the other token", -10, "SUSPECT TOP POOL", ""],
  ["THIN", "Thin main pool", -10, "THIN POOL", ""],
  ["YOUNG", "Main pool under 7 days old (liquidity untested)", -10, "", "The main pool was created less than 7 days ago, so its liquidity has not been tested by time. New pools can be filled and drained quickly. Deducted when this is why liquidity is not counted."],
  ["UNUSUAL", "Ticker uses unusual letters", -10, "UNUSUAL SYMBOL", ""],
  ["MINT", "Mint authority still set", -10, "", "More of this token can still be created. Needs the on-chain check."],
  ["FREEZE", "Freeze authority still set", -10, "", "Balances can still be frozen by the authority. Needs the on-chain check."],
  ["CONCENTRATED", "Concentrated-liquidity pool", -5, "CONCENTRATED", ""],
  ["GAP_100000", "Valuation 100,000×+ the money in pools", -25, "GAP>", ""],
  ["GAP_1000", "Valuation 1,000×+ the money in pools", -20, "GAP>", ""],
  ["GAP_100", "Valuation 100×+ the money in pools", -10, "GAP>", ""],
  ["EXIT_50", "Selling $10k loses 50%+", -25, "EXIT10k>", ""],
  ["EXIT_10", "Selling $10k loses 10%+", -10, "EXIT10k>", ""],
  ["MINT_OK", "Mint authority revoked", 0, "", "Supply is fixed: no more of this token can be created."],
  ["FREEZE_OK", "No freeze authority", 0, "", "Nobody can freeze balances of this token."],
  ["GAP_OK", "Valuation under 100× the pools", 0, "GAP>", ""],
  ["EXIT_OK", "Selling $10k loses under 10%", 0, "EXIT10k>", ""],
  ["ISSUER_OK", "Stablecoin issuer keeps authority by design", 0, "", "The issuer keeps mint and freeze authority by design (as Circle does for USDC and Tether for USDT), so these are not penalised and the on-chain check is not needed."],
  ["NATIVE_OK", "Native asset, no mint or freeze authority", 0, "", "Wrapped SOL is the native asset: its mint has no mint authority and no freeze authority by design, so the on-chain check is not needed."],
];
export const TRUST_BANDS = [[80, "Lower concern", "green"], [50, "Mixed", "amber"], [25, "High concern", "red"], [0, "Very high concern", "red"]];
export const TRUST_DISCLAIMER = "Educational, not investment advice.";
const TRUST_NEUTRAL = ["ISSUER_OK", "NATIVE_OK"];
const TRUST_UNSCORED = "Liquidity trust: not scored (not enough data for this token). " + TRUST_DISCLAIMER;
export const TRUST_NOT_IN_SNAPSHOT = "Liquidity trust: not scored (this token is not in the latest snapshot, so its pools and on-chain checks were not analysed). " + TRUST_DISCLAIMER;
const TRUST_REASONS = {
  lookalike: "this mint is a lookalike",
  other_lookalike: "the other side of its main pool is another lookalike",
  circular: "its main pool's TVL is circular",
  young: "its main pool is under 7 days old, so the liquidity is untested",
  thin: "its main pool holds under $50,000 (THIN POOL)",
  other_unreal: "the other side of its main pool is not a real asset and that pool holds most of its liquidity",
};
function tmHas(v) { return v !== null && v !== undefined; }
function tmNum(v) { return typeof v === "number" && isFinite(v); }
function tmRule(key) { for (let i = 0; i < TRUST_RULES.length; i++) if (TRUST_RULES[i][0] === key) return i; return -1; }
function tmItem(key, detail) {
  const i = tmRule(key), r = TRUST_RULES[i], pts = r[2];
  const level = TRUST_NEUTRAL.indexOf(key) >= 0 ? "grey" : (pts === 0 ? "green" : (pts <= -20 ? "red" : "amber"));
  return { key: key, label: r[1], points: pts, level: level, flag: r[3], help: r[4], detail: detail || "", _o: i };
}
export function trustBand(score) {
  for (let i = 0; i < TRUST_BANDS.length; i++) if (score >= TRUST_BANDS[i][0]) return [TRUST_BANDS[i][1], TRUST_BANDS[i][2]];
  const b = TRUST_BANDS[TRUST_BANDS.length - 1]; return [b[1], b[2]];
}
export function trustLine(res) {
  if (!res.scored) return TRUST_UNSCORED;
  let s = "Liquidity trust: " + res.score + "/100 (" + res.band + ").";
  const moved = res.items.filter(function (i) { return i.points < 0; });
  if (moved.length) s += " Moved by: " + moved.map(function (i) { return i.label.toLowerCase() + " " + MINUS + (-i.points); }).join("; ") + ".";
  else s += " No deductions.";
  if (res.cap_reason === "lookalike") s += " Capped at " + LOOKALIKE_CAP + " because it is a lookalike mint.";
  if (res.unchecked) s += " Unchecked: on-chain checks were not run, so the score cannot exceed " + UNCHECKED_CAP + ".";
  return s + " " + TRUST_DISCLAIMER;
}
function tmUnscored() {
  return { scored: false, score: null, band: "Not scored", level: "grey", items: [], capped: false, cap: null, cap_reason: "", onchain: false, unchecked: false, line: TRUST_UNSCORED };
}
export function trustScore(row, trust, isLookalike) {
  row = row || {}; trust = trust || {};
  const flags = {}; String(row.flags || "").split(" | ").forEach(function (f) { if (f) flags[f] = true; });
  const established = ESTABLISHED[row.address] || "";
  const otherReal = established ? true : row.main_pool_other_real;
  const unstable = !!row.unstable;
  const circular = !!row.circular_tvl || !!flags["CIRCULAR TVL"];
  const otherLookalike = !!row.main_pool_other_is_lookalike;
  const lookalike = !!isLookalike;
  if (!tmHas(otherReal) && !(lookalike || otherLookalike || circular)) return tmUnscored();
  const ts = row.main_pool_token_side_usd, ra = row.token_side_reserve_all_pools_usd;
  const share = (tmHas(ts) && tmHas(ra) && ra > 0) ? ts / ra : null;
  const age = row.pool_age_days;
  const matters = share === null || share >= MATERIAL_POOL_SHARE;
  const young = tmNum(age) && age < YOUNG_POOL_DAYS && matters;
  const thin = !!flags["THIN POOL"] && matters;
  let items = [];
  if (lookalike) items.push(tmItem("LOOKALIKE"));
  if (circular) items.push(tmItem("CIRCULAR"));
  if (unstable) items.push(tmItem("UNSTABLE"));
  if (otherLookalike) items.push(tmItem("OTHER_LOOKALIKE"));
  if (flags["SUSPECT TOP POOL"]) items.push(tmItem("SUSPECT"));
  if (flags["CONCENTRATED"]) items.push(tmItem("CONCENTRATED"));
  if (thin) items.push(tmItem("THIN"));
  if (flags["UNUSUAL SYMBOL"]) items.push(tmItem("UNUSUAL"));
  const top10 = trust.top10_pct;
  if (tmNum(top10) && top10 >= TOP10_PCT) items.push(tmItem("TOP10"));
  const mintSet = trust.mint_authority_set, freezeSet = trust.freeze_authority_set;
  if (established) items.push(tmItem(established));
  else {
    if (tmHas(mintSet)) items.push(tmItem(mintSet ? "MINT" : "MINT_OK"));
    if (tmHas(freezeSet)) items.push(tmItem(freezeSet ? "FREEZE" : "FREEZE_OK"));
  }
  let reason = "";
  if (lookalike) reason = TRUST_REASONS.lookalike;
  else if (otherLookalike) reason = TRUST_REASONS.other_lookalike;
  else if (circular) reason = TRUST_REASONS.circular;
  else if (young) reason = TRUST_REASONS.young;
  else if (thin) reason = TRUST_REASONS.thin;
  else if (!otherReal && (share === null || share >= MATERIAL_POOL_SHARE)) reason = TRUST_REASONS.other_unreal;
  if (reason) {
    items.push(tmItem("NOT_CREDITED", reason));
    if (reason === TRUST_REASONS.young) items.push(tmItem("YOUNG"));
  } else {
    const gap = (unstable && tmHas(row.gap_max)) ? row.gap_max : row.gap_ratio;
    if (tmHas(gap)) items.push(tmItem(gap >= 100000 ? "GAP_100000" : gap >= 1000 ? "GAP_1000" : gap >= 100 ? "GAP_100" : "GAP_OK"));
    const loss = row.sell_10k_loss_pct_main;
    if (tmHas(loss)) items.push(tmItem(loss >= 50 ? "EXIT_50" : loss >= 10 ? "EXIT_10" : "EXIT_OK"));
  }
  if (!items.length) return tmUnscored();
  items.sort(function (a, b) { return a.points - b.points || a._o - b._o; });
  items = items.map(function (i) { return { key: i.key, label: i.label, points: i.points, level: i.level, flag: i.flag, help: i.help, detail: i.detail }; });
  let score = 100; items.forEach(function (i) { score += i.points; });
  score = Math.max(0, Math.min(100, score));
  const onchain = tmHas(mintSet) || tmHas(freezeSet);
  const unchecked = !onchain && !established;
  let cap = null, capReason = "";
  if (lookalike && score > LOOKALIKE_CAP) { score = LOOKALIKE_CAP; cap = LOOKALIKE_CAP; capReason = "lookalike"; }
  if (unchecked && score > UNCHECKED_CAP) { score = UNCHECKED_CAP; cap = UNCHECKED_CAP; capReason = "unchecked"; }
  const b = trustBand(score);
  const res = { scored: true, score: score, band: b[0], level: b[1], items: items, capped: cap !== null, cap: cap, cap_reason: capReason, onchain: onchain, unchecked: unchecked };
  res.line = trustLine(res);
  return res;
}
