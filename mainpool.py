"""Which pool is a token's "main pool"? By real liquidity, not by CoinGecko's TVL ranking.

CoinGecko's `top_pools` is ranked by reported pool TVL, and anyone can seed a pool with a worthless token and a huge made-up price.
That is how SOL's top pool became a MONERO/SOL pool with $1.89B TVL but only $179k of SOL. This module re-checks the main pool ONLY
when the existing SUSPECT TOP POOL test fires (the token's own side is under 1% of the pool's TVL).

The rule (the same one the page methodology describes):
* Real liquidity of a pool = USD on the sides whose price we do not have to take from the pool itself: the token's own side only when
  the token is wrapped SOL, USDC or USDT, plus the other side only when it is wrapped SOL, USDC or USDT.
* The pool with the most real liquidity wins, but it replaces CoinGecko's pool only if it holds at least $10,000 of it, at least 2x what
  CoinGecko's pool holds, and is not itself a suspect pool.
* For any other token, if the winner holds under 25% of all the real liquidity seen, the liquidity is fragmented and we keep CoinGecko's pool.
* If a lookup fails, CoinGecko's pool is kept and the row says so (`main_pool_source = lookup_failed`). A failed lookup never stops a run.

Cost: 3 CoinGecko calls per checked token (pools sorted by volume, pools unsorted, pools/multi with composition), at most
MAX_LOOKUPS tokens per run: wrapped SOL, USDC and USDT first (their order is fixed), then the rest by valuation. All three endpoints work on the Demo key.
"""
NETWORK = "solana"
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CORE_PRIORITY = (SOL, USDC, USDT)  # lookup slots go to these first, in this order
CORE = set(CORE_PRIORITY)          # assets whose USD price cannot be set by whoever seeds a pool

TRIGGER_SUSPECT_FRAC = 0.01        # same bar as the SUSPECT TOP POOL flag in pvp.py
MIN_TRUSTED_USD = 10_000           # a winner must hold at least this much real liquidity
OVERRIDE_FACTOR = 2.0              # ... and at least this multiple of CoinGecko's pool
FRAGMENTED_BELOW = 0.25            # winner under this share of all real liquidity seen -> fragmented, keep CoinGecko's pool
MAX_LOOKUPS = 3                    # tokens re-checked per run (3 calls each), so at most 9 lookup calls
CALL_RESERVE = 20                  # calls kept back for everything that runs after the lookups (lookalike search, trust signals, wallets)
CORE_RESERVE = 12                  # SOL, USDC and USDT may dip into the reserve: after their lookups 12 calls stay back (12 Dec 2026: USDT's check was skipped at 19 calls used)
CALLS_PER_LOOKUP = 3

# sources written to each row
SRC_TOP, SRC_REAL, SRC_FAILED, SRC_FRAGMENTED = "coingecko_top", "real_liquidity", "lookup_failed", "fragmented_kept"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _mint(rel, key):
    return ((rel.get(key) or {}).get("data") or {}).get("id", "").split("_", 1)[-1]


def pool_view(pool, token):
    """Flatten a pool object (CoinGecko `data` / `included` item fetched with include_composition=true)."""
    a, r = pool["attributes"], pool.get("relationships", {})
    base, quote = _mint(r, "base_token"), _mint(r, "quote_token")
    is_base = base == token
    own = _f(a.get("base_token_liquidity_usd" if is_base else "quote_token_liquidity_usd"))
    oth = _f(a.get("quote_token_liquidity_usd" if is_base else "base_token_liquidity_usd"))
    return {"address": a.get("address"), "name": a.get("name"), "dex": ((r.get("dex") or {}).get("data") or {}).get("id", ""),
            "tvl": _f(a.get("reserve_in_usd")), "own": own, "other": oth, "other_mint": quote if is_base else base,
            "created": a.get("pool_created_at"),
            "has_composition": a.get("base_token_liquidity_usd") is not None and a.get("quote_token_liquidity_usd") is not None}


def trusted_usd(v, token):
    """USD in the pool that does not rely on the pool's own price for its own token."""
    t = 0.0
    if token in CORE:
        t += v["own"]
    if v["other_mint"] in CORE:
        t += v["other"]
    return t


def is_suspect(v):
    """Token side under 1% of TVL (strict: a pool that reports 0 on the token side is suspect)."""
    return v["tvl"] > 0 and v["own"] < TRIGGER_SUSPECT_FRAC * v["tvl"]


def triggers(v):
    """The SUSPECT TOP POOL test exactly as build_rows applies it: TVL and token side must both be usable (at least $1, the
    MIN_USABLE_LIQUIDITY_USD floor in pvp.py); a smaller token side is read as 'not reported' and the pool is assumed balanced."""
    return v["tvl"] >= 1.0 and v["own"] >= 1.0 and v["own"] < TRIGGER_SUSPECT_FRAC * v["tvl"]


