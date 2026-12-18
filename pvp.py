#!/usr/bin/env python3
"""
Paper vs Pocket - Solana exit-liquidity screener.

For each Solana token it compares the headline valuation (FDV / market cap)
with the liquidity actually sitting in DEX pools, and ESTIMATES what you would
lose selling USD 1,000 and USD 10,000 using constant-product (x*y=k) maths.

Standard library only (no installs). Educational tool, not investment advice.
Data: CoinGecko API (https://www.coingecko.com/en/api) - GeckoTerminal onchain endpoints.

Usage:
  python3 pvp.py --test              # runs on the saved synthetic sample, no key needed
  python3 pvp.py --live              # needs env var COINGECKO_DEMO_API_KEY
See README.md for the step-by-step guide.
"""
import argparse
import csv
import hashlib
import html
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import lookalike
import mainpool
import outside as outside_mod
import trust
import trustmeter
import page
import wallet

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_URL = "https://api.coingecko.com/api/v3"
NETWORK = "solana"
KEY_ENV = "COINGECKO_DEMO_API_KEY"
KEY_HEADER = "x-cg-demo-api-key"

# ---- Assumptions (all adjustable; documented in the report's Methodology section) ----
SELL_SIZES_USD = (1000, 10000)
GAP_FLAG = 100.0          # flag when valuation / token-side liquidity is above this multiple
LOSS10K_FLAG = 10.0       # flag when estimated loss on a USD 10k sale is above this percent
THIN_POOL_USD = 50000.0   # flag when the main pool holds less than this in total (both sides)
LIQ_DROP_FLAG = -20.0     # flag when liquidity fell by more than this percent vs previous snapshot
CONCENTRATED_HINTS = ("clmm", "dlmm", "orca", "whirlpool", "concentrated")
# Still recognised as common quote assets, but liquid quote-quote pools
# (e.g. SOL/USDC) are included so majors can be sanity-checked.
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",   # wrapped SOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
# Dust below this (USD) is treated as "no usable liquidity" — live CoinGecko
# rows can have total_reserve_in_usd of 1e-7, which produced trillion-x gaps.
MIN_USABLE_LIQUIDITY_USD = 1.0
# Pools below this TVL are skipped at discovery (fake-volume / empty books).
DEFAULT_MIN_POOL_TVL = 1000.0
# A launchpad tag with completed=False is only treated as a bonding curve if
# the main pool is missing or thinner than this (PUMP is tagged ungraduated
# but already has a large pumpswap pool).
BONDING_TVL_MAX = 10000.0
# Call budgeting (Demo plan: 10,000 credits per month, 100 calls per minute)
DEFAULT_CACHE_TTL_S = 6 * 3600
DEFAULT_MAX_CALLS_PER_RUN = 40
DEFAULT_MONTHLY_CAP = 3000      # our own safety cap, far below the 10,000 plan limit
THROTTLE_S = 2.5                # about 24 calls a minute, far below the 100/minute limit
DAILY_COINGECKO_BUDGET = 57     # combined CoinGecko calls of one daily run: the main run (own limit 40) plus the Best pair run

DISCLAIMER = ("Educational use only. Not investment advice. Nothing here is a recommendation "
              "to buy, sell or hold any token. Figures are estimates from public data and may be wrong.")
ATTRIBUTION_URL = "https://www.coingecko.com/en/api"



def default_rpc():
    """The Solana RPC to use: the optional SOLANA_RPC_URL secret of the daily workflow (never printed), else the public mainnet RPC."""
    return (os.environ.get("SOLANA_RPC_URL") or "").strip() or wallet.DEFAULT_RPC


def main_call_limit(requested, daily_budget=DAILY_COINGECKO_BUDGET):
    """-> the CoinGecko call limit for the main live run: --max-calls, but never above the combined daily budget, so a larger
    --max-calls (e.g. 80) cannot take the day over DAILY_COINGECKO_BUDGET. The Best pair run then gets what is left (pairs_call_budget)."""
    return max(0, min(int(requested), daily_budget))


