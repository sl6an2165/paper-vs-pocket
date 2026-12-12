"""Best pair: where is it cheapest to sell a token, and is each pool's price real? Information only: nothing here changes a score.

For the largest Solana tokens by 24h volume (plus wrapped SOL) it lists every pool, grouped by what the token is paired with
(USDC, USDT, SOL, other), and shows for each one
  * an estimated LOSS: the percent lost selling a given size into that ONE pool, from the pool's own reserves (the same pool-math estimate the
    rest of the page uses) PLUS the pool's trading fee (read from the pool's own account on Solana for Orca, Raydium and Meteora DLMM pools, see poolfees.py; else from the fee tier in
    the pool's name where it shows one, e.g. "USDC / USDT 0.01%"; otherwise DEFAULT_FEE_PCT is assumed and the page says so). It ignores network
    fees and MEV, and concentrated-liquidity pools can differ,
  * the trade size as a share of the pool's 24h volume,
  * PRICE OUT OF LINE: the pool's price against the liquidity-weighted median price of the token's pools (threshold OUT_OF_LINE_PCT),
  * WEAK PAIRING flags that reuse the page's own rules (thin pool, young pool, unknown or lookalike partner, token side under 1% of TVL).
The BEST PAIR for a trade size is the eligible pool with the lowest slippage at that size. Only pools paired with USDC, USDT or SOL are eligible
(a sale into any other token returns that token and needs a second swap); pools carrying a suspect, lookalike, unknown-partner or no-trading flag, or
priced more than FAR_OFF_PCT from the median, are not eligible either.

Only tokens with at least one eligible pool are listed: a token whose pools are all flagged or empty is skipped and the next token by volume
takes its place (backfill), as far as the call cap allows.

Cost, separate from the daily run (own call cap, own cache, OFF unless --pairs is given): 1 CoinGecko call per token looked at (its pools by 24h
volume, up to 20) plus up to VERIFY_CALLS pools/multi calls (30 pools each, include_composition=true) to check the composition of the pools that
decide the answer; the whole run never exceeds the cap (25). Pool fees come from public on-chain data, the pools' own accounts read through Solana
RPC (about 3 getMultipleAccounts calls, not CoinGecko's). Optional: a quote from Jupiter's Metis Swap API per size, keyless, 0.5 requests/s, cached, shown beside the best single pool.
Every external call is capped and cached; a failed one removes its piece, never the run.
"""
import os
import re
import time
from datetime import datetime, timezone

import mainpool
import outside
import poolfees
import pvp
import trustmeter

SIZES = (1000, 10000, 100000)       # trade sizes the table reports (the page slider accepts any size)
DEFAULT_SIZE = 10000
BANDS = ((1.0, "low", "Low"), (3.0, "moderate", "Moderate"), (10.0, "high", "High"), (float("inf"), "very-high", "Very high"))
OUT_OF_LINE_PCT = 2.0               # a pool priced more than this far from the liquidity-weighted median is "out of line"
FAR_OFF_PCT = 10.0                  # ... and more than this far is also kept out of the best-pair choice
MIN_COMPARE_TVL = 10000.0           # only pools at least this big set or are compared with the median price
MIN_LISTED_TVL = 1000.0             # pools under this TVL and under this 24h volume are left out of the table as dust
MAX_POOLS_SHOWN = 12
DEFAULT_FEE_PCT = 0.25              # pool fee assumed when neither the DEX's API nor the pool's name gives one (a typical volatile-pair fee; stable pairs are often lower)
WASH_MIN_POOL_USD = 1000.0          # below this a pool is dust and a volume ratio is just noise (a $0.02 pool with $24M of "volume" is a unit error, not a signal)
WASH_VOLUME_RATIO = 100.0           # a pool whose 24h volume is more than this many times its total value gets a warning: that pattern can come
                                    # from wash trading or from very fast turnover, so the volume figure (and "share of a day's trading") is unreliable
THIN_POOL_USD = pvp.THIN_POOL_USD
YOUNG_DAYS = trustmeter.YOUNG_POOL_DAYS
TOP_TOKENS = 20
PAIRS_STALE_HOURS = 48              # the page marks the Best pair data "stale" when its snapshot is older than this ...
PAIRS_HIDE_DAYS = 7                 # ... and hides the tab when it is older than this (refreshed daily with the page; kept if a pairs run fails)
DEFAULT_MAX_CALLS = 25              # own CoinGecko cap for this run: up to 20 pool lists + up to 4 verification calls
VERIFY_PER_TOKEN = 2                # pools per token whose composition is checked (the best two by slippage at DEFAULT_SIZE)
VERIFY_BATCH = 30                   # pools per pools/multi call
VERIFY_CALLS = 4
POOL_LIST_BREAKER = 3               # stop asking for pool lists after this many failures in a row (CoinGecko is down or refusing; don't burn the budget)
VERIFY_RESERVE = 2                  # CoinGecko calls kept back for the composition check while the pool lists (and the backfill) are fetched
BACKFILL_EXTRA = 12                 # at most this many more tokens than TOP_TOKENS are looked at to replace tokens with no eligible pool
ROUTED_GAP_PCT = 1.0                # the page says a single-pool figure "overstates" the loss when it is this many points above Jupiter's routed loss ...
ROUTED_RATIO = 2.0                  # ... and at least this many times as big (JS twin: pairmath.js pmRouted)
# Venues where one market maker quotes its own inventory ("proprietary AMMs", Solana's market-maker venues). Their volume is a small pool turned over
# many times a day, so "volume far above the pool" is normal there and gets the soft wording instead of the wash-trading warning. Matched on the
# lower-case dex id with punctuation removed; the list and its sources are in METHODOLOGY.md.
PROP_AMM_KEYS = frozenset(("humidifi", "solfi", "solfiv2", "zerofi", "goonfi", "goonfiv2", "tessera", "tesserav", "bisonfi", "scorch", "whalestreet",
                           "hadron", "hadronfi", "quantum", "quantumamm", "quay", "alphaq", "aquifer", "obric", "obricv2"))
