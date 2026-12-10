"""Real pool fees for the Best pair tab. INFORMATION ONLY: nothing here touches a score.

Until now the tab assumed a 0.25% pool fee unless the pool's name carried a fee tier. Three DEXs publish each pool's fee through a keyless public API,
and together they cover most of the pools the tab lists, so the fee is read from the DEX itself:

  * Orca        GET https://api.orca.so/v2/solana/pools?addresses=a,b,c        `feeRate` in hundredths of a basis point (400 = 0.04%);
                                                                              `adaptiveFeeEnabled` = the fee moves with volatility
  * Raydium v3  GET https://api-v3.raydium.io/pools/info/ids?ids=a,b,c         `feeRate` as a fraction (0.0025 = 0.25%; for CPMM pools it already
                                                                              includes the creator fee); `hasDynamicFee` = dynamic fee
  * Meteora     GET https://dlmm.datapi.meteora.ag/pools?filter_by=pool_address=a || pool_address=b   `pool_config.base_fee_pct` in percent;
                DLMM                                                          DLMM adds a variable fee on top when the market is volatile
                                                                              (`dynamic_fee_pct` is that variable part), so every DLMM fee is a base fee

All three need no key and no sign-up (terms and rate limits are written up in OUTSIDE-LISTS.md). Every call is batched, capped (FEE_MAX_CALLS per
run), spaced, and times out after FEE_TIMEOUT_S; a failed source only leaves its pools on the documented assumption (the page then says "assumed").
Fees are kept on each pool in the pairs snapshot and reused for FEE_TTL_S, so a repeat run asks for nothing it already knows.
"""
import calendar
import time

import outside

ORCA_URL = "https://api.orca.so/v2/solana/pools"
RAYDIUM_URL = "https://api-v3.raydium.io/pools/info/ids"
METEORA_URL = "https://dlmm.datapi.meteora.ag/pools"

# GeckoTerminal dex id -> which API knows the pool. Anything else keeps the fee in its name or the assumed default.
# "meteora-dlmm-pro" and "meteora-damm-v2" are other Meteora products that the DLMM data API does not serve, so they are not asked for.
DEX_SOURCE = {"orca": "orca", "raydium": "raydium", "raydium-clmm": "raydium", "raydium-cp": "raydium", "raydium-cpmm": "raydium", "meteora": "meteora"}
SOURCE_NAMES = {"orca": "Orca", "raydium": "Raydium", "meteora": "Meteora DLMM"}
SRC_API = {"orca": "from Orca's public API", "raydium": "from Raydium's public API", "meteora": "from Meteora's public API"}
BATCH = {"orca": 30, "raydium": 50, "meteora": 20}      # pools per request (the longest URL stays under 2,100 characters)
FEE_MAX_CALLS = 12             # per run, all sources together (the usual run needs about 6)
FEE_TIMEOUT_S = 15
FEE_GAP_S = 0.5                # between calls to the same host
FEE_TTL_S = 7 * 86400          # a fee read from an API is reused from the snapshot for this long
FEE_STALE_OK_S = 30 * 86400    # a failed call may fall back to a fee read up to this long ago
MAX_FEE_PCT = 10.0             # an API figure at or above this is treated as unusable (same bound as a fee read from a pool name)


def _num(x):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _ok(pct):
    return pct is not None and 0 <= pct < MAX_FEE_PCT


def parse_orca(o):
    """{fee_pct, kind} from one Orca whirlpool object, or None. `feeRate` is the static (base) fee in hundredths of a basis point; when the pool has
    adaptive fees on, the fee a trade pays is that base plus a volatility part, so the figure is a base fee."""
    if not isinstance(o, dict):
        return None
    r = _num(o.get("feeRate"))
    pct = None if r is None else r / 10000.0
    if not _ok(pct):
        return None
    return {"fee_pct": round(pct, 6), "kind": "adaptive" if o.get("adaptiveFeeEnabled") is True else "fixed"}


def parse_raydium(o):
    """{fee_pct, kind} from one Raydium v3 pool object, or None. `feeRate` is the fee a trader pays, as a fraction."""
    if not isinstance(o, dict):
        return None
    r = _num(o.get("feeRate"))
    pct = None if r is None else r * 100.0
    if not _ok(pct):
        return None
    return {"fee_pct": round(pct, 6), "kind": "adaptive" if o.get("hasDynamicFee") is True else "fixed"}


def parse_meteora(o):
    """{fee_pct, kind} from one Meteora DLMM pool object, or None. `pool_config.base_fee_pct` is the base fee in percent. The API cannot say whether a
    quiet pool has its variable fee switched off, and the protocol adds one when the market moves, so every DLMM fee is shown as a base fee."""
    if not isinstance(o, dict):
        return None
    pct = _num((o.get("pool_config") or {}).get("base_fee_pct"))
    if not _ok(pct):
        return None
    return {"fee_pct": round(pct, 6), "kind": "adaptive"}


def _orca_url(addrs):
    return "%s?addresses=%s&size=%d" % (ORCA_URL, ",".join(addrs), len(addrs))


