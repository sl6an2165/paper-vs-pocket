"""
On-chain trust signals for flagged Solana tokens (read-only, no key).

For each token it reports, in plain words:
  * mint authority still set?   (can more of this token be created?)
  * freeze authority still set? (can holders' token accounts be frozen?)
  * top-holder concentration    (getTokenLargestAccounts / supply when the public RPC allows it, otherwise
                                 CoinGecko's onchain token info holder distribution; a top account may be a pool)
  * Pyth price feed             (Pyth's public Hermes feed list, matched by symbol only; Pyth's list does
                                 not name Solana mints, so we never claim a feed belongs to a mint)

These are "red flags", reasons to look closer. None of them proves a token is a scam.
"""
import base64
import json
import os
import struct
import time
import urllib.request
from datetime import datetime, timezone

import lookalike
import wallet

HERMES_FEEDS_URL = "https://hermes.pyth.network/v2/price_feeds?asset_type=crypto"
PYTH_CACHE_NAME = "pyth_price_feeds.json"
TRUST_TTL_S = 12 * 3600          # authorities and holder lists change slowly; keep RPC load low
PYTH_TTL_S = 24 * 3600
TOP1_FLAG_PCT = 20.0             # one account holding this much of supply is worth a look
TOP10_FLAG_PCT = 80.0
PROGRAMS = {wallet.TOKEN_PROGRAM: "SPL Token", wallet.TOKEN_2022_PROGRAM: "Token-2022"}


def decode_mint(data):
    """SPL Token / Token-2022 mint layout (first 82 bytes are identical in both programs).

    mint_authority COption<Pubkey> [0:36], supply u64 [36:44], decimals u8 [44],
    is_initialized [45], freeze_authority COption<Pubkey> [46:82].
    """
    if len(data) < 82:
        raise ValueError("not a mint account (%d bytes)" % len(data))
    ma_tag = struct.unpack("<I", data[0:4])[0]
    fa_tag = struct.unpack("<I", data[46:50])[0]
    return {
        "mint_authority": wallet.b58encode(data[4:36]) if ma_tag == 1 else None,
        "supply": struct.unpack("<Q", data[36:44])[0],
        "decimals": data[44],
        "initialized": bool(data[45]),
        "freeze_authority": wallet.b58encode(data[50:82]) if fa_tag == 1 else None,
    }


def token_account_owner(data):
    """Token account layout: mint [0:32], owner [32:64], amount [64:72]."""
    if len(data) < 72:
        return None
    return wallet.b58encode(data[32:64])


def load_pyth_feeds(cache_dir, offline=False, opener=None, now=None):
    """Return the list of Pyth crypto feed symbols (e.g. 'Crypto.USDT/USD'), cached for a day."""
    path = os.path.join(cache_dir, PYTH_CACHE_NAME) if cache_dir else None
    now = now or time.time()
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                rec = json.load(f)
            if offline or now - rec["fetched_at"] < PYTH_TTL_S:
                return rec["symbols"]
        except (OSError, ValueError, KeyError):
            pass
    if offline:
        return None
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(HERMES_FEEDS_URL, headers={"user-agent": "paper-vs-pocket/1.0",
                                                            "accept": "application/json"})
    try:
        with opener(req, timeout=30) as r:
            feeds = json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - the Pyth check is optional; never fail the run over it
        return None
    symbols = sorted({(x.get("attributes") or {}).get("symbol", "") for x in feeds} - {""})
    if path:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path, "w") as f:
            json.dump({"fetched_at": now, "source": HERMES_FEEDS_URL, "symbols": symbols}, f)
    return symbols


def pyth_signal(symbol, feeds, looks_like=None):
    """Plain-language Pyth check. Pyth's Hermes list names assets, not Solana mints."""
    if feeds is None:
        return {"status": "unknown", "text": "Pyth feed list not available for this run."}
    base = looks_like or lookalike.skeleton(symbol)
    feed = "Crypto.%s/USD" % base
    has = feed in feeds
    if looks_like:
        if has:
            return {"status": "canonical_has_feed", "feed": feed,
                    "text": "Real %s has a Pyth price feed (%s). This mint is not the canonical %s mint "
                            "CoinGecko lists, so that feed does not describe this token." % (base, feed, base)}
        return {"status": "no_feed", "text": "No Pyth price feed named %s." % feed}
    if has:
        return {"status": "symbol_feed", "feed": feed,
                "text": "Pyth has a feed named %s, but Pyth's list does not say which Solana mint it prices, "
                        "so it is not evidence for this mint." % feed}
    return {"status": "no_feed", "text": "No Pyth price feed for the ticker %s." % (base or symbol)}


def holders_from_coingecko(api, mint):
    """CoinGecko onchain token info: holder count and top-10 share (Demo plan). Returns dict or None."""
    try:
        resp = api.get("/onchain/networks/solana/tokens/%s/info" % mint, ttl=TRUST_TTL_S)
    except Exception:  # noqa: BLE001 - optional signal
        return None
    a = ((resp or {}).get("data") or {}).get("attributes") or {}
    h = a.get("holders") or {}
    dist = h.get("distribution_percentage") or {}
    try:
        top10 = float(dist["top_10"]) if dist.get("top_10") is not None else None
    except (TypeError, ValueError):
        top10 = None
    if top10 is None and not h.get("count"):
        return None
    return {"top10_pct": top10, "holders": h.get("count"), "updated": h.get("last_updated")}