JUP_QUOTE = "https://api.jup.ag/swap/v1/quote"
JUP_QUOTE_GAP_S = 2.1               # keyless: 0.5 requests/s
JUP_QUOTE_TTL_S = 1800
JUP_MAX_QUOTES = 64               # per token: one $100 reference quote + the $1k and $10k quotes = 3, so up to 21 tokens
JUP_SLIPPAGE_BPS = 50
JUP_REF_USD = 100                   # compared with the $100 quote from Jupiter's Metis Swap API (not with CoinGecko's price)
JUP_UNUSABLE_LOSS_PCT = 50.0       # a $100 reference quote that returns under half the value means CoinGecko's price and the route disagree: "not usable"
BLOCKING = ("SUSPECT POOL", "LOOKALIKE PARTNER", "UNKNOWN PARTNER", "NO TRADING", "OTHER QUOTE")   # these keep a pool out of the best-pair choice
FLAG_HELP = {
    "THIN POOL": "The pool holds under $%s in total (the same bar as the main table)." % "{:,}".format(int(THIN_POOL_USD)),
    "NEW POOL": "The pool is under %d days old, so it has not been tested by time." % YOUNG_DAYS,
    "SUSPECT POOL": "This token makes up under 1% of the pool's value: the pool's headline value is mostly the other token.",
    "LOOKALIKE PARTNER": "The other side of the pool is a token this page flags as a lookalike of a major asset.",
    "UNKNOWN PARTNER": "The other side is not SOL, USDC or USDT and is not on CoinGecko's coin list.",
    "NO TRADING": "The pool had no 24h volume.",
    "VOLUME FAR ABOVE POOL": "24h volume is more than %d times the pool's total value. That pattern can come from wash trading or from very fast turnover, so treat the volume figure as unreliable." % WASH_VOLUME_RATIO,
    "HIGH TURNOVER": "24h volume is more than %d times the pool's total value. High turnover, typical of market-maker venues: one market maker re-quotes the same inventory all day. It is not by itself a sign of wash trading, and the volume figure still says little about depth." % WASH_VOLUME_RATIO,
    "OTHER QUOTE": "The other coin in the pool is not USDC, USDT or SOL, so a sale returns that coin and needs a second swap. Shown for reference; not counted for the best pair.",
    "OUT OF LINE": "Its price differs from the liquidity-weighted median price of this token's pools by more than %g%%." % OUT_OF_LINE_PCT,
    "FAR OFF PRICE": "Its price is more than %g%% from the median, so it is left out of the best-pair choice." % FAR_OFF_PCT,
}


def where_failed(e):
    """'TypeError at pairs.py:481 in verify_composition': the exception's type and where it was raised, never its message (which could echo a URL)."""
    tb, last = e.__traceback__, None
    while tb is not None:
        last, tb = tb, tb.tb_next
    if last is None:
        return type(e).__name__
    return "%s at %s:%d in %s" % (type(e).__name__, os.path.basename(last.tb_frame.f_code.co_filename), last.tb_lineno, last.tb_frame.f_code.co_name)


def _f(x):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- the maths (the page runs a JS twin: pairmath.js)
def slippage(trade_usd, side_usd, fee_pct=0.0):
    """Estimated percent lost selling `trade_usd` into ONE pool that holds `side_usd` of the token: the price move plus the pool's fee.
    After the fee the pool receives T' = T * (1 - fee); it pays out T' * R / (R + T'); the loss is 1 - payout / T. With no fee this is
    exactly T / (R + T), the loss the rest of the page reports (pvp.sell_loss). None if R is unusable."""
    if side_usd is None or side_usd < pvp.MIN_USABLE_LIQUIDITY_USD or not trade_usd or trade_usd <= 0:
        return None
    f = max(0.0, min(float(fee_pct or 0.0), 100.0)) / 100.0
    t_eff = trade_usd * (1.0 - f)
    return 100.0 * (1.0 - t_eff * side_usd / (side_usd + t_eff) / trade_usd)


def fee_known(p):
    """True when the pool's fee was read (on-chain from its pool account, or from its name) rather than assumed."""
    return str((p or {}).get("fee_src") or "").startswith("from ")


def fee_note(p):
    """The words after an estimated loss: "(fee included)" when the pool's fee was read, "(fee included: base fee, can be higher)" when it was read but
    the pool's fee moves with the market (Orca adaptive, Raydium dynamic, Meteora DLMM), "(incl. an assumed 0.25% fee)" when the default was assumed.
    Twin of pairmath.js pmFeeNote."""
    if fee_known(p):
        return "(fee included: base fee, can be higher)" if (p or {}).get("fee_kind") == "adaptive" else "(fee included)"
    f = (p or {}).get("fee_pct")
    return "(incl. an assumed %g%% fee)" % (f if isinstance(f, (int, float)) else DEFAULT_FEE_PCT)


def dex_key(dex):
    return re.sub(r"[^a-z0-9]", "", str(dex or "").lower())


def is_prop_amm(dex):
    """True for a venue where one market maker quotes its own inventory (HumidiFi, SolFi, ZeroFi, Tessera V, GoonFi, ...)."""
    return dex_key(dex) in PROP_AMM_KEYS


