/* Slippage maths for the Best pair tab. The Python twin is pairs.py (slippage, band, share_of_volume, best_pool); tests/test_pairs.py
   runs both on the same inputs. Estimated percent lost selling `trade` USD into a pool whose token side is worth `side` USD (constant
   product, no fees, no MEV): trade / (side + trade). */
function pmSlip(trade, side) { if (!(side >= 1) || !(trade > 0)) return null; return 100 * trade / (side + trade); }
var PM_BANDS = [[1, 'low', 'Low'], [3, 'moderate', 'Moderate'], [10, 'high', 'High'], [Infinity, 'very-high', 'Very high']];
function pmBand(pct) { for (var i = 0; i < PM_BANDS.length; i++) { if (pct < PM_BANDS[i][0]) return { key: PM_BANDS[i][1], label: PM_BANDS[i][2] }; } return { key: 'very-high', label: 'Very high' }; }
function pmShare(trade, vol) { return vol > 0 ? 100 * trade / vol : null; }
/* the eligible pool (p.eligible is decided in Python from the weak-pairing flags) with the lowest slippage at `size`; ties go to more TVL */
function pmBest(pools, size) {
  var best = null, bs = null;
  for (var i = 0; i < pools.length; i++) {
    var p = pools[i]; if (!p.eligible) continue;
    var s = pmSlip(size, p.side); if (s === null) continue;
    if (best === null || s < bs || (s === bs && p.tvl > best.tvl)) { best = p; bs = s; }
  }
  return best;
}