def check_token(rpc, mint, symbol="", looks_like=None, pool_ids=(), feeds=None, now=None, api=None, state=None):
    """Read the mint and its largest accounts. Returns a dict of signals plus 'red_flags' (plain words)."""
    out = {"mint": mint, "checked": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M"),
           "red_flags": [], "notes": []}
    try:
        info = rpc.call("getAccountInfo", [mint, {"encoding": "base64"}])["value"]
        if not info:
            raise ValueError("mint account not found")
        out["program"] = PROGRAMS.get(info.get("owner"), info.get("owner"))
        m = decode_mint(base64.b64decode(info["data"][0]))
        out.update({"mint_authority_set": m["mint_authority"] is not None,
                    "freeze_authority_set": m["freeze_authority"] is not None,
                    "supply_raw": m["supply"], "decimals": m["decimals"]})
        if out["mint_authority_set"]:
            out["red_flags"].append("Mint authority still set: more of this token can be created at any time.")
        if out["freeze_authority_set"]:
            out["red_flags"].append("Freeze authority still set: holders' token accounts can be frozen.")
    except (wallet.WalletError, ValueError, KeyError, TypeError) as e:
        out["error_mint"] = str(e)[:160]
    state = state if state is not None else {}
    supply = out.get("supply_raw")
    if supply and state.get("rpc_largest_ok", True):
        try:
            largest = rpc.call("getTokenLargestAccounts", [mint])["value"]
            if largest:
                amts = [int(a["amount"]) for a in largest]
                out["holders_source"] = "Solana RPC getTokenLargestAccounts"
                out["top1_pct"] = 100.0 * amts[0] / supply
                out["top10_pct"] = 100.0 * sum(amts[:10]) / supply
                out["top1_account"] = largest[0]["address"]
                acc = rpc.call("getAccountInfo", [largest[0]["address"], {"encoding": "base64"}])["value"]
                owner = token_account_owner(base64.b64decode(acc["data"][0])) if acc else None
                out["top1_owner"] = owner
                out["top1_is_pool"] = bool(owner and owner in set(pool_ids))
        except (wallet.WalletError, ValueError, KeyError, TypeError, IndexError) as e:
            if "429" in str(e) or "Too many" in str(e):
                state["rpc_largest_ok"] = False   # the public RPC limits this method hard: stop asking this run
            out["error_rpc_holders"] = str(e)[:160]
    if out.get("top1_pct") is None and api is not None:
        cg = holders_from_coingecko(api, mint)
        if cg:
            out["holders_source"] = "CoinGecko onchain token info"
            out["top10_pct"] = cg["top10_pct"]
            out["holders_count"] = cg["holders"]
    if out.get("top1_pct") is not None:
        where = (" (it is the vault of one of its known pools)" if out.get("top1_is_pool")
                 else " (this may still be a pool, a burn or an exchange account)")
        if out["top1_pct"] >= TOP1_FLAG_PCT and not out.get("top1_is_pool"):
            out["red_flags"].append("One account holds %.1f%% of supply%s." % (out["top1_pct"], where))
        else:
            out["notes"].append("Largest account holds %.1f%% of supply%s." % (out["top1_pct"], where))
    if out.get("top10_pct") is not None:
        cnt = (" across %s holders" % "{:,}".format(out["holders_count"])) if out.get("holders_count") else ""
        txt = "Top 10 holders own %.1f%% of supply%s (one of them may be a pool)." % (out["top10_pct"], cnt)
        if out["top10_pct"] >= TOP10_FLAG_PCT and not out.get("top1_is_pool"):
            out["red_flags"].append(txt)
        else:
            out["notes"].append(txt)
    if out.get("top10_pct") is None:
        out["error_holders"] = out.get("error_rpc_holders", "holder data not available")
    if out.get("mint_authority_set") or out.get("freeze_authority_set"):
        out["notes"].append("Established issuers (for example Circle for USDC and EURC) also keep these authorities by "
                            "design; they matter most for unknown tokens.")
    out["pyth"] = pyth_signal(symbol, feeds, looks_like)
    return out


def pick_targets(rows, looks, limit=20):
    """Lookalikes first, then the biggest flagged gaps (which include every case-file candidate)."""
    seen, out = set(), []
    for x in looks:
        if x["address"] not in seen:
            seen.add(x["address"])
            out.append((x["address"], x.get("symbol", ""), x.get("looks_like")))
    flagged = sorted([r for r in rows if r.get("gap_ratio") and "GAP" in (r.get("flags") or "")],
                     key=lambda r: -r["gap_ratio"])
    for r in flagged:
        if len(out) >= limit:
            break
        if r["address"] not in seen:
            seen.add(r["address"])
            out.append((r["address"], r.get("symbol", ""), None))
    return out


def scan(rpc, rows, looks, pools_by_mint=None, cache_dir=None, offline=False, limit=20, log=print, api=None):
    feeds = load_pyth_feeds(cache_dir, offline=offline)
    res, state = {}, {}
    for mint, sym, ll in pick_targets(rows, looks, limit):
        pool_ids = (pools_by_mint or {}).get(mint, ())
        try:
            t = check_token(rpc, mint, sym, ll, pool_ids, feeds, api=api, state=state)
            if "error_mint" in t and "error_holders" in t:
                continue    # nothing read (offline demo without a recording, or the RPC refused): say nothing
            res[mint] = t
        except Exception as e:  # noqa: BLE001 - one bad token must not stop the page
            log("Trust signals skipped for %s: %s" % (mint, e))
    return res