def impact_vs_ref(size, side, ref=None):
    """Price impact of selling `size` USD into ONE pool holding `side` USD of the token, measured against a `ref`-dollar sale into the same
    pool, fee left out: 1 - (payout(size)/size) / (payout(ref)/ref) = (size - ref) / (side + size). This is the same yardstick as Jupiter's
    vs_small_pct (the quote from Jupiter's Metis Swap API against the $100 quote from the same API: a proportional fee cancels out of both), so the two are like for like.
    Twin of pairmath.js pmImpact."""
    ref = JUP_REF_USD if ref is None else ref
    if side is None or side < 1 or size is None or size <= ref:
        return None
    return 100.0 * (size - ref) / (side + size)


def routed_gap(single_pct, routed_pct, split_pools=2):
    """True when the best single pool's price impact is well above the impact on Jupiter's route AND the route really sells the token through more
    than one pool (split_pools = distinct pools on the route's first hop). Both percents are against the $100 sale (impact_vs_ref and the quote's
    vs_small_pct); a negative routed figure counts as zero for this test only. Twin of pairmath.js pmRouted."""
    if single_pct is None or routed_pct is None or not split_pools or split_pools < 2:
        return False
    r = max(0.0, routed_pct)
    return single_pct - r >= ROUTED_GAP_PCT and single_pct >= ROUTED_RATIO * max(r, 0.01)


def pool_slip(p, size):
    return slippage(size, p["side"], p.get("fee_pct", 0.0))


FEE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*$")


def fee_of(name):
    """(fee percent, source) from a pool name that ends in its fee tier ("SOL / USDC 0.04%"), else the documented default."""
    m = FEE_RE.search(str(name or ""))
    if m and 0 <= float(m.group(1)) < 10:
        return float(m.group(1)), "from the pool's name"
    return DEFAULT_FEE_PCT, "assumed %g%%" % DEFAULT_FEE_PCT