def choose_pairs_snapshot(new, prior, target, now=None, log=print):
    """-> the pairs snapshot to publish. A short run (fewer than `target` tokens, e.g. a partial or failed run) does not overwrite a full
    prior snapshot that is not yet old enough to be hidden (PAIRS_HIDE_DAYS): the prior one is kept, with its own timestamp, and the page
    ages it as usual. Otherwise the new run is published, and the page shows a "short list" note when it has fewer than `target` tokens."""
    import pairs as pairs_mod
    if not new:
        return prior
    n = len(new.get("tokens") or [])
    if n >= target or not prior:
        return new
    try:
        age = (time.time() if now is None else now) - datetime.strptime(prior["generated"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
    except (KeyError, TypeError, ValueError):
        return new
    p = len(prior.get("tokens") or [])
    if p >= target and age < pairs_mod.PAIRS_HIDE_DAYS * 86400:
        log("Best pair: this run found only %d of %d tokens; the last full snapshot (%s UTC, %d tokens) is kept instead." % (n, target, prior["generated"], p))
        return prior
    return new


def pairs_call_budget(main_calls, pairs_cap=25, daily_budget=DAILY_COINGECKO_BUDGET):
    """CoinGecko calls the Best pair run may make: min(its own cap, what is left of the combined daily budget after the main run).
    0 or less means the Best pair run is skipped and the last pairs snapshot is carried forward."""
    return max(0, min(pairs_cap, daily_budget - main_calls))

class PvpError(Exception):
    pass


# ----------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------
def fnum(x):
    """Parse a number the API may send as a string or null. Returns float or None."""
    if x is None or x == "":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return v


def mint_of(token_id):
    """'solana_<mint>' -> '<mint>'"""
    if not token_id:
        return None
    return token_id.split("_", 1)[1] if token_id.startswith(NETWORK + "_") else token_id


def redact(text, key):
    if key and text:
        return str(text).replace(key, "***")
    return str(text)


# ----------------------------------------------------------------------------------
# Constant-product maths
# ----------------------------------------------------------------------------------
def usable(x, floor=MIN_USABLE_LIQUIDITY_USD):
    """True when a USD reserve is large enough to use in ratios and sale estimates."""
    return x is not None and x >= floor


def sell_loss(trade_usd, token_side_usd, quote_side_usd=None):
    """
    Consistent-price constant-product estimate.

    You sell `trade_usd` (T) worth of the token, at the current mid price, into a
    pool whose token side is worth `token_side_usd` (R). In a constant-product
    pool priced consistently in USD, the two sides are worth the same, so we set
    Q = R and you receive T * R / (R + T). Loss percent is T / (R + T).

    `quote_side_usd` is accepted for compatibility and ignored. Live CoinGecko
    composition values can disagree with the pool's implied price (especially on
    concentrated-liquidity and stable pools) and would produce negative "losses".

    Ignores pool fees, network fees, MEV and later price moves, so real losses
    are usually higher. Returns (loss_usd, loss_pct, proceeds_usd) or None.
    """
    if trade_usd <= 0 or token_side_usd is None or token_side_usd <= 0:
        return None
    proceeds = token_side_usd * trade_usd / (token_side_usd + trade_usd)
    loss = trade_usd - proceeds
    return loss, 100.0 * loss / trade_usd, proceeds


# ----------------------------------------------------------------------------------
# API access: cache + call budget + throttle. The key never touches disk or the screen.
# ----------------------------------------------------------------------------------
_LIVE_APIS = []    # LiveApi objects that may touch the network during one main() run, for the calls ledger (--calls-ledger)
_TRACKING = [False]  # only main() turns tracking on, so long-lived users of LiveApi (blink/server.py) do not accumulate objects


def calls_by_role():
    """-> {"main": n, "pairs": n}: real CoinGecko requests made so far in this process (retries included), by role."""
    out = {"main": 0, "pairs": 0}
    for a in _LIVE_APIS:
        out[a.role] = out.get(a.role, 0) + a.calls_this_run
    return out


def write_calls_ledger(path, daily_budget):
    """Write this run's CoinGecko call count. main() calls it on every exit (success, check failure, call limit, crash),
    so the scheduled workflow can carry today's total from one run to the next."""
    c = calls_by_role()
    rec = {"main": c.get("main", 0), "pairs": c.get("pairs", 0), "total": sum(c.values()), "daily_budget": daily_budget,
           "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f)
    os.replace(tmp, path)
    return rec


class LiveApi:
    def __init__(self, key, cache_dir, ttl=DEFAULT_CACHE_TTL_S, max_calls=DEFAULT_MAX_CALLS_PER_RUN,
                 monthly_cap=DEFAULT_MONTHLY_CAP, refresh=False, opener=None, sleep=time.sleep,
                 throttle=THROTTLE_S, offline=False, role="main"):
        self.role = role
        if not offline and _TRACKING[0]:
            _LIVE_APIS.append(self)
        self.key = key
        self.offline = offline   # demo mode: answer only from recorded responses, never touch the network
        self.cache_dir = cache_dir
        self.ttl = ttl
        self.max_calls = max_calls
        self.monthly_cap = monthly_cap
        self.refresh = refresh
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self.throttle = throttle
        self.calls_this_run = 0
        self.cache_hits = 0
        os.makedirs(cache_dir, exist_ok=True)

    # -- usage log (counts every real request, per calendar month, UTC) --
    def _usage_path(self):
        return os.path.join(self.cache_dir, "usage.json")

    def _usage(self):
        try:
            with open(self._usage_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _bump_usage(self):
        if self.offline:
            return
        u = self._usage()
        m = datetime.now(timezone.utc).strftime("%Y-%m")
        u[m] = u.get(m, 0) + 1
        with open(self._usage_path(), "w") as f:
            json.dump(u, f)

    def month_calls(self):
        return self._usage().get(datetime.now(timezone.utc).strftime("%Y-%m"), 0)

    def _cache_file(self, url):
        return os.path.join(self.cache_dir, hashlib.sha256(url.encode()).hexdigest()[:40] + ".json")

    def get(self, path, params=None, ttl=None):
        url = BASE_URL + path
        if params:
            url += "?" + urllib.parse.urlencode(sorted(params.items()))
        cf = self._cache_file(url)
        if (self.offline or not self.refresh) and os.path.exists(cf):
            try:
                with open(cf) as f:
                    rec = json.load(f)
                if self.offline or time.time() - rec["fetched_at"] < (self.ttl if ttl is None else ttl):
                    self.cache_hits += 1
                    return rec["body"]
            except (OSError, ValueError, KeyError):
                pass
        if self.offline:
            raise PvpError("Demo mode has no recorded answer for %s" % path)
        if self.calls_this_run >= self.max_calls:
            raise PvpError("Stopped: this run reached its call limit (%d). Raise --max-calls if you really want more."
                           % self.max_calls)
        if self.month_calls() >= self.monthly_cap:
            raise PvpError("Stopped: monthly safety cap of %d calls reached (plan allows 10,000). "
                           "Raise --monthly-cap only if you are sure." % self.monthly_cap)
        body = self._fetch(url)
        with open(cf, "w") as f:
            json.dump({"fetched_at": time.time(), "path": path, "body": body}, f)
        return body

    def _fetch(self, url):
        last_err = None
        for attempt in range(3):
            if attempt and self.calls_this_run >= self.max_calls:   # a retry is a new request: it must respect this run's call limit too
                break
            if self.calls_this_run:
                self.sleep(self.throttle)
            req = urllib.request.Request(url, headers={KEY_HEADER: self.key, "accept": "application/json",
                                                       "user-agent": "paper-vs-pocket/1.0"})
            self.calls_this_run += 1
            self._bump_usage()
            try:
                with self.opener(req, timeout=30) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                try:
                    detail = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    detail = ""
                last_err = "HTTP %s %s" % (e.code, redact(detail, self.key))
                if e.code in (401, 403):
                    raise PvpError("CoinGecko rejected the key (%s). Check COINGECKO_DEMO_API_KEY and that this "
                                   "endpoint is allowed on the Demo plan. Detail: %s" % (e.code, last_err))
                if e.code == 429:
                    wait = 10 * (attempt + 1)
                    try:
                        wait = max(wait, int(e.headers.get("Retry-After", 0)))
                    except Exception:
                        pass
                    print("Rate limited (429). Waiting %ss..." % wait)
                    self.sleep(wait)
                    continue
                if e.code >= 500:
                    self.sleep(3)
                    continue
                raise PvpError("Request failed: " + last_err)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                last_err = redact(repr(e), self.key)
                self.sleep(3)
        raise PvpError("Request failed after retries: %s" % last_err)


class FixtureApi:
    """Test mode: answers the same requests from saved sample files. No network, no key."""

    def __init__(self, fixture_dir):
        with open(os.path.join(fixture_dir, "pools_top.json")) as f:
            self.pools = json.load(f)
        with open(os.path.join(fixture_dir, "tokens_multi.json")) as f:
            self.tokens = json.load(f)
        self.calls_this_run = 0
        self.cache_hits = 0

    def month_calls(self):
        return 0

    def get(self, path, params=None, ttl=None):
        self.calls_this_run += 1
        if path.endswith("/pools") and "/tokens/" not in path:
            page = int((params or {}).get("page", 1))
            return self.pools if page == 1 else {"data": [], "included": []}
        if "/trending_pools" in path or "/new_pools" in path or "/search/pools" in path:
            return {"data": [], "included": []}
        if path == "/coins/list":
            return []
        if "/tokens/multi/" in path:
            wanted = set(path.rsplit("/", 1)[1].split(","))
            data = [t for t in self.tokens["data"] if t["attributes"]["address"] in wanted]
            ids = set()
            for t in data:
                for p in t.get("relationships", {}).get("top_pools", {}).get("data", []):
                    ids.add(p["id"])
            inc = [p for p in self.tokens.get("included", []) if p["id"] in ids]
            return {"data": data, "included": inc}
        raise PvpError("Fixture has no answer for " + path)


# ----------------------------------------------------------------------------------
# Pipeline
# ----------------------------------------------------------------------------------
def mints_from_pool(pool):
    """Return the mint addresses to record from a pool.

    Prefer the non-quote token. If both sides are quote assets (SOL/USDC,
    USDT/USDC), include both so majors can be sanity-checked. Skip a pool
    whose two sides are the same mint (spoof / self-pair).
    """
    rel = pool.get("relationships", {})
    base = mint_of(rel.get("base_token", {}).get("data", {}).get("id"))
    quote = mint_of(rel.get("quote_token", {}).get("data", {}).get("id"))
    if base and quote and base == quote:
        return []
    unusual = []
    if base and base not in QUOTE_MINTS:
        unusual.append(base)
    if quote and quote not in QUOTE_MINTS and quote not in unusual:
        unusual.append(quote)
    if unusual:
        return unusual
    return [m for m in (base, quote) if m]


def discover_tokens(api, pages, include_trending, include_new, top_n,
                    min_tvl=DEFAULT_MIN_POOL_TVL):
    """Walk pool lists and return the top_n token addresses by summed 24h volume.

    Pools with TVL below min_tvl are skipped. On the first live run, more than
    half of the top-volume Solana pools had TVL under $1 and huge 24h volume
    (wash-trading). Including them produced trillion-x paper-vs-pocket gaps.
    """
    volume = {}

    def absorb(resp):
        for p in resp.get("data", []):
            tvl = fnum((p.get("attributes") or {}).get("reserve_in_usd")) or 0.0
            if tvl < min_tvl:
                continue
            v = fnum((p.get("attributes") or {}).get("volume_usd", {}).get("h24")) or 0.0
            for mint in mints_from_pool(p):
                volume[mint] = volume.get(mint, 0.0) + v

    for page in range(1, pages + 1):
        resp = api.get("/onchain/networks/%s/pools" % NETWORK,
                       {"page": page, "sort": "h24_volume_usd_desc"})
        absorb(resp)
        if not resp.get("data"):
            break
    if include_trending:
        absorb(api.get("/onchain/networks/%s/trending_pools" % NETWORK, {"page": 1}))
    if include_new:
        absorb(api.get("/onchain/networks/%s/new_pools" % NETWORK, {"page": 1}))
    ranked = sorted(volume.items(), key=lambda kv: kv[1], reverse=True)
    return [m for m, _ in ranked[:top_n]]


def fetch_token_batches(api, mints):
    """tokens/multi accepts up to 30 addresses per call on the Demo plan."""
    tokens, pools = {}, {}
    for i in range(0, len(mints), 30):
        batch = mints[i:i + 30]
        resp = api.get("/onchain/networks/%s/tokens/multi/%s" % (NETWORK, ",".join(batch)),
                       {"include": "top_pools", "include_composition": "true"})
        for t in resp.get("data", []):
            tokens[t["attributes"]["address"]] = t
        for p in resp.get("included", []):
            if p.get("type") == "pool":
                pools[p["id"]] = p
    return tokens, pools


def pool_age_days(created, now=None):
    if not created:
        return None
    try:
        dt = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0.0, ((now or datetime.now(timezone.utc)) - dt).total_seconds() / 86400.0)


def unusual_symbol(sym):
    """True when a ticker uses letters outside basic Latin (lookalike USDT etc.)."""
    if not sym:
        return False
    return any(ord(ch) > 127 for ch in sym)


def build_rows(tokens, pools, previous=None, now=None, sources=None):
    rows = []
    for addr, t in tokens.items():
        a = t["attributes"]
        fdv = fnum(a.get("fdv_usd"))
        mc = fnum(a.get("market_cap_usd"))
        if fdv is not None and fdv <= 0:
            fdv = None
        if mc is not None and mc <= 0:
            mc = None
        # Prefer Solana-mint FDV. CoinGecko's verified market cap can include
        # other networks and therefore exceed FDV (documented by CoinGecko).
        if fdv:
            basis, basis_name = fdv, "fdv"
        elif mc:
            basis, basis_name = mc, "market_cap"
        else:
            basis, basis_name = None, ""
        reserve_raw = fnum(a.get("total_reserve_in_usd"))  # token-side only, all pools
        vol24 = fnum((a.get("volume_usd") or {}).get("h24"))

        top_ids = [p["id"] for p in t.get("relationships", {}).get("top_pools", {}).get("data", [])]
        pool = pools.get(top_ids[0]) if top_ids else None
        pa = pool["attributes"] if pool else {}
        prel = pool.get("relationships", {}) if pool else {}
        dex = prel.get("dex", {}).get("data", {}).get("id", "") if pool else ""
        base_mint = mint_of(prel.get("base_token", {}).get("data", {}).get("id"))
        quote_mint = mint_of(prel.get("quote_token", {}).get("data", {}).get("id"))
        is_base = base_mint == addr
        tok_side = fnum(pa.get("base_token_liquidity_usd" if is_base else "quote_token_liquidity_usd"))
        quo_side = fnum(pa.get("quote_token_liquidity_usd" if is_base else "base_token_liquidity_usd"))
        tvl = fnum(pa.get("reserve_in_usd"))
        if not usable(tok_side) and usable(tvl):
            tok_side = tvl / 2.0     # fallback: assume a balanced pool
            if not usable(quo_side):
                quo_side = tvl / 2.0
        tx24 = (pa.get("transactions") or {}).get("h24") or {}
        ungraduated = bool(a.get("launchpad_details")) and not (a.get("launchpad_details") or {}).get("completed", True)
        # Only treat as a bonding curve when there is no real AMM book yet.
        bonding = ungraduated and not usable(tvl, BONDING_TVL_MAX)
        concentrated = any(h in dex.lower() for h in CONCENTRATED_HINTS)
        same_asset = bool(base_mint and quote_mint and base_mint == quote_mint)
        other_mint = (quote_mint if is_base else base_mint) if (base_mint or quote_mint) else None
        if other_mint == addr:
            other_mint = None

        reserve_all = reserve_raw if usable(reserve_raw) else None
        if reserve_all is None and usable(tok_side):
            reserve_all = tok_side  # API sometimes reports ~0 total_reserve despite a real pool
        gap = basis / reserve_all if basis and usable(reserve_all) else None
        gap_fdv = fdv / reserve_all if fdv and usable(reserve_all) else None

        row = {
            "symbol": a.get("symbol", ""), "name": a.get("name", ""), "address": addr,
            "main_dex": dex, "main_pool": pa.get("address", ""),
            "main_pool_source": (sources or {}).get(addr, mainpool.SRC_TOP),
            "pool_age_days": round(pool_age_days(pa.get("pool_created_at"), now), 1)
            if pool_age_days(pa.get("pool_created_at"), now) is not None else "",
            "price_usd": fnum(a.get("price_usd")),
            "fdv_usd": fdv, "market_cap_usd": mc,
            "valuation_basis": basis_name, "valuation_usd": basis,
            "token_side_reserve_all_pools_usd": reserve_all,
            "main_pool_tvl_usd": tvl, "main_pool_token_side_usd": tok_side, "main_pool_quote_side_usd": quo_side,
            "main_pool_other_mint": other_mint or "",
            "gap_ratio": gap, "gap_ratio_fdv": gap_fdv,
            "volume_24h_usd": vol24, "buys_24h": tx24.get("buys"), "sells_24h": tx24.get("sells"),
        }
        # Headline depth is the all-pool token-side reserve when CoinGecko
        # provides one. The "top pool" can be a manipulated CLMM (e.g. SOL's
        # top pool was MONERO/SOL with $1.8B TVL but only $227 of SOL).
        canonical_r = reserve_all if usable(reserve_all) else (tok_side if usable(tok_side) else None)
        optimistic_r = None
        if usable(canonical_r) or usable(tok_side):
            optimistic_r = max(canonical_r or 0.0, tok_side or 0.0)
        suspect_top = usable(tvl) and usable(tok_side) and tok_side < 0.01 * tvl
        for size in SELL_SIZES_USD:
            tag = "%dk" % (size // 1000)
            main = None if bonding or same_asset else sell_loss(size, canonical_r)
            best = None if bonding or same_asset else sell_loss(size, optimistic_r)
            row["sell_%s_loss_usd_main" % tag] = main[0] if main else None
            row["sell_%s_loss_pct_main" % tag] = main[1] if main else None
            row["sell_%s_loss_pct_best" % tag] = best[1] if best else None
        if bonding:
            row["model_note"] = "bonding curve (not graduated): pool maths not applicable"
        elif same_asset:
            row["model_note"] = "both sides of the main pool are the same mint; skipped"
        elif concentrated:
            row["model_note"] = "concentrated-liquidity pool: constant-product result is rough"
        elif not pool:
            row["model_note"] = "no pool data"
        else:
            note = "constant-product, consistent mid-price (Q=R), using all-pool token-side reserve"
            if suspect_top:
                note += "; CoinGecko top pool token-side is under 1% of that pool's TVL"
            row["model_note"] = note
        prev = (previous or {}).get(addr)
        chg = None
        if prev and usable(prev.get("reserve")) and usable(reserve_all):
            chg = 100.0 * (reserve_all - prev["reserve"]) / prev["reserve"]
        row["liq_change_pct_vs_prev_snapshot"] = chg

        flags = []
        if gap is not None and gap > GAP_FLAG:
            flags.append("GAP>%dx" % GAP_FLAG)
        l10 = row.get("sell_10k_loss_pct_main")
        if l10 is not None and l10 > LOSS10K_FLAG:
            flags.append("EXIT10k>%d%%" % LOSS10K_FLAG)
        if usable(tvl) and tvl < THIN_POOL_USD:
            flags.append("THIN POOL")
        if not usable(reserve_all) and not usable(tok_side):
            flags.append("NO USABLE LIQUIDITY")
        if bonding:
            flags.append("BONDING CURVE")
        if concentrated:
            flags.append("CONCENTRATED")
        if basis is None:
            flags.append("NO VALUATION")
        if fdv and mc and mc > 1.5 * fdv:
            flags.append("MC EXCEEDS FDV")
        if unusual_symbol(row["symbol"]):
            flags.append("UNUSUAL SYMBOL")
        if same_asset:
            flags.append("SAME-ASSET POOL")
        if suspect_top:
            flags.append("SUSPECT TOP POOL")
        if chg is not None and chg < LIQ_DROP_FLAG:
            flags.append("LIQ DOWN")
        row["flags"] = " | ".join(flags)
        rows.append(row)
    rows.sort(key=lambda r: (r["gap_ratio"] is None, -(r["gap_ratio"] or 0)))
    return rows


CSV_COLUMNS = [
    "symbol", "name", "address", "main_dex", "main_pool", "main_pool_source", "pool_age_days", "price_usd",
    "fdv_usd", "market_cap_usd", "valuation_basis", "valuation_usd",
    "token_side_reserve_all_pools_usd", "main_pool_tvl_usd", "main_pool_token_side_usd",
    "main_pool_quote_side_usd", "gap_ratio", "gap_ratio_fdv", "volume_24h_usd", "buys_24h", "sells_24h",
    "sell_1k_loss_usd_main", "sell_1k_loss_pct_main", "sell_1k_loss_pct_best",
    "sell_10k_loss_usd_main", "sell_10k_loss_pct_main", "sell_10k_loss_pct_best",
    "liq_change_pct_vs_prev_snapshot", "model_note", "flags",
]


def csv_safe(v):
    """Stop spreadsheet formula injection from API-supplied text."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for r in rows:
            out = []
            for c in CSV_COLUMNS:
                v = r.get(c)
                if isinstance(v, float):
                    v = round(v, 6)
                out.append("" if v is None else csv_safe(v))
            w.writerow(out)


def summarize(rows):
    gap_n = sum(1 for r in rows if r["gap_ratio"] is not None and r["gap_ratio"] > GAP_FLAG)
    loss = [r["sell_10k_loss_pct_main"] for r in rows if r.get("sell_10k_loss_pct_main") is not None]
    bad = sum(1 for x in loss if x > LOSS10K_FLAG)
    return {"tokens": len(rows), "gap_over": gap_n, "loss10k_over": bad,
            "median_loss_10k": statistics.median(loss) if loss else None, "with_loss": len(loss)}


# ----------------------------------------------------------------------------------
# HTML report (self-contained: no external scripts or fonts, so it opens offline)
# ----------------------------------------------------------------------------------
HTML_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper vs Pocket - Solana exit-liquidity screener</title>
<style>
body{font:15px/1.45 system-ui,Segoe UI,Arial,sans-serif;margin:0;background:#f6f7f9;color:#1c2330}
header{background:#14213d;color:#fff;padding:18px 24px}
header h1{margin:0 0 4px;font-size:22px} header p{margin:0;opacity:.85}
main{padding:18px 24px;max-width:1500px;margin:auto}
.banner{padding:10px 14px;border-radius:6px;margin:0 0 14px}
.test{background:#fff3cd;border:1px solid #e0c36b}
.disc{background:#fdecea;border:1px solid #e3a7a1}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin:0 0 14px}
.card{background:#fff;border:1px solid #dde1e7;border-radius:8px;padding:10px 14px;min-width:190px}
.card b{display:block;font-size:22px}
.controls{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:0 0 10px}
input[type=text],input[type=number]{padding:6px 8px;border:1px solid #bbb;border-radius:5px}
.wrap{overflow:auto;border:1px solid #dde1e7;border-radius:8px;background:#fff}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 9px;border-bottom:1px solid #eef0f3;text-align:right;white-space:nowrap}
th{position:sticky;top:0;background:#eef1f6;cursor:pointer;user-select:none}
th:hover{background:#dfe5ef}
td.l,th.l{text-align:left}
.hi{background:#fde2e0}.mid{background:#fff1d6}
.flag{display:inline-block;background:#eee;border-radius:10px;padding:1px 7px;margin:1px;font-size:11px}
section{background:#fff;border:1px solid #dde1e7;border-radius:8px;padding:12px 18px;margin-top:16px}
footer{padding:16px 24px;color:#555;max-width:1500px;margin:auto}
code{background:#eef1f6;padding:1px 4px;border-radius:3px}
</style></head><body>
<header><h1>Paper vs Pocket</h1>
<p>What your Solana tokens are worth on paper vs what you could actually sell them for. Estimates only.</p></header>
<main>
<div class="banner disc"><b>Educational, not investment advice.</b> __DISCLAIMER__</div>
<div id="modebanner"></div>
<div class="cards" id="cards"></div>
<div class="controls">
<label>Search <input type="text" id="q" placeholder="symbol, name or address"></label>
<label>Min main-pool TVL (USD) <input type="number" id="minTvl" value="0" min="0" step="1000"></label>
<label><input type="checkbox" id="onlyFlag"> Only flagged tokens</label>
<span id="count"></span>
</div>
<p>Data provided by <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko</a> (GeckoTerminal onchain data). Click a column header to sort.</p>
<div class="wrap"><table id="tbl"><thead></thead><tbody></tbody></table></div>
<section id="method"><h2>Methodology and assumptions</h2>__METHOD__</section>
</main>
<footer>__DISCLAIMER__ &middot; Data provided by <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko</a>. Generated __GENERATED__.</footer>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function(){
var P=JSON.parse(document.getElementById('payload').textContent);
var rows=P.rows, meta=P.meta, sum=P.summary;
function fmtUsd(v){if(v===null||v===undefined||v==='')return '';var a=Math.abs(v);
 if(a>=1e9)return '$'+(v/1e9).toFixed(2)+'B';if(a>=1e6)return '$'+(v/1e6).toFixed(2)+'M';
 if(a>=1e3)return '$'+(v/1e3).toFixed(1)+'k';return '$'+v.toFixed(a<1?6:2);}
function fmtPct(v){return (v===null||v===undefined||v==='')?'':v.toFixed(2)+'%';}
function fmtX(v){return (v===null||v===undefined||v==='')?'':v.toFixed(1)+'x';}
function el(t,txt,cls){var e=document.createElement(t);if(txt!==undefined)e.textContent=txt;if(cls)e.className=cls;return e;}
var mb=document.getElementById('modebanner');
if(meta.mode==='test'){var b=el('div','TEST MODE: this is a SYNTHETIC sample, not real market data. Do not quote these numbers.','banner test');mb.appendChild(b);}
else{mb.appendChild(el('div','Live data snapshot: '+meta.generated+' (UTC). Cached responses can be up to '+meta.ttl_hours+' hours old.','banner'));}
var cards=document.getElementById('cards');
function card(label,val){var c=el('div',undefined,'card');c.appendChild(el('b',val));c.appendChild(el('span',label));cards.appendChild(c);}
card('tokens analysed',String(sum.tokens));
card('with valuation > '+meta.gap_flag+'x their token-side liquidity',String(sum.gap_over));
card('where a $10k sale loses > '+meta.loss_flag+'% (main pool, est.)',String(sum.loss10k_over)+' of '+sum.with_loss);
card('median est. loss on a $10k sale',sum.median_loss_10k===null?'n/a':sum.median_loss_10k.toFixed(2)+'%');
var COLS=[
['symbol','Symbol','l',null],['name','Name','l',null],['valuation_usd','Valuation (MC or FDV)',null,fmtUsd],
['valuation_basis','Basis','l',null],['token_side_reserve_all_pools_usd','Token-side liquidity, all pools',null,fmtUsd],
['gap_ratio','Gap (valuation / liquidity)',null,fmtX],['main_pool_tvl_usd','Main pool TVL',null,fmtUsd],
['sell_1k_loss_pct_main','Est. loss selling $1k',null,fmtPct],['sell_10k_loss_pct_main','Est. loss selling $10k',null,fmtPct],
['sell_10k_loss_usd_main','Est. $ lost on $10k',null,fmtUsd],['sell_10k_loss_pct_best','Best case $10k (split)',null,fmtPct],
['volume_24h_usd','24h volume',null,fmtUsd],['buys_24h','Buys 24h',null,null],['sells_24h','Sells 24h',null,null],
['pool_age_days','Pool age (days)',null,null],['main_dex','Main DEX','l',null],
['liq_change_pct_vs_prev_snapshot','Liquidity vs last snapshot',null,fmtPct],['flags','Flags','l',null]];
var thead=document.querySelector('#tbl thead'),tbody=document.querySelector('#tbl tbody');
var sortKey='gap_ratio',sortDir=-1;
var htr=el('tr');
COLS.forEach(function(c){var th=el('th',c[1],c[2]);th.addEventListener('click',function(){
 if(sortKey===c[0])sortDir=-sortDir;else{sortKey=c[0];sortDir=-1;}render();});htr.appendChild(th);});
thead.appendChild(htr);
function render(){
 var q=document.getElementById('q').value.toLowerCase(),minT=parseFloat(document.getElementById('minTvl').value)||0,
 only=document.getElementById('onlyFlag').checked;
 var list=rows.filter(function(r){
  if(q&&(r.symbol+' '+r.name+' '+r.address).toLowerCase().indexOf(q)<0)return false;
  if((r.main_pool_tvl_usd||0)<minT)return false;
  if(only&&!r.flags)return false;return true;});
 list.sort(function(a,b){var x=a[sortKey],y=b[sortKey];
  var xn=(x===null||x===undefined||x==='');var yn=(y===null||y===undefined||y==='');
  if(xn&&yn)return 0;if(xn)return 1;if(yn)return -1;
  if(typeof x==='string')return sortDir*x.localeCompare(y);return sortDir*(x-y);});
 tbody.textContent='';
 list.forEach(function(r){var tr=el('tr');
  COLS.forEach(function(c){var v=r[c[0]];var td=el('td',undefined,c[2]);
   if(c[0]==='flags'){(v?v.split(' | '):[]).forEach(function(f){td.appendChild(el('span',f,'flag'));});}
   else{td.textContent=c[3]?c[3](v):(v===null||v===undefined?'':String(v));}
   if(c[0]==='sell_10k_loss_pct_main'&&v!==null&&v!==undefined){td.className=(c[2]||'')+(v>meta.loss_flag?' hi':(v>meta.loss_flag/2?' mid':''));}
   if(c[0]==='gap_ratio'&&v!==null&&v!==undefined){td.className=(v>meta.gap_flag?'hi':(v>meta.gap_flag/2?'mid':''));}
   if(c[0]==='symbol')td.title=r.address;
   tr.appendChild(td);});
  tbody.appendChild(tr);});
 document.getElementById('count').textContent=list.length+' of '+rows.length+' tokens shown';
}
['q','minTvl','onlyFlag'].forEach(function(id){document.getElementById(id).addEventListener('input',render);});
render();
})();
</script></body></html>"""

METHOD_HTML = """
<p><b>What this shows.</b> For each Solana token it compares the headline valuation with the money actually sitting in
DEX pools, and estimates how much you would lose by selling USD 1,000 or USD 10,000 at once.</p>
<ul>
<li><b>Valuation</b> = the fully diluted valuation (FDV) of the Solana mint when CoinGecko has one, otherwise CoinGecko's market cap.
(CoinGecko's market cap can include other networks, so it is shown separately and never preferred.)</li>
<li><b>Token-side liquidity (all pools)</b> = CoinGecko's <code>total_reserve_in_usd</code>: the value of this token held in
all its pools. It counts the token side only, not both sides of each pair.</li>
<li><b>Gap</b> = valuation / token-side liquidity. A gap of 100x means each dollar of the token in pools "supports" 100 dollars of valuation.</li>
<li><b>Main pool</b> = by default CoinGecko's top pool for the token (<code>include=top_pools</code>, ranked by reported TVL). Its token-side and quote-side
values come from <code>include_composition=true</code>; if missing, the pool is assumed balanced (half of its TVL on each side).</li>
<li><b>How the main pool is chosen when the top pool looks fake.</b> Anyone can seed a pool with a worthless token and a made-up price, so a fake pool can top CoinGecko's TVL ranking
(SOL's top pool was MONERO/SOL: $1.89B TVL, $179k of SOL). The check runs <b>only</b> when the token's own side is under 1% of its top pool's TVL (the SUSPECT TOP POOL flag).
We then ask CoinGecko for the token's pools (3 calls) and count each pool's <i>real liquidity</i>: the USD on the sides whose price a pool cannot set for itself, meaning the other side if it is
wrapped SOL, USDC or USDT, plus the token's own side if the token is one of those three. A pool's own price for its own token is never trusted. The pool with the most real liquidity replaces CoinGecko's
only if it holds at least $10,000 of it, at least 2&times; what CoinGecko's pool holds, and is not itself a suspect pool. For any token other than SOL, USDC and USDT, if the winner holds under 25% of all the real liquidity found,
the liquidity is fragmented and CoinGecko's pool is kept. If a lookup fails, CoinGecko's pool is kept. At most 3 tokens are re-checked per run (wrapped SOL, USDC and USDT first, then the rest by valuation), so this adds at most 9 calls, and a lookup is skipped unless 20 calls are still left for the rest of the run. Each token's drawer says
how its main pool was picked (<code>main_pool_source</code> in the CSV). The $10,000, 2&times; and 25% limits are arbitrary starting points, not industry standards. Gap and exit estimates use all pools and do not change.
For the reference assets (wrapped SOL, USDC, USDT) the gap is not meaningful: their valuation is a supply figure (wrapped supply on Solana for wrapped SOL, issued supply for USDC and USDT), not a claim about pool liquidity. The token drawer says so in one line.</li>
<li><b>Estimated loss selling $T in the main pool</b> uses constant-product maths at a consistent mid price:
you receive T&times;R/(R+T) dollars, where R is the value of the token side. Loss percent is T/(R+T).
Example: R=$50,000, T=$1,000 gives about 1.96%; T=$10,000 gives about 16.67%. The other side's USD value
from the API is shown but not used, because it can disagree with the pool price and produced negative
"losses" on the first live run.</li>
<li><b>Best case (split)</b> uses the same formula with R = the larger of <code>total_reserve_in_usd</code>
and the main pool's token side (sale spread across all pools). Real routing is usually worse.</li>
<li>Reserves under $1 are treated as unusable. If CoinGecko reports a ~0 total reserve but the main pool
has real depth, the main-pool token side is used instead. Pools with TVL under $1,000 are skipped when
discovering tokens, because many top-volume Solana pools have huge reported volume and almost no book.</li>
<li>Valuation prefers <b>FDV</b> (the Solana mint). CoinGecko market cap can include other chains and is
shown separately; those rows are flagged MC EXCEEDS FDV when it is 1.5&times; FDV or more.</li>
</ul>
<p><b>Wallet check.</b> Paper value = balance &times; CoinGecko price. Pocket value = R&times;P/(R+P) for the whole position P,
capped at the cash on the other side of the token's pools (the main pool's other side, scaled to all pools). This stops a pool that is
"deep" only in the token itself from looking sellable. Tokens with no CoinGecko price count as $0 and are listed.</p>
<p><b>Lookalike alert.</b> Tickers are folded to Latin (NFKC plus a lookalike-letter map for Cyrillic, Greek, Armenian and Cherokee) and compared with
the canonical Solana mint CoinGecko lists for that asset in <code>/coins/list?include_platform=true</code>. A detection means "check the mint", not "this is a scam".</p>
<p><b>Unstable numbers.</b> A token's token-side liquidity is labelled UNSTABLE when the largest daily reading is 50&times; or more
the smallest (zero readings ignored) across the daily runs recorded. CIRCULAR TVL is a separate label: it applies when the main pool's TVL
is at least $100k and its other side is under 0.1% of it (so the pool's dollar value comes from the token's own price), whatever the
day-to-day range. A token can carry one label, both, or neither. The case file ranks tokens whose gap was 1,000&times; or more on two or more days first, then by the
smallest gap seen, and shows the full range.</p>
<p><b>On-chain red flags.</b> For every lookalike token and the biggest flagged gaps (up to 15 per run), we read from Solana RPC, with
no key: the mint account (SPL Token or Token-2022) for whether <i>mint authority</i> (more supply can be created) and <i>freeze
authority</i> (holders' accounts can be frozen) are still set; <code>getTokenLargestAccounts</code> divided by supply for top-holder
concentration, checking whether the largest account is the vault of one of the token's known pools (when the public RPC rate-limits that call,
the holder count and top-10 share come from CoinGecko's <code>/onchain/networks/solana/tokens/{mint}/info</code> instead); and Pyth's public Hermes feed list
by ticker. Pyth's list names assets, not Solana mints, so a Pyth feed is never treated as belonging to a mint. Results are cached for
12 hours and calls are spaced out for the public RPC. These are red flags, reasons to look closer, not verdicts.</p>
<p><b id="trustmeter">Liquidity trust meter.</b> A rule-based 0&ndash;100 data-quality score built only from the checks above: start at 100, subtract the
points below for each flag that applies. It is not a verdict and not a prediction. <b>Educational, not investment advice.</b>
A lookalike or impostor mint is <b>hard-capped inside the red band</b> (at most __CAP__), and a token without on-chain reads is marked <i>unchecked</i> and capped at __UNCHK__ (Mixed).
The bands describe the liquidity data in this snapshot, not the project.</p>
<details class="mdet"><summary>How the meter works: caps, credit rules, real other side, and the full points table</summary>
<ul>
<li><b>A lookalike or impostor mint is hard-capped inside the red band</b> (at most __CAP__), however much liquidity it shows.</li>
<li><b>No on-chain check, no top band.</b> A token whose mint and freeze authority and top holders were not read on-chain is marked <i>unchecked</i> and can never score above __UNCHK__ (Mixed). Only the lookalike tokens and the biggest flagged gaps (up to 15 per run) get that check, and the page says how many (for example 15 of 60). Wrapped SOL, USDC and USDT are exempt: their authorities are known by design (the issuer keeps them; wrapped SOL has none).</li>
<li><b>Liquidity only earns credit when it can be trusted.</b> It earns none (the valuation-gap and exit-cost checks are replaced by one flat
deduction that is never smaller than what those checks could cost) when the mint is a lookalike, when the other side of its main pool is another lookalike, when that pool's TVL is circular,
when the pool is under __YOUNG__ days old or thin (under $__THINUSD__), or when the other side is not a real asset while that pool holds at least half of the token's liquidity.</li>
<li><b>What counts as a real other side:</b> wrapped SOL, USDC or USDT, or a Solana token CoinGecko lists with a market value of at least $__MCAP__. For a partner token we already analyse that is the snapshot valuation (the Solana-mint FDV when available, otherwise market cap); for any other partner it is CoinGecko's market cap from one <code>/coins/markets</code> call per run. A listed token with no known value does not count. The threshold is an arbitrary starting point like the other thresholds: low enough that major listed tokens pass, high enough that a token a few hundred thousand dollars can move does not.</li>
<li><b>Lookalikes are only checked against 12 canonical tickers</b> (__TICKERS__). A token that imitates any other ticker is not detected as a lookalike; it is judged by the other rules only.</li>
<li><b>Established assets are scored on their main pool like any other token.</b> Their main pool is the pool with the most real liquidity (above). A concentrated-liquidity main pool costs 5 points, so USDC, SOL or USDT shows 95 on a day when its main pool is a concentrated-liquidity pool, and 100 when it is not. If the lookup fails in a run and a fake top pool stays, a further &minus;10 (top pool is mostly the other token) can apply. It describes that pool's data, not the asset.</li>
<li>A token whose pool partner is unknown, or with nothing measurable, is shown as <i>Not scored</i>, never as 100. <i>Not scored</i> (not in the snapshot) and <i>unchecked</i> (scored, but on-chain checks not run) are different things.</li>
</ul>
__TRUSTRULES__
</details>
<p><b>Limits you must know about:</b></p>
<ul>
<li>Pool fees, network fees, MEV and later price moves are ignored, so real losses are usually higher than shown.</li>
<li>Many Solana pools (Orca, Raydium CLMM, Meteora DLMM) use concentrated liquidity. For those, TVL is not the depth near the current price and the result is only a rough guide. These rows are flagged CONCENTRATED. The flag uses a keyword guess on the DEX id and may miss some.</li>
<li>Bonding-curve tokens that have not graduated to a pool are flagged and not scored.</li>
<li>Only tokens that appear in CoinGecko's top pools by 24h volume (plus any trending or new pools requested) are covered; the list is a snapshot, not every token.</li>
<li>Reserves and FDV can be manipulated or stale; token supply data can be wrong.</li>
<li>Flag thresholds (gap above __GAP__x, 10k loss above __LOSS__%, pool TVL under $__THIN__, liquidity down more than __DROP__% since the last snapshot) are arbitrary starting points chosen by the author, not industry standards.</li>
</ul>
<p><b>Outside lists (information only).</b> Each token card has one line, "Outside lists: &hellip;", that opens to chips from other public lists: CoinGecko's Solana coin list ("Not on CoinGecko's coin list") and Jupiter's Token API ("Jupiter: verified", "Not on Jupiter verified list", "Jupiter: audit flags it suspicious", shown only when Jupiter's data really says so; a token with no audit data gets no such chip). They are shown as the source reports them and <b>never change a score</b>. Jupiter is read in one batched request, cached 6 hours, and credited ("Powered by Jupiter"); if it is down its chips are simply missing. Being on or off a list says little by itself: new real tokens are often unlisted.</p>
<p><b>Community reports.</b> The page has a "Report a fake" link to a GitHub issue form (mint, the token it imitates, what you saw, links). Report tokens, not people. Nothing submitted appears on the page. Each report is reviewed by hand and, if approved, added to <code>community_reports.json</code>; only entries in that file produce a "Community-reported (reviewed)" chip, which links the public issue and never repeats the reporter's words. That label means <b>reported and reviewed</b>, not "proven scam": it can be wrong and can be removed. A "Dispute or remove a label" link in the footer opens a form for that.</p>
<p><b>Best pair (separate tab, information only).</b> For the largest Solana tokens by 24h volume that have at least one eligible pool (plus SOL, one entry per ticker; a token with none is skipped and the next one takes its place) the tab lists each token's pools grouped by what it is paired with (USDC, USDT, SOL, other) and estimates the percent lost <b>if the size you pick were sold into that one pool</b>. The pool's fee comes first, then the price move your sale causes, worked out from how much of this token the pool holds (half the pool's value, or the reported amount when the split was checked and it is smaller). The fee is read from the pool's own DEX where Orca, Raydium or Meteora DLMM publish it (and the card says "base fee, can be higher" when the pool's fee moves with the market), otherwise from the pool's name when it shows a fee tier, otherwise <b>0.25% is assumed</b> and the card says so. Network fees and MEV are ignored and concentrated-liquidity pools can differ. Bands: under 1% Low, 1 to 3% Moderate, 3 to 10% High, 10% or more Very high. The tab also shows the size as a share of the pool's 24h volume, and warns when a pool's 24h volume is more than 100 times its value (wash trading or very fast turnover: the volume figure is unreliable); on venues where one market maker quotes its own inventory (HumidiFi, SolFi, ZeroFi and similar) that pattern is normal and the tab says "High turnover, typical of market-maker venues" instead. <b>Cheapest pool</b> = the lowest estimate at the chosen size among pools paired with USDC, USDT or SOL that carry no suspect-pool, lookalike-partner, unknown-partner or no-trading flag and are priced within __FAR__% of the median (a sale into any other token returns that token and needs a second swap). <b>Price out of line</b> = a pool of at least $__MINCMP__ whose price differs by more than __OOL__% from the liquidity-weighted median price of the token's pools (a reason to look closer: it can be a thin pool, a stale price or a fake pool). Under each headline the best single pool is shown next to <b>Jupiter route</b>: next to it, both as price impact against a $100 sale with fees left out (like for like), the best single pool and the route from Jupiter's Metis Swap API (nothing is swapped); a route that sells through several pools at once can be far lower, and the page says so only when it does. The Jupiter box compares each size with the $100 quote from the same API; it is kept apart from the single-pool estimates. This tab does not change any score. It is refreshed daily when the budget allows (it shares the daily CoinGecko budget with the main run), shows when its snapshot was read, is marked old after 48 hours and hidden after 7 days.</p>
<p>This page describes data. It is not advice and does not tell anyone to buy, sell or hold anything.</p>
""".replace("__FAR__", "10").replace("__MINCMP__", "10,000").replace("__OOL__", "2").replace("__CAP__", str(trustmeter.LOOKALIKE_CAP)).replace("__UNCHK__", str(trustmeter.UNCHECKED_CAP)).replace("__YOUNG__", str(trustmeter.YOUNG_POOL_DAYS)).replace("__THINUSD__", "{:,}".format(trustmeter.THIN_POOL_USD)).replace("__MCAP__", "{:,}".format(trustmeter.OTHER_SIDE_MIN_MCAP_USD)).replace("__TICKERS__", "USDT, USDC, SOL, JUP, BONK, WIF, JTO, PYTH, RAY, PYUSD, TRUMP, PUMP").replace("__TRUSTRULES__", trustmeter.rules_html())


def json_for_html(obj):
    s = json.dumps(obj, ensure_ascii=True, allow_nan=False, default=str)
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def write_html(rows, summary, path, mode, ttl_hours):
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    clean = []
    for r in rows:
        c = {}
        for k, v in r.items():
            c[k] = None if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))) else v
        clean.append(c)
    method = (METHOD_HTML.replace("__GAP__", str(int(GAP_FLAG))).replace("__LOSS__", str(int(LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(THIN_POOL_USD))).replace("__DROP__", str(abs(int(LIQ_DROP_FLAG)))))
    payload = {"rows": clean, "summary": summary,
               "meta": {"mode": mode, "generated": generated, "ttl_hours": ttl_hours,
                        "gap_flag": GAP_FLAG, "loss_flag": LOSS10K_FLAG}}
    out = (HTML_TEMPLATE.replace("__DISCLAIMER__", html.escape(DISCLAIMER))
           .replace("__ATTR__", ATTRIBUTION_URL).replace("__METHOD__", method)
           .replace("__GENERATED__", generated).replace("__PAYLOAD__", json_for_html(payload)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)


# ----------------------------------------------------------------------------------
# Snapshots (for "liquidity vs last snapshot")
# ----------------------------------------------------------------------------------
def load_previous_snapshot(snap_dir, today):
    if not os.path.isdir(snap_dir):
        return {}
    files = sorted(f for f in os.listdir(snap_dir) if f.endswith(".json") and f[:-5] < today)
    if not files:
        return {}
    try:
        with open(os.path.join(snap_dir, files[-1])) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_snapshot(snap_dir, today, rows):
    os.makedirs(snap_dir, exist_ok=True)
    data = {r["address"]: {"reserve": r["token_side_reserve_all_pools_usd"], "valuation": r["valuation_usd"]}
            for r in rows if r["token_side_reserve_all_pools_usd"]}
    with open(os.path.join(snap_dir, today + ".json"), "w") as f:
        json.dump(data, f)


# ----------------------------------------------------------------------------------
# Checks used by test mode (and unit tests)
# ----------------------------------------------------------------------------------
def run_checks(rows):
    problems = []
    if not rows:
        problems.append("no rows produced")
    for r in rows:
        for k in ("sell_1k_loss_pct_main", "sell_10k_loss_pct_main"):
            v = r.get(k)
            if v is not None and not (0 <= v <= 100):
                problems.append("%s out of range for %s: %r" % (k, r["symbol"], v))
        a, b = r.get("sell_1k_loss_pct_main"), r.get("sell_10k_loss_pct_main")
        if a is not None and b is not None and b < a:
            problems.append("10k loss smaller than 1k loss for " + r["symbol"])
        res, gap = r.get("token_side_reserve_all_pools_usd"), r.get("gap_ratio")
        if gap is not None and (res is None or res < MIN_USABLE_LIQUIDITY_USD):
            problems.append("gap computed from unusable reserve for %s (res=%r gap=%r)"
                            % (r["symbol"], res, gap))
    return problems


# ----------------------------------------------------------------------------------
# Lookalike alert (canonical mints from CoinGecko's own coin list)
# ----------------------------------------------------------------------------------
LOOKALIKE_SEARCH_SYMBOLS = ("USDT", "USDC")
COINS_LIST_TTL_S = 7 * 24 * 3600


def scan_lookalikes(api, rows, tokens, pools, search=True, listed_out=None):
    """Return (lookalike_rows, canonical). Each lookalike row is a screener row plus why it was flagged.
    If `listed_out` is a set it is filled with every Solana mint CoinGecko lists (used to tell a real asset from an unknown one)."""
    try:
        coins = api.get("/coins/list", {"include_platform": "true"}, ttl=COINS_LIST_TTL_S)
    except PvpError as e:
        print("Lookalike scan: coin list unavailable (%s); using built-in canonical mints." % e)
        coins = []
    canonical, listed = lookalike.canonical_from_coins_list(coins)
    if listed_out is not None:
        listed_out.update(listed)
    known = {r["address"]: r for r in rows}
    extra_mints = []
    if search:
        for sym in LOOKALIKE_SEARCH_SYMBOLS:
            try:
                resp = api.get("/onchain/search/pools", {"query": sym, "network": NETWORK, "include": "base_token,quote_token"})
            except PvpError as e:
                print("Lookalike search for %s skipped: %s" % (sym, e))
                continue
            for t in resp.get("included", []):
                if t.get("type") != "token":
                    continue
                a = t.get("attributes") or {}
                m = a.get("address")
                if m and m not in known and m not in extra_mints and lookalike.classify(
                        a.get("symbol"), a.get("name"), m, canonical, listed):
                    extra_mints.append(m)
    extra_rows = []
    if extra_mints:
        try:
            et, ep = fetch_token_batches(api, extra_mints[:30])
            extra_rows = build_rows(et, ep)
        except PvpError as e:
            print("Lookalike detail fetch skipped: %s" % e)
    out = []
    for r, is_extra in [(r, False) for r in rows] + [(r, True) for r in extra_rows]:
        c = lookalike.classify(r.get("symbol"), r.get("name"), r["address"], canonical, listed)
        if c:
            x = dict(r)
            x.update(c)
            x["_extra"] = is_extra
            out.append(x)
    out.sort(key=lambda x: (-x["severity"], -(x.get("valuation_usd") or 0)))
    return out, canonical


# ----------------------------------------------------------------------------------
# Wallet check
# ----------------------------------------------------------------------------------
def check_wallet(api, rpc, owner, label="", max_mints=1500, known_tokens=None, known_pools=None):
    lamports, amounts, n_acc, n_empty = wallet.read_holdings(rpc, owner)
    mints = wallet.prioritize(amounts, lamports)   # native SOL first, then the largest balances
    skipped = mints[max_mints:]
    mints = mints[:max_mints]
    tokens, pools = {}, {}
    todo = []
    for m in mints:
        if known_tokens and m in known_tokens:
            tokens[m] = known_tokens[m]
        else:
            todo.append(m)
    if todo:
        t2, p2 = fetch_token_batches(api, todo)
        tokens.update(t2)
        pools.update(p2)
    if known_pools:
        for k, v in known_pools.items():
            pools.setdefault(k, v)
    rows = build_rows(tokens, pools)
    res = wallet.score_wallet(owner, lamports, {m: amounts[m] for m in amounts if m in mints}, tokens,
                              {r["address"]: r for r in rows}, n_acc, n_empty,
                              datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
    res["label"] = label
    res["not_priced_over_limit"] = len(skipped)
    return res


def save_wallet(wallets_dir, res):
    os.makedirs(wallets_dir, exist_ok=True)
    with open(os.path.join(wallets_dir, res["owner"] + ".json"), "w") as f:
        json.dump(res, f, indent=1, default=str)
    cols = ["symbol", "name", "mint", "amount", "price_usd", "paper_usd", "reserve_usd", "pocket_usd",
            "loss_pct", "loss_1k_pct", "status", "flags"]
    with open(os.path.join(wallets_dir, res["owner"] + ".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for h in res["holdings"]:
            w.writerow(["" if h.get(c) is None else csv_safe(h.get(c)) for c in cols])


def load_wallets(wallets_dir):
    out = []
    if not os.path.isdir(wallets_dir):
        return out
    for fn in sorted(os.listdir(wallets_dir)):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(wallets_dir, fn)) as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                pass
    out.sort(key=lambda w: (w.get("order", 99), -(w.get("paper_usd") or 0)))
    return out


BLINK_KEYS = ("address", "symbol", "valuation_usd", "token_side_reserve_all_pools_usd", "gap_ratio",
              "sell_1k_loss_pct_main", "sell_10k_loss_pct_main", "flags",
              "unstable", "reserve_min", "reserve_max", "days_seen", "gap_min", "gap_max",
              # inputs of the liquidity trust meter (trustmeter.py)
              "circular_tvl", "main_pool_other_real", "main_pool_other_is_lookalike", "main_pool_token_side_usd", "pool_age_days")


def pools_headline(x):
    """Headline for 'token held in its pools'. UNSTABLE numbers lead with the lowest daily reading and the range,
    never the latest reading on its own (a single day's reading for these tokens can be off by orders of magnitude)."""
    if x.get("unstable") and x.get("reserve_min") is not None and x.get("reserve_max"):
        lo, last = _usd2(x["reserve_min"]), _usd2(x.get("token_side_reserve_all_pools_usd"))
        return "as little as %s" % lo, "range %s to %s over %d daily runs, %s" % (
            lo, _usd2(x["reserve_max"]), x.get("days_seen") or 0, "the latest reading is at the low end" if (x.get("token_side_reserve_all_pools_usd") or 0) <= 1.05 * x["reserve_min"] else "latest " + last)
    return _usd2(x.get("token_side_reserve_all_pools_usd")), ""


README_START = "<!-- AUTO:FINDINGS START (rewritten by `make live` from the published page data; do not edit by hand) -->"
README_END = "<!-- AUTO:FINDINGS END -->"
SITE = "https://sl6an2165.github.io/paper-vs-pocket/"


def _dubai(utc_str):
    """'2026-12-07 14:41' (UTC) -> ('7 Dec 2026, 18:41 Dubai time (UTC+4)', '14:41 UTC')."""
    from datetime import datetime as _dt, timedelta as _td
    try:
        x = _dt.strptime(utc_str[:16], "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return utc_str, utc_str
    d = x + _td(hours=4)
    return "%d %s %d, %s Dubai time (UTC+4)" % (d.day, d.strftime("%b"), d.year, d.strftime("%H:%M")), x.strftime("%H:%M") + " UTC"


def _short_mint(a):
    return (a[:6] + "\u2026" + a[-5:]) if a and len(a) > 12 else (a or "")


def _scripts(letters):
    out = []
    for s in letters or []:
        parts = str(s).split(" ", 2)
        name = parts[2] if len(parts) > 2 else str(s)
        script = name.split(" ")[0].capitalize()
        if script not in out:
            out.append(script)
    return out


def trust_phrase(payload, x):
    """'Liquidity trust meter (0/100, Very high concern)' for the README tour; the same score the page and the Blink show."""
    s = trustmeter.score_for(payload, x)
    return ("Liquidity trust meter (%d/100, %s%s)" % (s["score"], s["band"], ", unchecked on-chain" if s["unchecked"] else "")) if s["scored"] else "Liquidity trust meter (not scored)"


def trust_cell(payload, x):
    s = trustmeter.score_for(payload, x)
    if not s["scored"]:
        return ""
    moved = "; ".join("%s %s%d" % (i["label"].lower(), trustmeter.MINUS, -i["points"]) for i in s["items"] if i["points"] < 0)
    return "**Liquidity trust %d/100 (%s%s)**%s." % (s["score"], s["band"], ", unchecked on-chain" if s["unchecked"] else "", (": " + moved) if moved else "")


def readme_findings(payload):
    """Markdown for the README tour + 'What it found', built from the same payload the page embeds."""
    meta = payload.get("meta") or {}
    lk = sorted(payload.get("lookalikes") or [], key=lambda x: (-(x.get("severity") or 0), -(x.get("valuation_usd") or 0)))
    cases = payload.get("cases") or []
    trust = payload.get("trust") or {}
    wallets = payload.get("wallets") or []
    dub, utc = _dubai(meta.get("generated") or "")
    stamp = "%s / %s" % (dub, utc)
    L = [README_START, "", "## 30-second tour (figures from the live page, snapshot %s)" % stamp, ""]
    n = 1
    if lk:
        x = lk[0]
        head, sub = pools_headline(x)
        L.append("%d. **A token worth %s on paper with %s in its pools%s:** [open the card](%s#token=%s). The ticker reads as %s but is not CoinGecko's canonical %s mint. The card leads with its %s, then shows the gap, the day-to-day range, the UNSTABLE / CIRCULAR TVL labels, on-chain red flags, and a GeckoTerminal link on every number." % (
            n, _usd2(x.get("valuation_usd")), head, (" (UNSTABLE: %s)" % sub) if sub else "", SITE, x["address"], x.get("looks_like") or "a major asset", x.get("looks_like") or "asset",
            trust_phrase(payload, x)))
        n += 1
    elif cases:
        c = cases[0]
        L.append("%d. **%s: %s on paper, %s in its pools:** [open the card](%s#token=%s)." % (n, c.get("symbol"), _usd2(c.get("valuation_usd")), _usd2(c.get("token_side_reserve_all_pools_usd")), SITE, c["address"]))
        n += 1
    if wallets:
        w = wallets[0]
        lab = (w.get("label") or _short_mint(w.get("owner"))).replace(" (public)", "")
        L.append("%d. **A real wallet, paper vs pocket:** [%s](%s#wallet=%s) holds %s on paper, with about %s estimated if it sold into the pools (saved check, %s). Tick \"Exclude native SOL\" to see the rest." % (
            n, lab, SITE, w["owner"], _usd2(w.get("paper_usd")), _usd2(w.get("pocket_usd")), _dubai(w.get("generated", ""))[0]))
        n += 1
    if lk:
        L.append("%d. **Fake \"USDT\" tickers:** [the lookalike alert](%s#lookalike) lists %d token%s whose ticker reads as a major stablecoin but whose mint is not the canonical one." % (
            n, SITE, len(lk), "" if len(lk) == 1 else "s"))
    else:       # 11 Dec 2026: say what "none" covers, and point at the pinned watchlist
        import watchlist as watchlist_mod
        wl = payload.get("watchlist") if payload.get("watchlist") is not None else watchlist_mod.load()
        L.append("%d. **Fake \"USDT\" tickers:** none among this run's top %d tokens by volume; [the lookalike alert](%s#lookalike) keeps a watchlist of %d mint%s detected as lookalikes on earlier runs, with when and why." % (
            n, len(payload.get("rows") or []), SITE, len(wl), "" if len(wl) == 1 else "s"))
    L += ["", "## What it found (live page snapshot %s)" % stamp, "",
          "The page is rebuilt from a live CoinGecko run each day, and this block is rewritten from the same data. Every number on the page links to GeckoTerminal so you can check it.", "",
          "| Case | On paper | Token held in all its pools | What else the data shows |", "|---|---|---|---|"]

    def rng(x):
        if (x.get("days_seen") or 0) >= 2 and x.get("reserve_min") is not None:
            s = "its pool liquidity ranged %s to %s over %d daily runs" % (_usd2(x["reserve_min"]), _usd2(x["reserve_max"]), x["days_seen"])
            if x.get("reserve_range_x"):
                s += " (%s)" % _xx(x["reserve_range_x"])
            return s
        return ""

    def labels(x):
        out = []
        if x.get("unstable"):
            out.append("**UNSTABLE**")
        if x.get("circular_tvl") or "CIRCULAR TVL" in (x.get("flags") or ""):
            out.append("**CIRCULAR TVL**")
        return [" + ".join(out)] if out else []

    seen = set()
    table = []
    for x in lk[:2]:
        sc = _scripts(x.get("letters"))
        desc = "\"%s\" `%s`: reads as %s%s, not the canonical mint" % (x.get("symbol"), _short_mint(x["address"]), x.get("looks_like"), (", uses " + ", ".join(sc) + " letters") if sc else "")
        extra = labels(x)
        extra += list(x.get("circular_reasons") or [])
        r = rng(x)
        if r:
            extra.append(r)
        t = trust.get(x["address"]) or {}
        extra += [f.rstrip(".") for f in (t.get("red_flags") or [])[:2]]
        if x.get("gap_days_1000"):
            extra.append("gap above 1,000\u00d7 on %d of %d days" % (x["gap_days_1000"], x.get("days_seen") or 0))
        table.append((desc, x, extra))
        seen.add(x["address"])
    groups = {}
    for c in cases:
        if c["address"] in seen:
            continue
        groups.setdefault((c.get("symbol"), c.get("name")), []).append(c)
    for (sym, name), cs in groups.items():
        c = cs[0]
        desc = "%s `%s`%s" % (sym, _short_mint(c["address"]), (" (an unrelated Solana token that shares the name)" if (sym or "").upper() == "MONERO" else ""))
        if len(cs) > 1:
            desc += "; %d other mint%s share%s this name" % (len(cs) - 1, "" if len(cs) == 2 else "s", "s" if len(cs) == 2 else "")
        extra = labels(c)
        for rs in (c.get("circular_reasons") or []):
            extra.append(rs)
        r = rng(c)
        if r:
            extra.append(r)
        table.append((desc, c, extra))
    for desc, x, extra in table:
        basis = "FDV" if x.get("valuation_basis") == "fdv" else "market cap"
        parts = [e.rstrip(".") for e in extra if e]
        cell = " ".join((e + ":" if e.startswith("**") else e[0].upper() + e[1:] + ".") for e in parts)
        tp = trust_cell(payload, x)
        if tp:
            cell = tp + (" " + cell if cell else "")
        head, sub = pools_headline(x)
        L.append("| %s | **%s** (%s) | **%s**%s | %s |" % (desc, _usd2(x.get("valuation_usd")), basis, head, (" (%s)" % sub) if sub else "", cell))
    n_rows = len(payload.get("rows") or [])
    L += ["", "Liquidity trust is a rule-based 0\u2013100 data-quality score (100 minus listed deductions). Lookalike mints are capped at %d (red band). Liquidity earns no credit next to another lookalike, a circular TVL, a thin or under-7-day-old pool, or an unknown asset. On-chain checks (mint/freeze authority, top holders) ran on %d of %d tokens this run; the rest are marked unchecked and cannot score above %d (Mixed), except SOL, USDC and USDT. Only 12 canonical tickers are checked for lookalikes. The points table is in [METHODOLOGY.md](METHODOLOGY.md#liquidity-trust-meter). %s" % (
        trustmeter.LOOKALIKE_CAP, meta.get("trust_checked") if meta.get("trust_checked") is not None else len(trust), n_rows, trustmeter.UNCHECKED_CAP, trustmeter.DISCLAIMER)]
    if trust:
        nf = sum(1 for v in trust.values() if v.get("red_flags"))
        mint_a = sum(1 for v in trust.values() if any("Mint authority still set" in f for f in v.get("red_flags") or []))
        frz_a = sum(1 for v in trust.values() if any("Freeze authority still set" in f for f in v.get("red_flags") or []))
        L += ["", "On-chain trust signals: %d lookalike and case-file tokens were checked. **%d show at least one red flag**. Mint authority still set: %d. Freeze authority still set: %d. Holder concentration comes from Solana RPC or, when it rate-limits, CoinGecko's onchain token info." % (len(trust), nf, mint_a, frz_a)]
    for w in wallets[:1]:
        lab = (w.get("label") or "").replace(" (public)", "")
        sol_p, sol_k = w.get("sol_paper_usd") or 0, w.get("sol_pocket_usd") or 0
        L += ["", "Wallet check on **%s** (`%s`, saved check %s): **%s on paper vs about %s estimated if each holding were sold into its pools (%s)**. Leave out its native SOL and it's %s on paper vs about %s. %s of its %s tokens have no CoinGecko price." % (
            lab, w.get("owner"), _dubai(w.get("generated", ""))[0], _usd2(w.get("paper_usd")), _usd2(w.get("pocket_usd")),
            ("%.0f%%" % w["kept_pct"]) if w.get("kept_pct") is not None else "n/a",
            _usd2((w.get("paper_usd") or 0) - sol_p), _usd2((w.get("pocket_usd") or 0) - sol_k),
            "{:,}".format(w.get("unpriced") or 0), "{:,}".format(w.get("mints_held") or 0))]
    unr, circ = [], []
    for x in lk + cases:
        for lst, key in ((unr, "unstable"), (circ, "circular_tvl")):
            if (x.get(key) or (key == "circular_tvl" and "CIRCULAR TVL" in (x.get("flags") or ""))) and not any(y["address"] == x["address"] for y in lst):
                lst.append(x)
    note = "**An honest note on unstable numbers.** "
    def nm(x):
        return "%s `%s`" % (x.get("symbol"), _short_mint(x["address"]))
    if unr:
        parts = []
        for x in unr[:4]:
            s = nm(x)
            if (x.get("days_seen") or 0) >= 2 and x.get("reserve_min") is not None:
                s += " (pool liquidity %s to %s over %d runs%s)" % (_usd2(x["reserve_min"]), _usd2(x["reserve_max"]), x["days_seen"], ", " + _xx(x["reserve_range_x"]) if x.get("reserve_range_x") else "")
            parts.append(s)
        note += "UNSTABLE this snapshot (largest daily reading of pool liquidity at least %d\u00d7 the smallest): %s. " % (UNSTABLE_RANGE_X, "; ".join(parts))
    if circ:
        note += "CIRCULAR TVL, a separate label (the main pool's TVL is priced by the token's own price): %s. " % ", ".join(nm(x) for x in circ[:5])
    note += "CoinGecko reports pool liquidity in dollars, and for thin or self-paired pools that dollar value can swing by orders of magnitude from one day to the next. We do not hide those days: we show the range and rank the case file by gaps that held on two or more days."
    L += ["", note]
    L += ["", "These numbers describe public data at one moment. A gap or a red flag is a reason to look closer, not proof that anyone did anything wrong.", "", README_END]
    return "\n".join(L)


def update_readme(readme_path, payload):
    """Replace the marked block in README.md. Returns True if the file changed."""
    try:
        with open(readme_path, encoding="utf-8") as f:
            t = f.read()
    except OSError:
        return False
    if README_START not in t or README_END not in t:
        return False
    a, b = t.index(README_START), t.index(README_END) + len(README_END)
    new = t[:a] + readme_findings(payload) + t[b:]
    if new == t:
        return False
    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(new)
    return True



def write_blink_data(path, rows, looks, trust_res, meta):
    """Small public JSON for the hosted Blink (Worker), published next to the page so the Worker never needs a redeploy.

    Same numbers as the page, only the fields the Blink answer uses. Contains no secrets."""
    def slim(r):
        return {k: r.get(k) for k in BLINK_KEYS}
    data = {"generated": meta.get("generated", ""),
            "rows": [slim(r) for r in rows],
            "lookalikes": [dict(slim(r), looks_like=r.get("looks_like"), letters=r.get("letters") or []) for r in looks],   # display only: the Blink text names what the ticker imitates
            "trust": {m: {"red_flags": v.get("red_flags") or [], "mint_authority_set": v.get("mint_authority_set"),
                          "freeze_authority_set": v.get("freeze_authority_set"), "top10_pct": v.get("top10_pct")}
                      for m, v in (trust_res or {}).items()
                      if v.get("red_flags") or v.get("mint_authority_set") is not None or v.get("freeze_authority_set") is not None}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"), default=str)


# ----------------------------------------------------------------------------------
# Daily history (history/YYYY-MM-DD.csv) and the per-token series for the page
# ----------------------------------------------------------------------------------
def write_history(history_dir, today, rows):
    os.makedirs(history_dir, exist_ok=True)
    write_csv(rows, os.path.join(history_dir, today + ".csv"))


def load_history(history_dir, mints=None):
    series = {}
    if not os.path.isdir(history_dir):
        return series
    for fn in sorted(os.listdir(history_dir)):
        if not fn.endswith(".csv"):
            continue
        date = fn[:-4]
        with open(os.path.join(history_dir, fn), encoding="utf-8") as f:
            for r in csv.DictReader(f):
                m = r.get("address")
                if mints is not None and m not in mints:
                    continue
                series.setdefault(m, []).append({
                    "date": date, "gap": fnum(r.get("gap_ratio")),
                    "reserve": fnum(r.get("token_side_reserve_all_pools_usd")),
                    "valuation": fnum(r.get("valuation_usd")), "loss10k": fnum(r.get("sell_10k_loss_pct_main"))})
    return series


UNSTABLE_RANGE_X = 50.0      # token-side liquidity whose largest daily reading is 50x or more its smallest is not a stable number
CIRCULAR_QUOTE_SHARE = 0.001  # main pool where the other side is under 0.1% of TVL: TVL is priced by the token itself


def add_stability(rows, history):
    """Mark numbers a skeptic should not lean on, using every daily run so far. Two separate labels:

    UNSTABLE: the largest daily reading of token-side liquidity is 50x or more the smallest (zero readings ignored).
    CIRCULAR TVL: the main pool's reported TVL is almost all the token itself (its other side is under 0.1%),
    so the pool's dollar value comes from the token's own price. This says nothing about day-to-day movement,
    so it does not set `unstable`; `circular_tvl` is its own field.
    """
    for r in rows:
        series = [p for p in (history or {}).get(r["address"], []) if p.get("reserve") is not None]
        res = [p["reserve"] for p in series]
        gaps = [p["gap"] for p in series if p.get("gap") is not None]
        r["days_seen"] = len(series)
        r["gap_days_1000"] = sum(1 for g in gaps if g >= 1000)
        r["reserve_min"] = min(res) if res else None
        r["reserve_max"] = max(res) if res else None
        r["gap_min"] = min(gaps) if gaps else None
        r["gap_max"] = max(gaps) if gaps else None
        reasons, circular = [], []
        pos = [x for x in res if x > 0]
        ratio = (max(pos) / min(pos)) if len(pos) >= 2 else None
        r["reserve_range_x"] = ratio
        if ratio is not None and ratio >= UNSTABLE_RANGE_X:
            reasons.append("token-side liquidity ranged %s to %s (%s) over %d daily runs" % (
                _usd(min(pos)), _usd(max(pos)), _xx(ratio), len(res)))
        tvl, quo = r.get("main_pool_tvl_usd"), r.get("main_pool_quote_side_usd")
        if tvl and tvl >= 1e5 and quo is not None and quo < CIRCULAR_QUOTE_SHARE * tvl:
            circular.append("its main pool's %s TVL is almost all the token itself (other side %s), "
                            "so that TVL is priced by the token's own price" % (_usd(tvl), _usd(quo)))
        r["unstable"] = bool(reasons)
        r["unstable_reasons"] = reasons
        r["circular_tvl"] = bool(circular)
        r["circular_reasons"] = circular
        fl = [f for f in (r.get("flags") or "").split(" | ") if f]
        if len(reasons) and any("ranged" in x for x in reasons) and "UNSTABLE" not in fl:
            fl.append("UNSTABLE")
        if circular and "CIRCULAR TVL" not in fl:
            fl.append("CIRCULAR TVL")
        r["flags"] = " | ".join(fl)
    return rows


def mark_other_side_lookalike(rows, looks):
    """Set `main_pool_other_is_lookalike` when the other token in a row's main pool is itself a flagged lookalike.

    Then the pool's dollar TVL is priced by a lookalike's own price, and the other side is not money a seller could receive.
    Example: the 8dusxw lookalike-USDT's main pool is 8dusxw / 6FUsoD, both fake "USDT" mints.
    A lookalike that pairs with itself (SAME-ASSET POOL) does not count."""
    lk = {x["address"] for x in looks or []}
    for r in rows:
        o = r.get("main_pool_other_mint") or ""
        r["main_pool_other_is_lookalike"] = bool(o and o != r.get("address") and o in lk)
    return rows


def other_side_mcaps(api, other_mints, listed, known_rows):
    """Market cap (USD) of each pool-partner mint that is a CoinGecko-listed token other than SOL/USDC/USDT.
    Tokens already analysed use their own valuation; the rest come from one /coins/markets call (skipped on failure)."""
    out = {r["address"]: r["valuation_usd"] for r in known_rows if r.get("address") in other_mints and r.get("valuation_usd")}
    need = {listed[m][0]: m for m in other_mints if m in listed and m not in out and m not in trustmeter.CORE_REAL_MINTS}
    if need and api is not None:
        try:
            resp = api.get("/coins/markets", {"vs_currency": "usd", "ids": ",".join(sorted(need)), "per_page": 250})
        except PvpError as e:
            print("Pool-partner market caps skipped: %s" % e)
            resp = []
        for c in resp if isinstance(resp, list) else []:
            m = need.get(c.get("id"))
            if m and fnum(c.get("market_cap")):
                out[m] = fnum(c.get("market_cap"))
    return out


def real_other_side_mints(listed, mcaps):
    """Pool partners that count as a real asset: wrapped SOL, USDC, USDT, or a CoinGecko-listed Solana token whose market cap is at
    least trustmeter.OTHER_SIDE_MIN_MCAP_USD. A listed token with no known market cap does not count."""
    real = set(trustmeter.CORE_REAL_MINTS)
    real.update(m for m in listed if (mcaps.get(m) or 0) >= trustmeter.OTHER_SIDE_MIN_MCAP_USD)
    return real


def mark_other_side_real(rows, looks, real_mints, have_list=True):
    """Set `main_pool_other_real`: True when the other token in the main pool is a real asset (see real_other_side_mints: SOL, USDC,
    USDT or a CoinGecko-listed Solana token above a minimum market cap) and is not itself a lookalike; False when it is not; None when the pool's other side is unknown.
    The liquidity trust meter only credits liquidity when this is True (see trustmeter.py)."""
    lk = {x["address"] for x in looks or []}
    for r in rows:
        o = r.get("main_pool_other_mint") or ""
        if not o:
            r["main_pool_other_real"] = None
        elif o in real_mints and o not in lk and o != r.get("address"):
            r["main_pool_other_real"] = True
        else:
            r["main_pool_other_real"] = False if (have_list or o in lk or o == r.get("address")) else None
    return rows


def _xx(v):
    if v is None:
        return "n/a"
    if v >= 1e6:
        return "%.1fM\u00d7" % (v / 1e6)
    if v >= 1e3:
        return "%.1fk\u00d7" % (v / 1e3)
    return "%.1f\u00d7" % v                   # one decimal, so a 99.6x swing never reads "100x"


def _usd(v):
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if a >= div:
            return "$%.1f%s" % (v / div, suf)
    return "$%.2f" % v


def _usd2(v):
    """Same rounding as the page's usd(): 2 decimals for M/B/T, 1 for k."""
    if v is None:
        return "n/a"
    a = abs(v)
    if a >= 1e12:
        return "$%.2fT" % (v / 1e12)
    if a >= 1e9:
        return "$%.2fB" % (v / 1e9)
    if a >= 1e6:
        return "$%.2fM" % (v / 1e6)
    if a >= 1e3:
        return "$%.1fk" % (v / 1e3)
    if a >= 1 or a == 0:
        return "$%.2f" % v
    return "$%.3g" % v


def pools_by_mint(pools):
    out = {}
    for pid, p in (pools or {}).items():
        addr = (p.get("attributes") or {}).get("address") or mint_of(pid)
        rel = p.get("relationships", {})
        for side in ("base_token", "quote_token"):
            m = mint_of(rel.get(side, {}).get("data", {}).get("id"))
            if m and addr:
                out.setdefault(m, set()).add(addr)
    return out


def read_dotenv(path):
    """Minimal .env reader (KEY=VALUE lines). Values are never printed. .env is git-ignored."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip().replace("export ", "")] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def parse_wallet_arg(v):
    addr, _, label = v.partition("=")
    return addr.strip(), label.strip()


def main(argv=None):
    """Runs the tool; with --calls-ledger the call count is written however the run ends."""
    del _LIVE_APIS[:]
    _TRACKING[0] = True
    state = {}
    try:
        return _main(argv, state)
    finally:
        _TRACKING[0] = False
        if state.get("ledger"):
            rec = write_calls_ledger(state["ledger"], state.get("budget", DAILY_COINGECKO_BUDGET))
            print("CoinGecko calls this run: main %d + Best pair %d = %d (allowed today: %d)"
                  % (rec["main"], rec["pairs"], rec["total"], rec["daily_budget"]))


def _main(argv, state):
    ap = argparse.ArgumentParser(description="Paper vs Pocket: Solana exit-liquidity screener")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true", help="run on the saved synthetic sample (no key, no network)")
    mode.add_argument("--demo", action="store_true",
                      help="rebuild the page offline from recorded real CoinGecko and RPC responses (no key)")
    mode.add_argument("--live", action="store_true", help="call the CoinGecko API (needs %s)" % KEY_ENV)
    ap.add_argument("--pages", type=int, default=10, help="pages of top pools to read, 20 pools each, max 10 (default 10)")
    ap.add_argument("--top", type=int, default=60, help="how many tokens to analyse (default 60)")
    ap.add_argument("--min-pool-tvl", type=float, default=DEFAULT_MIN_POOL_TVL,
                    help="skip discovery pools with TVL below this USD amount (default 1000)")
    ap.add_argument("--include-trending", action="store_true", help="also read Solana trending pools (1 call)")
    ap.add_argument("--include-new", action="store_true", help="also read Solana new pools (1 call)")
    ap.add_argument("--no-lookalike", action="store_true", help="skip the lookalike scan (saves up to 4 calls)")
    ap.add_argument("--wallet", action="append", default=[], metavar="ADDRESS[=LABEL]",
                    help="also check this Solana wallet (read-only); repeatable")
    ap.add_argument("--wallet-max-mints", type=int, default=1500, help="max tokens to price per wallet (30 per call)")
    ap.add_argument("--rpc", default=default_rpc(), help="Solana JSON-RPC URL (default: the SOLANA_RPC_URL environment variable if set, else the public mainnet RPC)")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and fetch fresh data")
    ap.add_argument("--cache-hours", type=float, default=DEFAULT_CACHE_TTL_S / 3600.0, help="cache lifetime in hours")
    ap.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS_PER_RUN, help="max API calls in one run")
    ap.add_argument("--monthly-cap", type=int, default=DEFAULT_MONTHLY_CAP, help="our own monthly call cap")
    ap.add_argument("--out", default=os.path.join(HERE, "report"), help="folder for results.csv and index.html")
    ap.add_argument("--site", default=None,
                    help="also write the public page here (live default: docs/index.html for GitHub Pages)")
    ap.add_argument("--fixtures", default=os.path.join(HERE, "fixtures"))
    ap.add_argument("--recorded", default=os.path.join(HERE, "fixtures", "recorded"))
    ap.add_argument("--cache-dir", default=os.path.join(HERE, "cache_data"))
    ap.add_argument("--snapshots", default=os.path.join(HERE, "snapshots"))
    ap.add_argument("--history", default=None, help="folder for daily CSVs (live default: history/)")
    ap.add_argument("--no-trust", action="store_true", help="skip the on-chain trust signals (mint/freeze authority, holders, Pyth)")
    ap.add_argument("--trust-limit", type=int, default=15, help="max tokens to read trust signals for (3 RPC calls each)")
    ap.add_argument("--trust-online", action="store_true", help=argparse.SUPPRESS)  # demo: record trust signals into fixtures
    ap.add_argument("--proxy-url", default=os.environ.get("PVP_PROXY_URL", ""),
                    help="URL of the deployed keyless proxy (worker/); the page then checks any wallet with no key")
    ap.add_argument("--no-outside", action="store_true", help="skip the outside lists (Jupiter chips); CoinGecko-list and community chips stay")
    ap.add_argument("--reports", default=os.path.join(HERE, "community_reports.json"), help="hand-curated community_reports.json")
    ap.add_argument("--pairs", action=argparse.BooleanOptionalAction, default=True,
                    help="live: build the Best pair tab (ON by default since 10 Dec 2026; --no-pairs turns it off; own CoinGecko cap, see --pairs-max-calls)")
    ap.add_argument("--daily-budget", type=int, default=DAILY_COINGECKO_BUDGET,
                    help="live: CoinGecko calls this run may still make today (main run + Best pair); can only lower DAILY_COINGECKO_BUDGET. "
                         "The scheduled workflow passes what is left after today's earlier runs")
    ap.add_argument("--calls-ledger", default=None, metavar="PATH",
                    help="live: write this run's CoinGecko call count (main, pairs, total) as JSON to PATH on every exit, including failures")
    ap.add_argument("--pairs-max-calls", type=int, default=25, help="CoinGecko call cap for the Best pair run alone (default 25: up to 20 pool lists + up to 4 checks = 24, 1 spare)")
    ap.add_argument("--pairs-tokens", type=int, default=20, help="tokens in the Best pair tab (by 24h volume, plus SOL)")
    ap.add_argument("--no-pairs-jupiter", action="store_true", help="skip the Jupiter (Metis) routed-quote comparison in the Best pair tab")
    ap.add_argument("--no-pairs-fees", action="store_true", help="skip the on-chain pool-fee reads (Orca, Raydium and Meteora DLMM pool accounts via Solana RPC, about 3 calls, not CoinGecko's) in the Best pair tab: every fee is then the one in the pool's name or the assumed 0.25%%")
    ap.add_argument("--pairs-fixture", default=os.path.join(HERE, "fixtures", "pairs", "pairs.json"), help="demo: recorded Best pair payload")
    ap.add_argument("--wallets-dir", default=None, help="folder for saved wallet checks (default wallets/)")
    args = ap.parse_args(argv)
    budget = max(0, min(args.daily_budget, DAILY_COINGECKO_BUDGET))     # can lower the daily budget, never raise it
    state["ledger"], state["budget"] = args.calls_ledger, budget
    args.pages = max(1, min(10, args.pages))   # Demo plan: pagination beyond 10 pages needs a paid plan
    os.makedirs(args.out, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    meta_extra = {}
    wallets_dir = args.wallets_dir or (os.path.join(HERE, "wallets") if not args.test else None)
    history_dir = args.history or (os.path.join(HERE, "history") if not args.test else None)

    try:
        if args.test:
            api = FixtureApi(args.fixtures)
            modename = "test"
            previous = {}
            rpc = None
        elif args.demo:
            if not os.path.isdir(args.recorded):
                raise PvpError("No recorded responses in %s" % args.recorded)
            api = LiveApi(None, args.recorded, offline=True, max_calls=0)
            rpc = wallet.Rpc(args.rpc, cache_dir=args.recorded, offline=True)
            modename = "demo"
            previous = {}
            try:
                with open(os.path.join(args.recorded, "manifest.json")) as f:
                    man = json.load(f)
                meta_extra["source_snapshot"] = man.get("snapshot", "")
                args.pages = man.get("pages", args.pages)
                args.top = man.get("top", args.top)
                args.include_trending = man.get("include_trending", args.include_trending)
                args.wallet = args.wallet or man.get("wallets", [])
                previous = man.get("previous", {}) or {}
            except (OSError, ValueError):
                pass
        else:
            key = os.environ.get(KEY_ENV, "").strip() or read_dotenv(os.path.join(HERE, ".env")).get(KEY_ENV, "").strip()
            if not key:
                print("The environment variable %s is not set, so I cannot call CoinGecko.\n"
                      "Use --test or --demo to try the tool without a key, or see README.md step 3." % KEY_ENV)
                return 2
            if main_call_limit(args.max_calls, budget) < args.max_calls:
                print("--max-calls %d is above the CoinGecko budget left today (%d); the main run is held to %d."
                      % (args.max_calls, budget, main_call_limit(args.max_calls, budget)))
            api = LiveApi(key, args.cache_dir, ttl=args.cache_hours * 3600, max_calls=main_call_limit(args.max_calls, budget),
                          monthly_cap=args.monthly_cap, refresh=args.refresh)
            rpc = wallet.Rpc(args.rpc, cache_dir=args.cache_dir)
            modename = "live"
            previous = load_previous_snapshot(args.snapshots, today)
        mints = discover_tokens(api, args.pages, args.include_trending, args.include_new, args.top,
                               args.min_pool_tvl)
        if not mints:
            raise PvpError("No tokens found in the pool lists.")
        tokens, pools = fetch_token_batches(api, mints)
        pool_sources = mainpool.apply_main_pool_overrides(api, tokens, pools)
        rows = build_rows(tokens, pools, previous, sources=pool_sources)
        listed_mints = {}
        if args.no_lookalike:
            looks, canonical = [], dict(lookalike.FALLBACK_CANONICAL)
        else:
            looks, canonical = scan_lookalikes(api, rows, tokens, pools, search=not args.test, listed_out=listed_mints)
        trust_res = {}
        if not args.no_trust and modename != "test":
            trust_offline = modename == "demo" and not args.trust_online
            trust_dir = args.recorded if modename == "demo" else args.cache_dir
            trpc = wallet.Rpc(args.rpc, cache_dir=trust_dir, ttl=(10 ** 12 if modename == "demo" else trust.TRUST_TTL_S),
                              offline=trust_offline)
            tapi = api
            if modename == "demo" and args.trust_online:
                k = os.environ.get(KEY_ENV, "").strip()
                tapi = LiveApi(k, args.recorded, ttl=10 ** 12, max_calls=40) if k else None
            trust_res = trust.scan(trpc, rows, looks, pools_by_mint(pools), cache_dir=trust_dir,
                                   offline=trust_offline, limit=args.trust_limit, api=tapi)
        wallets_now = []
        for i, w in enumerate(args.wallet):
            addr, label = parse_wallet_arg(w)
            if rpc is None:
                break
            try:
                res = check_wallet(api, rpc, addr, label, args.wallet_max_mints, tokens, pools)
                res["order"] = i
                wallets_now.append(res)
                print("Wallet %s: paper $%.2f, pocket $%.2f (%s tokens, %s priced)" % (
                    addr, res["paper_usd"], res["pocket_usd"], res["mints_held"], res["priced"]))
            except (PvpError, wallet.WalletError) as e:
                print("Wallet %s skipped: %s" % (addr, e))
    except PvpError as e:
        print("ERROR: %s" % e)
        return 1

    problems = run_checks(rows)
    write_csv(rows, os.path.join(args.out, "results.csv"))
    summary = summarize(rows)
    if modename == "live":
        save_snapshot(args.snapshots, today, rows)
        if history_dir:
            write_history(history_dir, today, rows + [x for x in looks if x.get("_extra")])
        for res in wallets_now:
            save_wallet(wallets_dir, res)
    all_wallets = {w["owner"]: w for w in (load_wallets(wallets_dir) if wallets_dir and modename == "live" else [])}
    for w in wallets_now:
        all_wallets[w["owner"]] = w
    wallets_list = sorted(all_wallets.values(), key=lambda w: (w.get("order", 99), -(w.get("paper_usd") or 0)))
    history = load_history(history_dir, set(r["address"] for r in rows) | set(x["address"] for x in looks)) \
        if history_dir else {}
    if modename == "demo" and meta_extra.get("source_snapshot"):
        cutoff = meta_extra["source_snapshot"][:10]     # demo replays one day: ignore runs after it
        history = {m: [p for p in ser if p["date"] <= cutoff] for m, ser in history.items()}
        history = {m: ser for m, ser in history.items() if ser}
    add_stability(rows, history)
    add_stability(looks, history)
    mark_other_side_lookalike(rows + [x for x in looks if x.get("_extra")], looks)
    scored_rows = rows + [x for x in looks if x.get("_extra")]
    other_mints = {r.get("main_pool_other_mint") for r in scored_rows if r.get("main_pool_other_mint")}
    mcaps = other_side_mcaps(api, other_mints, listed_mints, scored_rows)
    mark_other_side_real(scored_rows, looks, real_other_side_mints(listed_mints, mcaps), have_list=bool(listed_mints))
    outside_lists, outside_meta = outside_mod.build(
        rows, looks, listed=set(listed_mints), reports_path=args.reports,
        cache_dir=(os.path.join(HERE, "fixtures", "outside") if modename == "demo" else os.path.join(args.cache_dir, "outside")),
        offline=(modename == "demo"), enabled=(modename != "test" and not args.no_outside))
    meta_extra["outside"] = outside_meta
    pairs_data = None
    site_dir = args.site if args.site is not None else os.path.join(HERE, "docs")
    pairs_store = os.path.join(site_dir, "pairs.json") if site_dir else None
    if modename == "demo" and os.path.exists(args.pairs_fixture):
        with open(args.pairs_fixture, encoding="utf-8") as f:
            pairs_data = json.load(f)
    elif modename == "live" and args.pairs and pairs_call_budget(api.calls_this_run, args.pairs_max_calls, budget) <= 0:
        print("Best pair: skipped, the combined daily CoinGecko budget of %d calls is used up by the main run (%d calls); the last pairs snapshot is carried forward."
              % (budget, api.calls_this_run))
    elif modename == "live" and args.pairs:
        import pairs as pairs_mod       # imported here: pairs.py imports pvp
        pairs_budget = pairs_call_budget(api.calls_this_run, args.pairs_max_calls, budget)
        if pairs_budget < args.pairs_max_calls:
            print("Best pair: CoinGecko cap lowered from %d to %d so that the main run (%d calls) and the Best pair run stay within the combined daily budget of %d."
                  % (args.pairs_max_calls, pairs_budget, api.calls_this_run, budget))
        papi = LiveApi(key, args.cache_dir, ttl=args.cache_hours * 3600, max_calls=pairs_budget,
                       monthly_cap=args.monthly_cap, refresh=False, role="pairs")
        try:
            with open(pairs_store, encoding="utf-8") as f:     # the previous snapshot: the pool fees it holds are reused while fresh
                prior_pairs = json.load(f)
        except (OSError, ValueError, TypeError):
            prior_pairs = None
        try:
            pairs_data = pairs_mod.run(papi, rows, looks, tokens, listed=set(listed_mints), top=args.pairs_tokens,
                                       jupiter=not args.no_pairs_jupiter, cache_dir=os.path.join(args.cache_dir, "pairs_jupiter"),
                                       fees=not args.no_pairs_fees, prior=prior_pairs, rpc_url=args.rpc)
        except Exception as e:  # noqa: BLE001 - the Best pair tab is optional: the daily page is still written, with the last pairs snapshot
            print("Best pair: the pairs run failed (%s) after %d CoinGecko calls; the last pairs snapshot is carried forward."
                  % (pairs_mod.where_failed(e), papi.calls_this_run))
            pairs_data = None
        pairs_data = choose_pairs_snapshot(pairs_data, prior_pairs, args.pairs_tokens) if pairs_data else None
        if pairs_data:
            os.makedirs(args.out, exist_ok=True)
            with open(os.path.join(args.out, "pairs.json"), "w", encoding="utf-8") as f:
                json.dump(pairs_data, f, indent=1)
    if modename == "live" and pairs_data is None and pairs_store:
        # the pairs run was switched off (--no-pairs) or failed; it carries the last pairs snapshot forward with its own timestamp, and the page
        # marks it stale (older than PAIRS_STALE_HOURS) or hides it (older than PAIRS_HIDE_DAYS)
        try:
            with open(pairs_store, encoding="utf-8") as f:
                pairs_data = json.load(f)
        except (OSError, ValueError):
            pairs_data = None
    if modename == "live" and pairs_data and pairs_store:
        try:
            os.makedirs(os.path.dirname(pairs_store), exist_ok=True)
            with open(pairs_store, "w", encoding="utf-8") as f:
                json.dump(pairs_data, f, indent=1)
        except OSError:
            pass
    days = sorted({p["date"] for ser in history.values() for p in ser})
    method = (METHOD_HTML.replace("__GAP__", str(int(GAP_FLAG))).replace("__LOSS__", str(int(LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(THIN_POOL_USD))).replace("__DROP__", str(abs(int(LIQ_DROP_FLAG)))))
    meta = {"mode": modename, "generated": generated if modename != "demo" else meta_extra.get("source_snapshot", generated),
            "ttl_hours": args.cache_hours, "gap_flag": GAP_FLAG, "loss_flag": LOSS10K_FLAG,
            "canonical": canonical, "calls_note": "%d CoinGecko calls this run" % api.calls_this_run
            if modename == "live" and api.calls_this_run else "", "days": days,
            "proxy_url": args.proxy_url.rstrip("/"), "trust_checked": len(trust_res)}
    meta.update(meta_extra)
    targets = [os.path.join(args.out, "index.html")]
    site = args.site if args.site is not None else (os.path.join(HERE, "docs") if modename == "live" else "")
    if site:
        os.makedirs(site, exist_ok=True)
        targets.append(os.path.join(site, "index.html"))
    for t in targets:
        page.write_page(t, rows, summary, meta, method, DISCLAIMER, looks, wallets_list, history, trust_res, outside=outside_lists, pairs=pairs_data)
    if site:
        write_blink_data(os.path.join(site, "blink-data.json"), rows, looks, trust_res, meta)
        if os.path.abspath(site) == os.path.join(HERE, "docs") and modename == "live":
            rp = os.path.join(HERE, "README.md")
            try:
                hp = os.path.join(site, "index.html")
                with open(hp, encoding="utf-8") as f:
                    hs = f.read()
                payload = json.loads(hs.split('type="application/json">')[1].split("</script>")[0])
                if update_readme(rp, payload):
                    print("README.md findings block updated from the published page data.")
            except (OSError, ValueError, IndexError) as e:
                print("README.md not updated: %s" % e)
    if trust_res:
        nf = sum(1 for v in trust_res.values() if v.get("red_flags"))
        print("Trust signals: %d tokens checked on-chain, %d with red flags" % (len(trust_res), nf))
    print("Tokens analysed: %d | lookalikes detected: %d | wallets: %d | API calls this run: %d | cache hits: %d | "
          "calls this month: %d (plan limit 10,000)" % (len(rows), len(looks), len(wallets_list), api.calls_this_run,
                                                       api.cache_hits, api.month_calls()))
    print("Wrote %s and %s" % (os.path.join(args.out, "results.csv"), ", ".join(targets)))
    if problems:
        print("CHECKS FAILED:\n  " + "\n  ".join(problems))
        return 1
    if args.test:
        print("TEST MODE PASSED (synthetic sample data - not real market data).")
    if args.demo:
        print("DEMO MODE PASSED (recorded real responses, no key, no network).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
