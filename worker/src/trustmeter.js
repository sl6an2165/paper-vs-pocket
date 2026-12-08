// Liquidity trust meter: a rule-based 0-100 data-quality score. JavaScript twin of trustmeter.py.
// Keep the two in step: tests/trust_meter_cases.json holds the expected answers and both languages are tested against it.
// This file is an ES module for the Worker and is inlined (without `export`) into the page by page.py.
export const MINUS = "\u2212";
export const LOOKALIKE_CAP = 24;
export const MATERIAL_POOL_SHARE = 0.5;
export const TRUST_RULES = [
  ["LOOKALIKE", "Lookalike of a major token", -35, "", "The ticker reads like a major asset (USDT, USDC, SOL and others) but the mint is not the one CoinGecko lists. Compare the mint, not the ticker. Scores for lookalikes are capped inside the red band."],
  ["NOT_CREDITED", "Pool liquidity not counted", -50, "", "Liquidity only counts when the other side of the pool is a real asset and the pool value is not circular. Here it is not, so the gap and exit-cost checks get no credit."],
  ["CIRCULAR", "Pool value is circular", -20, "CIRCULAR TVL", ""],
  ["UNSTABLE", "Liquidity swings wildly", -20, "UNSTABLE", ""],
  ["OTHER_LOOKALIKE", "Paired with another lookalike", -10, "", "The other token in its main pool is itself a lookalike with no real value, so that side is not money a seller could receive."],
  ["SUSPECT", "Top pool is mostly the other token", -10, "SUSPECT TOP POOL", ""],
  ["MINT", "Mint authority still set", -10, "", "More of this token can still be created. Established issuers (for example Circle for USDC) keep this by design; it matters most for unknown tokens."],
  ["FREEZE", "Freeze authority still set", -10, "", "Balances can still be frozen by the authority. Established issuers keep this by design; it matters most for unknown tokens."],
  ["CONCENTRATED", "Concentrated-liquidity pool", -5, "CONCENTRATED", ""],
  ["GAP_100000", "Valuation 100,000×+ the money in pools", -30, "GAP>", ""],
  ["GAP_1000", "Valuation 1,000×+ the money in pools", -20, "GAP>", ""],
  ["GAP_100", "Valuation 100×+ the money in pools", -10, "GAP>", ""],
  ["EXIT_50", "Selling $10k loses 50%+", -20, "EXIT10k>", ""],
  ["EXIT_10", "Selling $10k loses 10%+", -10, "EXIT10k>", ""],
  ["MINT_OK", "Mint authority revoked", 0, "", "Supply is fixed: no more of this token can be created."],
  ["FREEZE_OK", "No freeze authority", 0, "", "Nobody can freeze balances of this token."],
  ["GAP_OK", "Valuation under 100× the pools", 0, "GAP>", ""],
  ["EXIT_OK", "Selling $10k loses under 10%", 0, "EXIT10k>", ""],
];
export const TRUST_BANDS = [[80, "Higher", "green"], [50, "Mixed", "amber"], [25, "Low", "red"], [0, "Very low", "red"]];
export const TRUST_DISCLAIMER = "Educational, not investment advice.";
const TRUST_UNSCORED = "Liquidity trust: not scored (not enough data for this token). " + TRUST_DISCLAIMER;
export const TRUST_NOT_IN_SNAPSHOT = "Liquidity trust: not scored (this token is not in the latest snapshot, so its pools and on-chain checks were not analysed). " + TRUST_DISCLAIMER;
const TRUST_REASONS = {
  lookalike: "this mint is a lookalike",
  other_lookalike: "the other side of its main pool is another lookalike",
  circular: "its main pool's TVL is circular",
  other_unreal: "the other side of its main pool is not a real asset and that pool holds most of its liquidity",
};
function tmHas(v) { return v !== null && v !== undefined; }
function tmRule(key) { for (let i = 0; i < TRUST_RULES.length; i++) if (TRUST_RULES[i][0] === key) return i; return -1; }
function tmItem(key, detail) {
  const i = tmRule(key), r = TRUST_RULES[i], pts = r[2];
  return { key: key, label: r[1], points: pts, level: pts === 0 ? "green" : (pts <= -20 ? "red" : "amber"), flag: r[3], help: r[4], detail: detail || "", _o: i };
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
  if (res.capped) s += " Capped at " + LOOKALIKE_CAP + " because it is a lookalike mint.";
  if (!res.onchain) s += " On-chain authority checks not run.";
  return s + " " + TRUST_DISCLAIMER;
}
export function trustScore(row, trust, isLookalike) {
  row = row || {}; trust = trust || {};
  const flags = {}; String(row.flags || "").split(" | ").forEach(function (f) { if (f) flags[f] = true; });
  const otherReal = row.main_pool_other_real;
  const unstable = !!row.unstable;
  const circular = !!row.circular_tvl || !!flags["CIRCULAR TVL"];
  const otherLookalike = !!row.main_pool_other_is_lookalike;
  const lookalike = !!isLookalike;
  if (!tmHas(otherReal) && !(lookalike || otherLookalike || circular)) return { scored: false, score: null, band: "Not scored", level: "grey", items: [], capped: false, onchain: false, line: TRUST_UNSCORED };
  const ts = row.main_pool_token_side_usd, ra = row.token_side_reserve_all_pools_usd;
  const share = (tmHas(ts) && tmHas(ra) && ra > 0) ? ts / ra : null;
  let items = [];
  if (lookalike) items.push(tmItem("LOOKALIKE"));
  if (circular) items.push(tmItem("CIRCULAR"));
  if (unstable) items.push(tmItem("UNSTABLE"));
  if (otherLookalike) items.push(tmItem("OTHER_LOOKALIKE"));
  if (flags["SUSPECT TOP POOL"]) items.push(tmItem("SUSPECT"));
  if (flags["CONCENTRATED"]) items.push(tmItem("CONCENTRATED"));
  const mintSet = trust.mint_authority_set, freezeSet = trust.freeze_authority_set;
  if (tmHas(mintSet)) items.push(tmItem(mintSet ? "MINT" : "MINT_OK"));
  if (tmHas(freezeSet)) items.push(tmItem(freezeSet ? "FREEZE" : "FREEZE_OK"));
  let reason = "";
  if (lookalike) reason = TRUST_REASONS.lookalike;
  else if (otherLookalike) reason = TRUST_REASONS.other_lookalike;
  else if (circular) reason = TRUST_REASONS.circular;
  else if (!otherReal && (share === null || share >= MATERIAL_POOL_SHARE)) reason = TRUST_REASONS.other_unreal;
  if (reason) items.push(tmItem("NOT_CREDITED", reason));
  else {
    const gap = (unstable && tmHas(row.gap_max)) ? row.gap_max : row.gap_ratio;
    if (tmHas(gap)) items.push(tmItem(gap >= 100000 ? "GAP_100000" : gap >= 1000 ? "GAP_1000" : gap >= 100 ? "GAP_100" : "GAP_OK"));
    const loss = row.sell_10k_loss_pct_main;
    if (tmHas(loss)) items.push(tmItem(loss >= 50 ? "EXIT_50" : loss >= 10 ? "EXIT_10" : "EXIT_OK"));
  }
  if (!items.length) return { scored: false, score: null, band: "Not scored", level: "grey", items: [], capped: false, onchain: false, line: TRUST_UNSCORED };
  items.sort(function (a, b) { return a.points - b.points || a._o - b._o; });
  items = items.map(function (i) { return { key: i.key, label: i.label, points: i.points, level: i.level, flag: i.flag, help: i.help, detail: i.detail }; });
  let score = 100; items.forEach(function (i) { score += i.points; });
  score = Math.max(0, Math.min(100, score));
  let capped = false;
  if (lookalike && score > LOOKALIKE_CAP) { score = LOOKALIKE_CAP; capped = true; }
  const b = trustBand(score);
  const res = { scored: true, score: score, band: b[0], level: b[1], items: items, capped: capped, onchain: tmHas(mintSet) || tmHas(freezeSet) };
  res.line = trustLine(res);
  return res;
}