def freshness(generated, now, stale_hours=PAIRS_STALE_HOURS, hide_days=PAIRS_HIDE_DAYS):
    """'fresh', 'stale' or 'hidden' for a pairs snapshot stamped `generated` ("YYYY-MM-DD HH:MM" UTC); twin of pairmath.js pmFresh."""
    try:
        t = datetime.strptime(str(generated), "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return "hidden"
    h = (now - t).total_seconds() / 3600
    return "hidden" if h > hide_days * 24 else "stale" if h > stale_hours else "fresh"


def band(pct):
    """(key, label) for a slippage percent. Under 1% Low, 1 to 3 Moderate, 3 to 10 High, 10 and over Very high."""
    for hi, key, label in BANDS:
        if pct < hi:
            return key, label
    return BANDS[-1][1], BANDS[-1][2]


def share_of_volume(trade_usd, vol24_usd):
    """Trade size as a percent of the pool's 24h volume; None when there was no volume."""
    return None if not vol24_usd or vol24_usd <= 0 else 100.0 * trade_usd / vol24_usd


def weighted_median(pairs):
    """Median of (value, weight) pairs, each value weighted by its weight. Lower median on an exact tie. None if empty."""
    pairs = sorted((v, w) for v, w in pairs if w and w > 0)
    if not pairs:
        return None
    half, acc = sum(w for _, w in pairs) / 2.0, 0.0
    for v, w in pairs:
        acc += w
        if acc >= half:
            return v
    return pairs[-1][0]


def deviation_pct(price, median):
    return None if not price or not median else 100.0 * (price - median) / median


def group_of(partner_mint):
    return {mainpool.USDC: "USDC", mainpool.USDT: "USDT", mainpool.SOL: "SOL"}.get(partner_mint, "Other")


def age_days(created, now):
    try:
        t = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        return max(0.0, (now - t.timestamp()) / 86400.0)
    except (TypeError, ValueError):
        return None


def side_of(p):
    """(token-side USD the slippage uses, where it came from).
    Starting point: half the pool's value (the page's constant-product model assumes a balanced pool), so pools of one token compare like with like.
    Once the pool's composition is fetched, the token's reported side is used when it is SMALLER than half (a lopsided pool is penalised, never
    favoured: a pool whose value is mostly the partner token cannot be sold into as deeply as its headline value suggests). Under 1% of the pool's
    value is the page's SUSPECT TOP POOL bar; a reported side under $1 means no usable liquidity."""
    own, tvl = p.get("own"), p["tvl"]
    if tvl < pvp.MIN_USABLE_LIQUIDITY_USD:
        return None, "no usable liquidity"
    half = tvl / 2.0
    if own is None:
        return half, "half of pool value"
    if own < half:
        return (own if own >= pvp.MIN_USABLE_LIQUIDITY_USD else None), "reported amount of this token"
    return half, "half of pool value, split checked"


def pool_record(pool, token, now, lookalikes=(), listed=None):
    """One normalised pool for `token` from a CoinGecko pool object (the tokens/{mint}/pools shape, optionally with composition)."""
    v = mainpool.pool_view(pool, token)
    a = pool["attributes"]
    base = ((pool.get("relationships", {}).get("base_token") or {}).get("data") or {}).get("id", "").split("_", 1)[-1]
    price = _f(a.get("base_token_price_usd" if base == token else "quote_token_price_usd"))
    sym = [s.strip() for s in FEE_RE.sub("", str(a.get("name") or "")).split("/")]
    partner_sym = (sym[1] if base == token else sym[0]) if len(sym) == 2 else ""
    vol = _f((a.get("volume_usd") or {}).get("h24")) or 0.0
    rec = {"address": v["address"], "name": v["name"], "dex": v["dex"], "partner_mint": v["other_mint"],
           "partner": partner_sym.split(" ")[0] or "?", "group": group_of(v["other_mint"]), "tvl": v["tvl"], "vol24": vol,
           "price": price, "created": v["created"], "age_days": age_days(v["created"], now),
           "own": v["own"] if v["has_composition"] else None, "flags": []}
    rec["fee_pct"], rec["fee_src"] = fee_of(a.get("name"))
    rec["fee_kind"], rec["fee_at"] = None, None
    rec["vol_ratio"] = (vol / v["tvl"]) if v["tvl"] > 0 else None
    rec["concentrated"] = any(h in (rec["dex"] or "").lower() for h in pvp.CONCENTRATED_HINTS)
    rec["side"], rec["side_src"] = side_of(rec)
    set_flags(rec, v, lookalikes, listed)
    return rec


def set_flags(p, view, lookalikes, listed):
    """Weak-pairing flags, reusing the page's thresholds. `view` is mainpool.pool_view's dict (for the composition test)."""
    f = []
    if p["tvl"] < THIN_POOL_USD:
        f.append("THIN POOL")
    if p["age_days"] is not None and p["age_days"] < YOUNG_DAYS:
        f.append("NEW POOL")
    if view["has_composition"] and mainpool.is_suspect(view):
        f.append("SUSPECT POOL")
    if p["partner_mint"] in set(lookalikes):
        f.append("LOOKALIKE PARTNER")
    elif p["partner_mint"] not in mainpool.CORE and listed and p["partner_mint"] not in listed:
        f.append("UNKNOWN PARTNER")
    if p["vol24"] <= 0:
        f.append("NO TRADING")
    if p["group"] == "Other":
        f.append("OTHER QUOTE")
    if p.get("vol_ratio") is not None and p["vol_ratio"] > WASH_VOLUME_RATIO and p["tvl"] >= WASH_MIN_POOL_USD:
        f.append("HIGH TURNOVER" if is_prop_amm(p.get("dex")) else "VOLUME FAR ABOVE POOL")
    p["flags"] = f


def estimate_reliable(p):
    """False when the token side cannot be trusted: the pool is paired with a token other than USDC, USDT or SOL and its composition was not
    fetched. Half of such a pool's value rests on the partner token's price, which the pool itself sets (a made-up price gives a made-up depth)."""
    return p["group"] != "Other" or p.get("own") is not None


def mark_price_lines(pools):
    """Set dev_pct / OUT OF LINE / FAR OFF PRICE on every pool; returns the reference (liquidity-weighted median) price.
    The median uses pools of at least MIN_COMPARE_TVL that carry no blocking flag. Fewer than two such pools = no comparison."""
    ref = [p for p in pools if p["price"] and p["tvl"] >= MIN_COMPARE_TVL and not any(b in p["flags"] for b in BLOCKING)]
    med = weighted_median([(p["price"], p["tvl"]) for p in ref]) if len(ref) >= 2 else None
    for p in pools:
        p["dev_pct"] = None
        p["flags"] = [x for x in p["flags"] if x not in ("OUT OF LINE", "FAR OFF PRICE")]
        if med and p["price"] and p["tvl"] >= MIN_COMPARE_TVL:
            p["dev_pct"] = deviation_pct(p["price"], med)
            if round(abs(p["dev_pct"]), 9) > OUT_OF_LINE_PCT:   # rounded so 2.0000000000000018 (float noise) is not "more than 2%"
                p["flags"].append("OUT OF LINE")
            if round(abs(p["dev_pct"]), 9) > FAR_OFF_PCT:
                p["flags"].append("FAR OFF PRICE")
    return med


def eligible(p):
    return p["side"] is not None and not any(b in p["flags"] for b in BLOCKING) and "FAR OFF PRICE" not in p["flags"]


def best_pool(pools, size):
    """The eligible pool with the lowest slippage at `size` (ties: more TVL), or None."""
    cands = [(pool_slip(p, size), -p["tvl"], p) for p in pools if eligible(p)]
    cands = [c for c in cands if c[0] is not None]
    return min(cands, key=lambda c: (c[0], c[1]))[2] if cands else None


def best_reason(pools, best, size):
    """A plain sentence on why `best` wins at `size`, comparing it with the best pool of every other quote group."""
    if best is None:
        return "No pool qualified (every pool is flagged or has no usable liquidity)."
    s = pool_slip(best, size)
    others = {}
    for p in pools:
        if p is not best and eligible(p) and p["group"] != best["group"]:
            x = pool_slip(p, size)
            if x is not None and (p["group"] not in others or x < others[p["group"]]):
                others[p["group"]] = x
    txt = "%s pool on %s: about %.2f%% lost %s if sold into this one pool at $%s" % (best["group"] if best["group"] != "Other" else best["partner"], best["dex"] or "its DEX", s, fee_note(best), "{:,}".format(size))
    if others:
        g, x = min(others.items(), key=lambda kv: kv[1])
        txt += "; the best %s pool would lose about %.2f%%" % (g, x)
    return txt + "."


def analyse_token(meta, pool_objs, now, lookalikes=(), listed=None):
    """meta: {address, symbol, name, price_usd, volume_24h_usd}; pool_objs: CoinGecko pool objects. -> the token's payload dict."""
    pools = [pool_record(o, meta["address"], now, lookalikes, listed) for o in pool_objs]
    pools = [p for p in pools if p["address"] and (p["tvl"] >= MIN_LISTED_TVL or p["vol24"] >= MIN_LISTED_TVL)]
    return finish_token(meta, pools)


def finish_token(meta, pools):
    med = mark_price_lines(pools)
    pools.sort(key=lambda p: (-(p["tvl"]), p["address"]))
    hidden = max(0, len(pools) - MAX_POOLS_SHOWN)
    best = {}
    for s in SIZES:
        b = best_pool(pools, s)
        best[str(s)] = {"address": b["address"] if b else None, "group": b["group"] if b else None,
                        "partner": b["partner"] if b else None, "dex": b["dex"] if b else None,
                        "slippage_pct": pool_slip(b, s) if b else None, "reason": best_reason(pools, b, s)}
    groups = {}
    for p in pools:
        if eligible(p):
            x = pool_slip(p, DEFAULT_SIZE)
            if x is not None and (p["group"] not in groups or x < groups[p["group"]]["pct"]):
                groups[p["group"]] = {"pct": x, "partner": p["partner"], "dex": p["dex"], "address": p["address"]}
    for p in pools:
        p["eligible"] = eligible(p)
        p["reliable"] = estimate_reliable(p)
        p["slip"] = {str(s): (pool_slip(p, s) if p["reliable"] else None) for s in SIZES}
    vw = None
    top = max(pools, key=lambda x: x["vol24"], default=None)
    if top is not None and ("VOLUME FAR ABOVE POOL" in top["flags"] or "HIGH TURNOVER" in top["flags"]):
        vw = {"address": top["address"], "name": top["name"], "dex": top["dex"], "volume": top["vol24"], "pool_value": top["tvl"], "ratio": top["vol_ratio"],
              "kind": "turnover" if "HIGH TURNOVER" in top["flags"] else "wash"}
    return {"volume_warning": vw, "same_ticker_hidden": meta.get("same_ticker_hidden") or [], "address": meta["address"], "symbol": meta.get("symbol"), "name": meta.get("name"), "price_usd": meta.get("price_usd"),
            "volume_24h_usd": meta.get("volume_24h_usd"), "median_price": med, "pools": pools[:MAX_POOLS_SHOWN], "pools_hidden": hidden,
            "best": best, "group_best_10k": groups,
            "out_of_line": [p["address"] for p in pools if "OUT OF LINE" in p["flags"]], "jupiter": None}


def refinish(t):
    """Recompute a token's best pools, groups and warning after its pools changed (a fee, a composition). Keeps the hidden-pool count."""
    hidden = t["pools_hidden"]
    t.update(finish_token({k: t.get(k) for k in ("address", "symbol", "name", "price_usd", "volume_24h_usd", "same_ticker_hidden")}, t["pools"]))
    t["pools_hidden"] = hidden


def has_eligible_pool(t):
    return any(p["eligible"] for p in t["pools"])


# ---------------------------------------------------------------- real pool fees (poolfees.py)
def prior_fees(prior):
    """{pool address: fee record} from a previous pairs snapshot (the fees kept on its pools), for reuse; {} when there is none."""
    out = {}
    for t in (prior or {}).get("tokens") or []:
        for p in t.get("pools") or []:
            if p.get("address") and p.get("fee_at"):
                out[p["address"]] = {k: p.get(k) for k in ("fee_pct", "fee_src", "fee_kind", "fee_at")}
    return out


def attach_fees(out, prior=None, now=None, rpc=None, sleep=time.sleep, max_calls=poolfees.FEE_MAX_CALLS, log=print, rpc_url=None):
    """Read each listed pool's real fee on-chain (poolfees.py: Solana RPC getMultipleAccounts), put it on the pool and redo every token's choice
    with it. A pool whose account cannot be read or checked keeps the fee in its name or the documented assumption. Returns the coverage dict kept
    in the payload. Never raises."""
    try:
        wanted = {p["address"]: p.get("dex") for t in out for p in t["pools"] if p.get("address")}
        fees, st = poolfees.fetch_fees(wanted, prior_fees(prior), now, rpc, sleep, max_calls, log, rpc_url=rpc_url)
    except Exception as e:  # noqa: BLE001 - optional piece
        fees, st = {}, {"calls": 0, "error": type(e).__name__}
    for t in out:
        for p in t["pools"]:
            f = fees.get(p["address"])
            if f:
                p["fee_pct"], p["fee_src"], p["fee_kind"], p["fee_at"] = f["fee_pct"], f["fee_src"], f["fee_kind"], f["fee_at"]
                if f.get("fee_older"):
                    p["fee_older"] = True          # an older on-chain reading reused after this run could not read the pool; the page shows its date
                else:
                    p.pop("fee_older", None)
        refinish(t)
    return fee_coverage(out, st)


def fee_coverage(out, st=None):
    """How many of the listed pool rows have a fee read on-chain, read from their name, or assumed; plus the Solana RPC call count (never CoinGecko's)."""
    rows = [p for t in out for p in t["pools"]]
    chain = [p for p in rows if str(p.get("fee_src") or "") in poolfees.SRC_CHAIN.values()]
    name = [p for p in rows if str(p.get("fee_src") or "").startswith("from the pool")]
    by = {}
    for p in chain:
        k = next((n for n, v in poolfees.SRC_CHAIN.items() if v == p["fee_src"]), "?")
        by[k] = by.get(k, 0) + 1
    st = st or {}
    return {"rows": len(rows), "from_chain": len(chain), "from_name": len(name), "assumed": len(rows) - len(chain) - len(name),
            "adaptive": sum(1 for p in rows if p.get("fee_kind") == "adaptive"), "by_source": by, "calls": st.get("calls", 0),
            "via": "Solana RPC getMultipleAccounts (public on-chain data; not CoinGecko calls)", "error": st.get("error"),
            "sources": {k: {x: v.get(x) for x in ("asked", "found", "cached", "stale", "rejected", "error")} for k, v in st.items() if isinstance(v, dict)}}


# ---------------------------------------------------------------- picking tokens
def pick_tokens(rows, looks, top=TOP_TOKENS, extra=0):
    """The `top` (plus `extra` backfill candidates) tokens by 24h volume, skipping lookalikes and rows with no usable liquidity, same-asset pools or a bonding curve;
    wrapped SOL is always included. One token per ticker: when several mints share a ticker (STRN, ACR) only one is kept, chosen by the real
    SOL / USDC / USDT mint first, then the most money in its main pool, then volume; the others are listed on the kept token in
    `same_ticker_hidden` so the page can say so and show the mints."""
    lk = {x["address"] for x in looks}
    bad = ("NO USABLE LIQUIDITY", "SAME-ASSET POOL", "BONDING CURVE")
    ok = [r for r in rows if r["address"] not in lk and not any(b in (r.get("flags") or "") for b in bad) and (r.get("volume_24h_usd") or 0) > 0]

    def rank(r):
        return (r["address"] in mainpool.CORE, r.get("main_pool_tvl_usd") or 0, r.get("volume_24h_usd") or 0)
    groups = {}
    for r in ok:
        groups.setdefault(str(r.get("symbol") or r["address"]).strip().upper(), []).append(r)
    kept, hidden = [], {}
    for sym, g in groups.items():
        g.sort(key=rank, reverse=True)
        kept.append(g[0])
        hidden[g[0]["address"]] = [{"address": x["address"], "volume_24h_usd": x.get("volume_24h_usd"), "pool_value_usd": x.get("main_pool_tvl_usd")} for x in g[1:]]
    kept.sort(key=lambda r: -(r.get("volume_24h_usd") or 0))
    n = top + max(0, extra)
    out = kept[:n]
    if not any(r["address"] == mainpool.SOL for r in out):
        sol = [r for r in kept if r["address"] == mainpool.SOL]
        if sol:
            out = out[:n - 1] + sol
    return [{"address": r["address"], "symbol": r.get("symbol"), "name": r.get("name"), "price_usd": r.get("price_usd"),
             "volume_24h_usd": r.get("volume_24h_usd"), "same_ticker_hidden": hidden.get(r["address"], [])} for r in out]


# ---------------------------------------------------------------- CoinGecko fetch (own cap) and composition check
def fetch_pools(api, mint):
    """One call: the token's pools by 24h volume (up to 20). Raises on failure."""
    d = api.get("/onchain/networks/%s/tokens/%s/pools" % (mainpool.NETWORK, mint), {"page": "1", "sort": "h24_volume_usd_desc"})
    return d.get("data") or []


def verify_composition(api, token_pools, now, lookalikes, listed, calls_left):
    """Fetch the composition (include_composition=true, 30 pools per pools/multi call) of the pools that decide the answer: the best pool at each
    size, the best VERIFY_PER_TOKEN at DEFAULT_SIZE and any out-of-line pool. After each call a pool found suspect drops out and the next best may
    change, so it repeats (at most min(VERIFY_CALLS, calls_left) calls) until every winner is checked. Updates the token dicts; returns calls used.
    A failed call keeps the half-of-pool-value figures."""
    used, done = 0, set()
    while used < min(VERIFY_CALLS, calls_left):
        want, owner = [], {}
        for t in token_pools:
            picks = [best_pool(t["pools"], s) for s in SIZES]
            cand = [p for p in t["pools"] if p["side"] is not None and not any(b in p["flags"] for b in BLOCKING)]
            # pool_slip is None for a pool whose half-value side is under $1 (a TVL of $1-$2 with some volume): those sort last, not crash the run
            cand.sort(key=lambda p: (pool_slip(p, DEFAULT_SIZE) is None, pool_slip(p, DEFAULT_SIZE) or 0.0))
            picks += cand[:VERIFY_PER_TOKEN] + [p for p in t["pools"] if "OUT OF LINE" in p["flags"]]
            for p in picks:
                if p and p["address"] not in done and p["address"] not in owner:
                    owner[p["address"]] = (t, p)
                    want.append(p["address"])
        if not want:
            break
        batch = want[:VERIFY_BATCH]
        used += 1
        try:
            d = api.get("/onchain/networks/%s/pools/multi/%s" % (mainpool.NETWORK, ",".join(batch)), {"include_composition": "true"})
            got = {(o.get("attributes") or {}).get("address"): o for o in d.get("data") or []}
        except Exception:  # noqa: BLE001 - keep the assumed figures
            break
        for ad in batch:
            done.add(ad)
            o = got.get(ad)
            if o is None:
                continue
            t, p = owner[ad]
            v = mainpool.pool_view(o, t["address"])
            if v["has_composition"]:
                p["own"] = v["own"]
                p["side"], p["side_src"] = side_of(p)
                set_flags(p, v, lookalikes, listed)
        for t in token_pools:
            refinish(t)
    return used


# ---------------------------------------------------------------- quote from Jupiter's Metis Swap API (optional)
def jup_quote_for(token_meta, decimals, size, cache, fetch=outside.http_get_json, sleep=time.sleep, bud=None, quote_prices=None):
    """A quote from Jupiter's Metis Swap API for selling `size` USD of the token into USDC (USDT when the token is USDC). Returns a dict or None."""
    price = _f(token_meta.get("price_usd"))
    if not price or price <= 0 or decimals is None:
        return None
    mint = token_meta["address"]
    out_mint = mainpool.USDT if mint == mainpool.USDC else mainpool.USDC
    if mint == out_mint:
        return None
    raw = int(size / price * 10 ** int(decimals))
    if raw <= 0:
        return None
    url = "%s?inputMint=%s&outputMint=%s&amount=%d&slippageBps=%d" % (JUP_QUOTE, mint, out_mint, raw, JUP_SLIPPAGE_BPS)
    key = "%s|%d" % (mint, size)
    body, _ = cache.read(key, None if cache.offline else JUP_QUOTE_TTL_S)
    if body is None:
        if cache.offline or bud is None or not bud.spend():
            return None
        try:
            body = fetch(url)
            if not isinstance(body, dict) or "outAmount" not in body:
                raise ValueError("unexpected answer")
            cache.write(key, body)
        except Exception:  # noqa: BLE001 - optional piece
            body, _ = cache.read(key, 86400)
            if body is None:
                return None
    qp = _f((quote_prices or {}).get(out_mint)) or 1.0      # CoinGecko's price for USDC / USDT (about 1), so a 0.3% USDT discount is not read as a gain
    out = int(body["outAmount"]) / 1e6 * qp                 # USDC and USDT have 6 decimals
    labels, pools, first = [], set(), set()
    for leg in body.get("routePlan") or []:
        si = leg.get("swapInfo") or {}
        lb = si.get("label")
        if lb and lb not in labels:
            labels.append(lb)
        amm = si.get("ammKey") or lb
        if amm:
            pools.add(amm)
            if si.get("inputMint") in (None, mint):      # a leg that sells the token itself (an older answer without inputMint counts too)
                first.add(amm)
    loss = 100.0 * (size - out) / size
    if loss > JUP_UNUSABLE_LOSS_PCT:      # CoinGecko's price and Jupiter's route disagree wildly: do not present a number
        return {"unusable": True, "out_usd": out, "loss_pct": None, "legs": 0, "venues": [], "quote_asset": "USDT" if out_mint == mainpool.USDT else "USDC"}
    return {"out_usd": out, "loss_pct": loss, "legs": len(body.get("routePlan") or []), "venues": labels[:4],
            "route_pools": len(pools), "split_pools": len(first),
            "impact_pct": _f(body.get("priceImpactPct")) and 100.0 * _f(body.get("priceImpactPct")), "quote_asset": "USDT" if out_mint == mainpool.USDT else "USDC"}


def add_jupiter(tokens_out, decimals, cache, fetch=outside.http_get_json, sleep=time.sleep, max_quotes=JUP_MAX_QUOTES, sizes=(1000, 10000), quote_prices=None):
    """Attach a quote from Jupiter's Metis Swap API per size to every token, compared with the $100 quote from the same API for the same token:
    vs_small_pct = how much less per dollar the big route returns than the small one (price impact of the route; fees are in both).
    Returns a status dict. Stops after 3 failures in a row."""
    bud, fails, st = outside.Budget(max_quotes, JUP_QUOTE_GAP_S, sleep), 0, {"ok": False, "quotes": 0, "calls": 0, "error": None}
    for t in tokens_out:
        res = {}
        if fails < 3:
            before = bud.calls
            ref = jup_quote_for(t, decimals.get(t["address"]), JUP_REF_USD, cache, fetch, sleep, bud, quote_prices)
            if ref is None and bud.calls > before:
                fails += 1
            elif ref is not None:
                fails = 0
            if ref is not None and ref.get("unusable"):
                res = {"unusable": True}
            elif ref is not None:
                for s in sizes:
                    before = bud.calls
                    q = jup_quote_for(t, decimals.get(t["address"]), s, cache, fetch, sleep, bud, quote_prices)
                    if q is None:
                        if bud.calls > before:
                            fails += 1
                        continue
                    if q.get("unusable"):
                        continue
                    q["small_out_usd"] = ref["out_usd"]
                    per_big, per_small = q["out_usd"] / s, ref["out_usd"] / JUP_REF_USD
                    q["vs_small_pct"] = 100.0 * (1.0 - per_big / per_small) if per_small > 0 else None
                    res[str(s)] = q
                    st["quotes"] += 1
        t["jupiter"] = res or None
    st.update(calls=bud.calls, ok=st["quotes"] > 0, error=None if st["quotes"] else "no quotes")
    return st


# ---------------------------------------------------------------- the run
def skip_reason(t):
    """Why a token has no eligible pool, in a few words (the flags that kept its pools out, or no usable liquidity)."""
    pools = t.get("pools") or []
    if not pools:
        return "no pool above the dust bar"
    why = sorted({b.lower() for p in pools for b in p["flags"] if b in BLOCKING})
    if any(p["side"] is None for p in pools):
        why.append("no usable liquidity")
    return ", ".join(why) or "no pool qualifies"


def run(api, rows, looks, tokens_by_mint, listed=None, top=TOP_TOKENS, jupiter=True, cache_dir=None, fetch=outside.http_get_json,
        sleep=time.sleep, now=None, log=print, fees=True, fee_fetch=None, prior=None, backfill=True, rpc_url=None):
    """-> the payload["pairs"] dict, or None when nothing could be fetched. Never raises.
    Tokens come in 24h-volume order; one with no eligible pool is left out (listed under "skipped") and the next token takes its place, while the
    CoinGecko calls last (the cap minus VERIFY_RESERVE for the pool lists; the rest checks compositions). `prior` is the previous snapshot: the fees
    it holds are reused while fresh. `fees=False` skips the on-chain fee reads (every fee is then the one in the name or the assumption). `rpc_url` is the
    Solana RPC for the fee reads (pvp.py --rpc); `fee_fetch` replaces it with an rpc(method, params) callable in tests."""
    now = time.time() if now is None else now
    picks = pick_tokens(rows, looks, top, BACKFILL_EXTRA if backfill else 0)
    lookalikes = [x["address"] for x in looks]
    out, failed, skipped, start = [], [], [], api.calls_this_run
    not_asked = 0                       # candidates never asked for (the run stopped asking): part of `failed`, counted apart for the page
    in_a_row, stopped = 0, None
    hits0 = getattr(api, "cache_hits", 0)
    real_cap = api.max_calls
    api.max_calls = max(api.calls_this_run, real_cap - VERIFY_RESERVE)      # the pool lists may not eat the calls the composition check needs
    try:
        for i, m in enumerate(picks):
            if len(out) >= top:
                break
            try:
                t = analyse_token(m, fetch_pools(api, m["address"]), now, lookalikes, listed)
            except Exception as e:  # noqa: BLE001 - one token failing (or the cap) must not stop the rest
                failed.append(m["symbol"])
                in_a_row += 1
                if "call limit" in str(e) or "monthly" in str(e):
                    stopped = "call limit"
                elif in_a_row >= POOL_LIST_BREAKER:
                    stopped = "%d failures in a row" % in_a_row
                if stopped:
                    rest = [x["symbol"] for x in picks[i + 1:] if x["symbol"] not in failed]
                    failed += rest
                    not_asked = len(rest) + (1 if stopped == "call limit" else 0)   # a call-limit refusal never reached CoinGecko
                    log("Best pair: stopped asking for pool lists (%s)." % stopped)
                    break
                continue
            in_a_row = 0
            if backfill and not has_eligible_pool(t) and m["address"] != mainpool.SOL:
                skipped.append({"address": m["address"], "symbol": m.get("symbol"), "volume_24h_usd": m.get("volume_24h_usd"), "reason": skip_reason(t)})
                continue
            out.append(t)
    finally:
        api.max_calls = real_cap
    lists = len(out) + len(skipped)
    if not out:
        log("Best pair: no pool lists could be fetched; the tab is left out of this run.")
        return None
    try:
        fee_cov = attach_fees(out, prior, now, fee_fetch, sleep, log=log, rpc_url=rpc_url) if fees else None
    except Exception as e:  # noqa: BLE001 - optional: every fee is then the one in the pool's name or the assumption
        log("Best pair: the pool fee step failed (%s); fees from the pool names or the assumption are used." % where_failed(e))
        fee_cov = None
    try:
        used = verify_composition(api, out, now, lookalikes, listed, max(0, api.max_calls - api.calls_this_run))
    except Exception as e:  # noqa: BLE001 - optional: the half-of-pool-value figures stay (marked as such on the page)
        log("Best pair: the composition check failed (%s); the half-of-pool-value figures are kept." % where_failed(e))
        used = 0
    dec = {}
    for m in picks:
        try:
            dec[m["address"]] = int(((tokens_by_mint.get(m["address"]) or {}).get("attributes") or {}).get("decimals"))
        except (TypeError, ValueError):
            pass
    jst = {"ok": False, "quotes": 0, "calls": 0, "error": "not requested"}
    if jupiter and cache_dir:
        try:
            qp = {r["address"]: r.get("price_usd") for r in rows if r["address"] in (mainpool.USDC, mainpool.USDT)}
            jst = add_jupiter(out, dec, outside.Cache(cache_dir), fetch, sleep, quote_prices=qp)
        except Exception as e:  # noqa: BLE001
            jst = {"ok": False, "quotes": 0, "calls": 0, "error": type(e).__name__}
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M")
    cached = getattr(api, "cache_hits", 0) - hits0
    log("Best pair: %d tokens (%d left out for lack of an eligible pool), %d CoinGecko calls made (%d pool lists + %d composition checks asked for; %d answered from the cache), pool fee Solana RPC calls: %d, Jupiter quotes: %d%s" % (
        len(out), len(skipped), api.calls_this_run - start, lists, used, cached, (fee_cov or {}).get("calls", 0), jst["quotes"], "; not fetched: " + ", ".join(failed) if failed else ""))
    return {"generated": stamp, "sizes": list(SIZES), "default_size": DEFAULT_SIZE, "jupiter_ref_usd": JUP_REF_USD, "out_of_line_pct": OUT_OF_LINE_PCT, "far_off_pct": FAR_OFF_PCT,
            "flag_help": FLAG_HELP, "stale_hours": PAIRS_STALE_HOURS, "hide_days": PAIRS_HIDE_DAYS, "default_fee_pct": DEFAULT_FEE_PCT, "wash_ratio": WASH_VOLUME_RATIO,
            "routed_gap_pct": ROUTED_GAP_PCT, "routed_ratio": ROUTED_RATIO,
            "bands": [[b[0] if b[0] != float("inf") else None, b[1], b[2]] for b in BANDS], "tokens": out, "skipped": skipped, "not_fetched": failed, "fees": fee_cov,
            "target": top, "complete": len(out) >= top, "stopped": stopped, "not_asked": not_asked,
            "calls": {"coingecko": api.calls_this_run - start, "pool_lists": lists, "verification": used, "from_cache": cached, "pool_fees": (fee_cov or {}).get("calls", 0), "jupiter": jst.get("calls", 0)},
            "jupiter": jst}