def _raydium_url(addrs):
    return "%s?ids=%s" % (RAYDIUM_URL, ",".join(addrs))


def _meteora_url(addrs):
    from urllib.parse import quote
    return "%s?page_size=%d&filter_by=%s" % (METEORA_URL, len(addrs), quote(" || ".join("pool_address=%s" % a for a in addrs)))


def _orca_items(body):
    return [x for x in (body.get("data") if isinstance(body, dict) else None) or [] if isinstance(x, dict)]


def _raydium_items(body):
    if not isinstance(body, dict) or body.get("success") is not True:
        raise ValueError("unexpected answer")
    return [x for x in body.get("data") or [] if isinstance(x, dict)]


def _meteora_items(body):
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise ValueError("unexpected answer")
    return [x for x in body["data"] if isinstance(x, dict)]


_SRC = {"orca": (_orca_url, _orca_items, parse_orca, "address"),
        "raydium": (_raydium_url, _raydium_items, parse_raydium, "id"),
        "meteora": (_meteora_url, _meteora_items, parse_meteora, "address")}


def reusable(rec, now, max_age):
    """A fee record kept on a pool in an earlier snapshot ({fee_pct, fee_src, fee_kind, fee_at}) that came from an API and is at most `max_age` old."""
    if not isinstance(rec, dict) or not str(rec.get("fee_src") or "") in SRC_API.values():
        return False
    pct = _num(rec.get("fee_pct"))
    try:
        age = now - calendar.timegm(time.strptime(str(rec.get("fee_at")), "%Y-%m-%d"))      # since midnight UTC of the day it was read
    except (TypeError, ValueError, OverflowError):
        return False
    return _ok(pct) and 0 <= age <= max_age


def fetch_fees(wanted, prior=None, now=None, fetch=None, sleep=time.sleep, max_calls=FEE_MAX_CALLS, log=print):
    """wanted: {pool address: dex id}. prior: {pool address: fee record from the previous snapshot}.
    -> (fees, status). fees: {address: {fee_pct, fee_src, fee_kind, fee_at}} for every pool whose fee is now known from an API (read now, or reused
    from `prior` while it is fresh, or reused stale when the call failed). status: per source {asked, found, calls, cached, stale, error}, plus
    "calls" in total. Never raises."""
    now = time.time() if now is None else now
    fetch = fetch or (lambda url: outside.http_get_json(url, timeout=FEE_TIMEOUT_S))
    stamp = time.strftime("%Y-%m-%d", time.gmtime(now))
    prior = prior or {}
    fees, st = {}, {"calls": 0}
    bud = outside.Budget(max_calls, FEE_GAP_S, sleep)
    by_src = {}
    for addr, dex in wanted.items():
        s = DEX_SOURCE.get(dex)
        if s:
            by_src.setdefault(s, []).append(addr)
    for s in ("orca", "raydium", "meteora"):
        addrs = by_src.get(s, [])
        info = {"asked": len(addrs), "found": 0, "calls": 0, "cached": 0, "stale": 0, "error": None}
        st[s] = info
        todo = []
        for a in addrs:
            rec = prior.get(a)
            if reusable(rec, now, FEE_TTL_S):
                fees[a] = {"fee_pct": float(rec["fee_pct"]), "fee_src": rec["fee_src"], "fee_kind": rec.get("fee_kind") or "fixed", "fee_at": rec["fee_at"]}
                info["cached"] += 1
            else:
                todo.append(a)
        url_of, items_of, parse, key = _SRC[s]
        n = BATCH[s]
        for i in range(0, len(todo), n):
            chunk = todo[i:i + n]
            if not bud.spend():
                info["error"] = "call cap reached"
                break
            info["calls"] += 1
            st["calls"] += 1
            try:
                body = fetch(url_of(chunk))
                got = {x.get(key): x for x in items_of(body)}
            except Exception as e:  # noqa: BLE001 - this source's pools stay on the assumption
                info["error"] = type(e).__name__ + (" %s" % getattr(e, "code", "") if getattr(e, "code", None) else "")
                break      # one failure ends this source for the run (a 429 must not be followed by more requests)
            for a in chunk:
                r = parse(got.get(a))
                if r:
                    fees[a] = {"fee_pct": r["fee_pct"], "fee_src": SRC_API[s], "fee_kind": r["kind"], "fee_at": stamp}
                    info["found"] += 1
        for a in todo:       # a pool still unknown: an older fee read from the same API beats the assumption
            rec = prior.get(a)
            if a not in fees and reusable(rec, now, FEE_STALE_OK_S):
                fees[a] = {"fee_pct": float(rec["fee_pct"]), "fee_src": rec["fee_src"], "fee_kind": rec.get("fee_kind") or "fixed", "fee_at": rec["fee_at"]}
                info["stale"] += 1
        log("Pool fees (%s): %d asked, %d read now, %d reused, %d older, %d calls%s" % (
            SOURCE_NAMES[s], info["asked"], info["found"], info["cached"], info["stale"], info["calls"], "; " + info["error"] if info["error"] else ""))
    return fees, st

