/* Loss maths for the Best pair tab. The Python twin is pairs.py (slippage, band, share_of_volume, best_pool); tests/test_pairs.py runs both on
   the same inputs. Estimated percent lost selling `trade` USD into ONE pool that holds `side` USD of the token, fee included: the pool takes its
   fee first (t = trade * (1 - fee)) and pays out t * side / (side + t); loss = 1 - payout / trade. With no fee: trade / (side + trade). */
function pmSlip(trade, side, feePct) {
  if (!(side >= 1) || !(trade > 0)) return null;
  var f = Math.max(0, Math.min(feePct || 0, 100)) / 100, t = trade * (1 - f);
  return 100 * (1 - t * side / (side + t) / trade);
}
var PM_BANDS = [[1, 'low', 'Low'], [3, 'moderate', 'Moderate'], [10, 'high', 'High'], [Infinity, 'very-high', 'Very high']];
function pmBand(pct) { for (var i = 0; i < PM_BANDS.length; i++) { if (pct < PM_BANDS[i][0]) return { key: PM_BANDS[i][1], label: PM_BANDS[i][2] }; } return { key: 'very-high', label: 'Very high' }; }
function pmShare(trade, vol) { return vol > 0 ? 100 * trade / vol : null; }
/* the eligible pool (p.eligible is decided in Python from the weak-pairing flags) with the lowest slippage at `size`; ties go to more TVL */
function pmBest(pools, size) {
  var best = null, bs = null;
  for (var i = 0; i < pools.length; i++) {
    var p = pools[i]; if (!p.eligible) continue;
    var s = pmSlip(size, p.side, p.fee_pct); if (s === null) continue;
    if (best === null || s < bs || (s === bs && p.tvl > best.tvl)) { best = p; bs = s; }
  }
  return best;
}
/* How old is the pairs snapshot? `generated` is "YYYY-MM-DD HH:MM" in UTC. Returns 'fresh', 'stale' (older than staleH hours) or 'hidden'
   (older than hideD days). A missing or unreadable time counts as hidden: the page never shows pairs it cannot date. Python twin: pairs.freshness. */
function pmFresh(generated, nowMs, staleH, hideD) {
  var t = Date.parse(String(generated || '').replace(' ', 'T') + ':00Z');
  if (isNaN(t)) return 'hidden';
  var h = (nowMs - t) / 3600000;
  return h > hideD * 24 ? 'hidden' : h > staleH ? 'stale' : 'fresh';
}
/* The words after an estimated loss: "(fee included)" when the pool's fee was read (on-chain from its pool account, or from its name), "(fee included: base fee, can be
   higher)" when it was read but moves with the market (Orca adaptive, Raydium dynamic, Meteora DLMM), "(incl. an assumed 0.25% fee)" when the
   default was assumed. Python twin: pairs.fee_note. */
function pmFeeNote(p) {
  var src = String((p && p.fee_src) || '');
  if (src.indexOf("from ") === 0) return p.fee_kind === 'adaptive' ? '(fee included: base fee, can be higher)' : '(fee included)';
  var f = p && typeof p.fee_pct === 'number' ? p.fee_pct : 0.25;
  return '(incl. an assumed ' + f + '% fee)';
}
/* Price impact of selling `size` USD into ONE pool holding `side` USD of the token, against a `ref`-dollar sale into the same pool, fee left out:
   (size - ref) / (side + size). Same yardstick as vs_small_pct (the quote from Jupiter's Metis Swap API against the $100 quote from the same API). Python twin: pairs.impact_vs_ref. */
function pmImpact(size, side, ref) {
  ref = typeof ref === 'number' ? ref : 100;
  if (!(side >= 1) || !(size > ref)) return null;
  return 100 * (size - ref) / (side + size);
}
/* True when the single pool's price impact is well above the impact on Jupiter's route (gap points and ratio times) AND the route sells the token
   through more than one pool (splitPools = distinct pools on its first hop). A negative routed figure counts as zero for this test only.
   Python twin: pairs.routed_gap. */
function pmRouted(single, routed, gapPct, ratio, splitPools) {
  if (typeof single !== 'number' || typeof routed !== 'number' || single !== single || routed !== routed) return false;
  if (typeof splitPools === 'number' && splitPools < 2) return false;
  var r = Math.max(0, routed), g = typeof gapPct === 'number' ? gapPct : 1, k = typeof ratio === 'number' ? ratio : 2;
  return single - r >= g && single >= k * Math.max(r, 0.01);
}