def select_main_pool(token, current, candidates):
    """Return (chosen_view, source, info).

    current    view of CoinGecko's top_pools[0]
    candidates views of the extra pools fetched for the token (None or empty when the lookup failed)
    """
    info = {"fragmented": False, "winner_share": None}
    if current is None or not triggers(current):
        return current, SRC_TOP, info
    if not candidates:
        return current, SRC_FAILED, info
    pool = {c["address"]: c for c in candidates}
    pool[current["address"]] = current
    scored = {a: trusted_usd(v, token) for a, v in pool.items()}
    win = max(scored, key=lambda a: (scored[a], pool[a]["tvl"]))
    tot = sum(scored.values())
    info["winner_share"] = round(scored[win] / tot, 3) if tot else None
    info["fragmented"] = bool(tot) and scored[win] / tot < FRAGMENTED_BELOW
    w = pool[win]
    if (win != current["address"] and scored[win] >= MIN_TRUSTED_USD
            and scored[win] >= OVERRIDE_FACTOR * scored[current["address"]] and not is_suspect(w)):
        if info["fragmented"] and token not in CORE:
            return current, SRC_FRAGMENTED, info      # no clear main pool for an ordinary token: keep CoinGecko's, say so
        return w, SRC_REAL, info
    return current, SRC_TOP, info


def _valuation(t):
    a = t.get("attributes", {})
    for k in ("fdv_usd", "market_cap_usd"):
        v = _f(a.get(k))
        if v > 0:
            return v
    return 0.0


def _top_pool_id(t):
    ids = [p["id"] for p in (t.get("relationships", {}).get("top_pools", {}).get("data") or [])]
    return ids[0] if ids else None


def fetch_candidates(api, mint):
    """3 calls: the token's pools by 24h volume, the same list unsorted, then every pool's composition in one pools/multi call.
    Returns the pool objects (with include_composition numbers). Raises on any failure or when nothing came back."""
    base = "/onchain/networks/%s" % NETWORK
    addrs = []
    for params in ({"page": "1", "sort": "h24_volume_usd_desc"}, {"page": "1"}):
        for p in (api.get("%s/tokens/%s/pools" % (base, mint), params).get("data") or []):
            ad = (p.get("attributes") or {}).get("address")
            if ad and ad not in addrs:
                addrs.append(ad)
    if not addrs:
        raise ValueError("no pools returned")
    data = api.get("%s/pools/multi/%s" % (base, ",".join(addrs[:30])), {"include_composition": "true"}).get("data") or []
    if not data:
        raise ValueError("no pool details returned")
    return data


def apply_main_pool_overrides(api, tokens, pools, max_lookups=MAX_LOOKUPS, log=print):
    """Re-check the main pool of every token whose CoinGecko top pool is suspect. Mutates `tokens` (top_pools order) and `pools`.

    Returns {token_address: source} for every token that was looked at (triggered); other tokens are `coingecko_top`.
    Never raises: any failure keeps CoinGecko's pool and records `lookup_failed`."""
    triggered = []
    for addr, t in tokens.items():
        pid = _top_pool_id(t)
        if pid and pid in pools:
            try:
                v = pool_view(pools[pid], addr)
            except Exception:
                continue
            if v["has_composition"] and triggers(v):
                triggered.append((addr, t, pid, v))
    # Core assets first: valuation (FDV) can be faked, so it must not decide who gets a lookup slot before SOL, USDC and USDT.
    triggered.sort(key=lambda x: (CORE_PRIORITY.index(x[0]) if x[0] in CORE else len(CORE_PRIORITY), -_valuation(x[1])))
    sources = {}
    looked = 0
    for addr, t, pid, cur in triggered:
        if (t.get("attributes", {}).get("symbol") or "") and any(ord(c) > 127 for c in t["attributes"]["symbol"]):
            continue       # lookalike lettering (the lookalike cap already applies): not worth 3 calls
        if looked >= max_lookups:
            sources[addr] = SRC_FAILED
            continue
        cap = getattr(api, "max_calls", None)
        # The three core assets are the ones whose wrong main pool misleads most (USDT shown with a "fake" top pool), so they keep a smaller reserve than the rest.
        reserve = CORE_RESERVE if addr in CORE else CALL_RESERVE
        if cap is not None and cap - getattr(api, "calls_this_run", 0) < CALLS_PER_LOOKUP + reserve:
            sources[addr] = SRC_FAILED
            log("Main-pool check skipped for %s: not enough call budget left." % t["attributes"].get("symbol", addr[:6]))
            continue
        looked += 1
        try:
            objs = fetch_candidates(api, addr)
            cands = [pool_view(p, addr) for p in objs]
            chosen, src, info = select_main_pool(addr, cur, cands)
        except Exception as e:
            sources[addr] = SRC_FAILED
            log("Main-pool lookup failed for %s (%s); keeping CoinGecko's pool." % (t["attributes"].get("symbol", addr[:6]), type(e).__name__))
            continue
        sources[addr] = src
        if src == SRC_REAL:
            obj = next(p for p in objs if p["attributes"].get("address") == chosen["address"])
            new_id = obj.get("id") or "%s_%s" % (NETWORK, chosen["address"])
            pools[new_id] = obj
            data = t.setdefault("relationships", {}).setdefault("top_pools", {}).setdefault("data", [])
            data[:] = [{"id": new_id, "type": "pool"}] + [d for d in data if d.get("id") != new_id]
            log("Main pool for %s: %s %s (real liquidity $%s) replaces CoinGecko's %s." % (
                t["attributes"].get("symbol", addr[:6]), chosen["name"], chosen["dex"],
                "{:,.0f}".format(trusted_usd(chosen, addr)), cur["name"]))
    return sources
