"""Real pool fees for the Best pair tab, read from PUBLIC ON-CHAIN DATA ONLY. INFORMATION ONLY: nothing here touches a score.

CoinGecko's pool data has no fee field, so each pool's fee is read from the pool's own account on Solana with the JSON-RPC method
`getMultipleAccounts` (base64, up to 100 accounts per call), through the same RPC the rest of the project uses (pvp.py --rpc: the optional
SOLANA_RPC_URL of the daily workflow, else the public mainnet RPC). No DEX website or DEX API is called (until 10 Dec 2026 the fees came from Orca's,
Raydium's and Meteora's APIs; Meteora's Terms of Service forbid automated access to its site and subdomains, so all three were moved on-chain).

Every account is checked before a byte is trusted: the owner must be the DEX's program, the size must be the layout's size and, for Anchor
accounts, the first 8 bytes must be the account discriminator (sha256("account:<Name>")[:8]). Anything else leaves the pool on the fee in its name
or the assumed 0.25% (the page then says "assumed"). Layouts and formulas, with the source each one follows (shallow clones read 10 Dec 2026):

  * Meteora DLMM  program LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo, account LbPair, 904 bytes.
                  github.com/MeteoraAg/dlmm-sdk @ 1532e540db41ac405dbf4c5bb2ddfceaa1f98ff1
                    idls/dlmm.json L7067-7120 (LbPair: parameters at byte 8, bin_step u16 at byte 80) and L8530-8618 (StaticParameters:
                    base_factor u16 at +0, base_fee_power_factor u8 at +26);
                    commons/src/extensions/lb_pair.rs L136-144  get_base_fee = base_factor * bin_step * 10 * 10^base_fee_power_factor
                    (the same formula in ts-client/src/dlmm/helpers/fee.ts L10-15), in units of FEE_PRECISION = 1e9
                    (commons/src/constants.rs L24). So base fee % = base_factor * bin_step * 10 * 10^power / 1e7.
                  DLMM adds a variable fee on top when the market moves (lb_pair.rs L146-176), so every DLMM fee is a BASE fee ("base fee, can be
                  higher"). The repo has no LICENSE file; ts-client/package.json says "ISC". Nothing is copied: only the layout and formula are used.
  * Orca          program whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc, account Whirlpool, 653 bytes.
    Whirlpool     github.com/orca-so/whirlpools @ b798444af8728ea97801f29775ab1cd90263c032 (Apache-2.0, before the Orca License of 27 Feb 2025)
                    programs/whirlpool/src/state/whirlpool.rs L14-26, L60: tick_spacing u16 at byte 41, fee_rate u16 at byte 45 in hundredths
                    of a basis point (fee % = fee_rate / 10,000).
                  Adaptive-fee pools: bytes 43-44 (fee_tier_index, formerly tick_spacing_seed) differ from tick_spacing; Orca's public program docs
                  say an adaptive fee tier's index may not equal its tick spacing (initialize_adaptive_fee_tier, error InvalidFeeTierIndex).
                  fee_rate is then the base fee and a volatility part comes on top.
  * Raydium       Apache-2.0 (docs.raydium.io/resources/license).
    CLMM          program CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK, PoolState 1544 bytes, AmmConfig 117 bytes.
                  github.com/raydium-io/raydium-clmm @ 6d7a0f82d2f293c553c69aaf943377367c6c4cc6
                    programs/amm/src/states/pool.rs L60-150: amm_config at byte 9, dynamic_fee_info (80 bytes) at byte 1096;
                    programs/amm/src/states/config.rs L13-35: trade_fee_rate u32 at byte 47 in 1e-6 (fee % = rate / 10,000);
                    programs/amm/src/instructions/swap.rs L456-466 and L562-568: a swap pays amm_config.trade_fee_rate, plus a dynamic part
                    when dynamic_fee_info is not all zero (pool_fee.rs L218-223) -> "base fee, can be higher".
    CPMM          program CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C, PoolState 637 bytes, AmmConfig 236 bytes.
                  github.com/raydium-io/raydium-cp-swap @ 3d69122790e97cd6aff24e8ba95940793773f58c
                    programs/cp-swap/src/states/pool.rs L67-127: amm_config at byte 8, enable_creator_fee at byte 390;
                    programs/cp-swap/src/states/config.rs L8-38: trade_fee_rate u64 at byte 12, creator_fee_rate u64 at byte 108, both 1e-6.
                  The trader pays the trade fee plus the creator fee when the pool has it on (fee % = (trade + creator) / 10,000).
    AMM v4        program 675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8, AmmInfo 752 bytes, no discriminator (status u64 at byte 0 must be 1-7,
                  AmmStatus in program/src/state.rs L222-234).
                  github.com/raydium-io/raydium-amm @ 9c54069c6bd86d52cd6622705b98c274ee33ba4a
                    program/src/state.rs L430-450 (Fees) and L603-641 (AmmInfo: 16 u64 fields, then Fees at L641): swap_fee_numerator u64 at byte 176,
                    swap_fee_denominator u64 at byte 184 (fee % = 100 * numerator / denominator).

Cost: one getMultipleAccounts call per 100 pools, plus one per 100 distinct Raydium configs (CLMM and CPMM share a few), so about 3 Solana RPC
calls per run, never more than FEE_MAX_CALLS. They are Solana RPC calls, NOT CoinGecko calls, and are counted apart from the CoinGecko daily budget.
A failed call ends the fee reads for that run (a rate-limited RPC is not asked again); its pools keep a fee read on-chain up to FEE_STALE_OK_S ago,
else the fee in the name or the assumption. Fees are kept on each pool in the pairs snapshot and reused for FEE_TTL_S.
"""
import base64
import calendar
import hashlib
import json
import struct
import time
import urllib.error
import urllib.request

import wallet

# GeckoTerminal dex id -> which DEX's program should own the pool. Anything else keeps the fee in its name or the assumed default.
# "meteora-dlmm-pro" and "meteora-damm-v2" are other Meteora programs with other layouts; they are not read.
DEX_SOURCE = {"orca": "orca", "raydium": "raydium", "raydium-clmm": "raydium", "raydium-cp": "raydium", "raydium-cpmm": "raydium", "meteora": "meteora"}
SOURCE_NAMES = {"orca": "Orca", "raydium": "Raydium", "meteora": "Meteora DLMM"}
SRC_CHAIN = {"orca": "from the Orca pool account on Solana", "raydium": "from the Raydium pool account on Solana",
             "meteora": "from the Meteora DLMM pool account on Solana"}

DLMM_PROGRAM = "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
WHIRLPOOL_PROGRAM = "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc"
CLMM_PROGRAM = "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
CPMM_PROGRAM = "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C"
AMM_V4_PROGRAM = "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8"
PROGRAMS = {"meteora": (DLMM_PROGRAM,), "orca": (WHIRLPOOL_PROGRAM,), "raydium": (CLMM_PROGRAM, CPMM_PROGRAM, AMM_V4_PROGRAM)}

BATCH = 100                    # getMultipleAccounts accepts at most 100 accounts per call
FEE_MAX_CALLS = 8              # Solana RPC calls per run (the usual run needs 3)
FEE_TIMEOUT_S = 15
FEE_GAP_S = 0.5                # between RPC calls
FEE_TTL_S = 7 * 86400          # a fee read on-chain is reused from the snapshot for this long
FEE_STALE_OK_S = 30 * 86400    # a failed call may fall back to a fee read on-chain up to this long ago
MAX_FEE_PCT = 10.0             # a figure at or above this is treated as unusable (same bound as a fee read from a pool name)


def _disc(name):
    """Anchor account discriminator: the first 8 bytes of sha256("account:<Name>")."""
    return hashlib.sha256(("account:" + name).encode()).digest()[:8]


DISC_LBPAIR, DISC_WHIRLPOOL, DISC_POOLSTATE, DISC_AMMCONFIG = _disc("LbPair"), _disc("Whirlpool"), _disc("PoolState"), _disc("AmmConfig")
SIZE = {"lbpair": 904, "whirlpool": 653, "clmm_pool": 1544, "clmm_config": 117, "cpmm_pool": 637, "cpmm_config": 236, "amm_v4": 752}


def _ok(pct):
    return pct is not None and pct == pct and 0 <= pct < MAX_FEE_PCT


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def _anchor(b, disc, size):
    return isinstance(b, (bytes, bytearray)) and len(b) == size and bytes(b[:8]) == disc


def decode_dlmm(b):
    """{fee_pct, kind} from a Meteora DLMM LbPair account's bytes, or None. Base fee rate (dlmm-sdk commons/src/extensions/lb_pair.rs L136-144):
    base_factor * bin_step * 10 * 10^base_fee_power_factor, over FEE_PRECISION 1e9; always a base fee (a variable fee comes on top)."""
    if not _anchor(b, DISC_LBPAIR, SIZE["lbpair"]):
        return None
    base_factor, power, bin_step = _u16(b, 8), b[34], _u16(b, 80)
    if bin_step == 0:
        return None
    rate = base_factor * bin_step * 10 * 10 ** power         # integer, exactly as the SDK
    pct = rate / 1e7                                          # rate / 1e9 * 100
    return {"fee_pct": round(pct, 6), "kind": "adaptive"} if _ok(pct) else None


def decode_whirlpool(b):
    """{fee_pct, kind} from an Orca Whirlpool account's bytes, or None. fee_rate (u16 at 45) is in hundredths of a basis point."""
    if not _anchor(b, DISC_WHIRLPOOL, SIZE["whirlpool"]):
        return None
    tick_spacing, fee_tier_index, fee_rate = _u16(b, 41), _u16(b, 43), _u16(b, 45)
    if tick_spacing == 0:
        return None
    pct = fee_rate / 10000.0
    return {"fee_pct": round(pct, 6), "kind": "adaptive" if fee_tier_index != tick_spacing else "fixed"} if _ok(pct) else None


def decode_clmm_pool(b):
    """(amm_config address, dynamic fee on) from a Raydium CLMM PoolState account's bytes, or None."""
    if not _anchor(b, DISC_POOLSTATE, SIZE["clmm_pool"]):
        return None
    return wallet.b58encode(bytes(b[9:41])), any(b[1096:1176])


def decode_clmm_config(b):
    """trade_fee_rate (1e-6) from a Raydium CLMM AmmConfig account's bytes, or None."""
    return _u32(b, 47) if _anchor(b, DISC_AMMCONFIG, SIZE["clmm_config"]) else None


def decode_cpmm_pool(b):
    """(amm_config address, creator fee on) from a Raydium CPMM PoolState account's bytes, or None."""
    if not _anchor(b, DISC_POOLSTATE, SIZE["cpmm_pool"]):
        return None
    return wallet.b58encode(bytes(b[8:40])), b[390] != 0


def decode_cpmm_config(b):
    """(trade_fee_rate, creator_fee_rate), both 1e-6, from a Raydium CPMM AmmConfig account's bytes, or None."""
    return (_u64(b, 12), _u64(b, 108)) if _anchor(b, DISC_AMMCONFIG, SIZE["cpmm_config"]) else None


def decode_amm_v4(b):
    """{fee_pct, kind} from a Raydium AMM v4 AmmInfo account's bytes, or None (swap_fee_numerator / swap_fee_denominator)."""
    if not isinstance(b, (bytes, bytearray)) or len(b) != SIZE["amm_v4"] or not 1 <= _u64(b, 0) <= 7:
        return None
    num, den = _u64(b, 176), _u64(b, 184)
    if den == 0:
        return None
    pct = 100.0 * num / den
    return {"fee_pct": round(pct, 6), "kind": "fixed"} if _ok(pct) else None


def _account(v):
    """(owner, bytes) from one getMultipleAccounts value (base64), or (None, None) for a missing or malformed one."""
    try:
        data = v["data"]
        if not isinstance(data, list) or data[1] != "base64":
            return None, None
        return str(v["owner"]), base64.b64decode(data[0], validate=True)
    except (TypeError, KeyError, IndexError, ValueError):
        return None, None


def rpc_caller(url=wallet.DEFAULT_RPC, timeout=FEE_TIMEOUT_S, opener=None):
    """-> rpc(method, params) -> result, one POST, no retry (a failure ends this run's fee reads). Errors never carry the URL, which may hold a
    provider key (SOLANA_RPC_URL)."""
    def rpc(method, params):
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        req = urllib.request.Request(url, payload, {"Content-Type": "application/json", "user-agent": "paper-vs-pocket/1.0"})
        try:
            with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise OSError("HTTP %s" % e.code) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise OSError(type(e).__name__) from None
        if not isinstance(body, dict) or "error" in body or not isinstance(body.get("result"), dict):
            raise ValueError("RPC error")
        return body["result"]
    return rpc


def reusable(rec, now, max_age):
    """A fee record kept on a pool in an earlier snapshot ({fee_pct, fee_src, fee_kind, fee_at}) that was read on-chain and is at most `max_age` old.
    Fees read from a DEX API before 10 Dec 2026 are not reused: they are read again on-chain."""
    if not isinstance(rec, dict) or not str(rec.get("fee_src") or "") in SRC_CHAIN.values():
        return False
    try:
        pct = float(rec.get("fee_pct"))
        age = now - calendar.timegm(time.strptime(str(rec.get("fee_at")), "%Y-%m-%d"))      # since midnight UTC of the day it was read
    except (TypeError, ValueError, OverflowError):
        return False
    return _ok(pct) and 0 <= age <= max_age


def fetch_fees(wanted, prior=None, now=None, rpc=None, sleep=time.sleep, max_calls=FEE_MAX_CALLS, log=print, rpc_url=None):
    """wanted: {pool address: dex id}. prior: {pool address: fee record from the previous snapshot}. rpc: rpc(method, params) -> result (injectable;
    default: one POST to `rpc_url`, else the public mainnet RPC).
    -> (fees, status). fees: {address: {fee_pct, fee_src, fee_kind, fee_at}} for every pool whose fee is now known on-chain (read now, or reused from
    `prior` while fresh, or reused stale when a call failed). status: per source {asked, found, cached, stale, rejected, error}, plus "calls" (Solana
    RPC calls, never CoinGecko's), "via" and "error". Never raises."""
    now = time.time() if now is None else now
    rpc = rpc or rpc_caller(rpc_url or wallet.DEFAULT_RPC)
    stamp = time.strftime("%Y-%m-%d", time.gmtime(now))
    prior = prior or {}
    fees, st = {}, {"calls": 0, "via": "solana-rpc getMultipleAccounts", "error": None}
    for s in ("orca", "raydium", "meteora"):
        st[s] = {"asked": 0, "found": 0, "cached": 0, "stale": 0, "rejected": 0, "error": None}
    bud = {"left": max_calls, "first": True}
    src_of, todo = {}, []
    for addr, dex in wanted.items():
        s = DEX_SOURCE.get(dex)
        if not s or addr in src_of:
            continue
        src_of[addr] = s
        st[s]["asked"] += 1
        rec = prior.get(addr)
        if reusable(rec, now, FEE_TTL_S):
            fees[addr] = {"fee_pct": float(rec["fee_pct"]), "fee_src": rec["fee_src"], "fee_kind": rec.get("fee_kind") or "fixed", "fee_at": rec["fee_at"]}
            st[s]["cached"] += 1
        else:
            todo.append(addr)

    def get_accounts(addrs):
        """{address: (owner, bytes)} for as many of `addrs` as the call cap and the RPC allow; sets st["error"] and stops at the first failure."""
        got = {}
        for i in range(0, len(addrs), BATCH):
            if st["error"]:
                break
            if bud["left"] <= 0:
                st["error"] = "call cap reached"
                break
            if not bud["first"]:
                sleep(FEE_GAP_S)
            bud["first"] = False
            bud["left"] -= 1
            st["calls"] += 1
            chunk = addrs[i:i + BATCH]
            try:
                res = rpc("getMultipleAccounts", [chunk, {"encoding": "base64"}])
                values = res["value"]
                if not isinstance(values, list) or len(values) != len(chunk):
                    raise ValueError("unexpected answer")
            except Exception as e:  # noqa: BLE001 - the pools stay on the assumption; a rate-limited RPC is not asked again this run
                st["error"] = str(e) if isinstance(e, OSError) and str(e).startswith("HTTP ") else type(e).__name__
                break
            for a, v in zip(chunk, values):
                if v is not None:
                    got[a] = _account(v)
        return got

    def put(addr, r):
        s = src_of[addr]
        if r:
            fees[addr] = {"fee_pct": r["fee_pct"], "fee_src": SRC_CHAIN[s], "fee_kind": r["kind"], "fee_at": stamp}
            st[s]["found"] += 1
        else:
            st[s]["rejected"] += 1

    accounts = get_accounts(todo) if todo else {}
    ray_cfg = {}           # Raydium pool -> (program, config address, flag)
    for addr in todo:
        if addr not in accounts:
            continue
        owner, b = accounts[addr]
        s = src_of[addr]
        if owner not in PROGRAMS[s]:
            put(addr, None)                  # not the program its DEX label says (e.g. a Meteora pool that is not DLMM): left unknown
        elif owner == DLMM_PROGRAM:
            put(addr, decode_dlmm(b))
        elif owner == WHIRLPOOL_PROGRAM:
            put(addr, decode_whirlpool(b))
        elif owner == AMM_V4_PROGRAM:
            put(addr, decode_amm_v4(b))
        else:
            d = decode_clmm_pool(b) if owner == CLMM_PROGRAM else decode_cpmm_pool(b)
            if d:
                ray_cfg[addr] = (owner, d[0], d[1])
            else:
                put(addr, None)
    if ray_cfg:
        cfg_addrs = sorted({c for _, c, _ in ray_cfg.values()})
        cfgs = get_accounts(cfg_addrs)
        for addr, (prog, cfg, flag) in ray_cfg.items():
            if cfg not in cfgs:
                continue                     # the config call failed or was capped: the pool is not read this run
            owner, b = cfgs[cfg]
            r = None
            if owner == prog == CLMM_PROGRAM:
                rate = decode_clmm_config(b)
                if rate is not None:
                    r = {"fee_pct": round(rate / 10000.0, 6), "kind": "adaptive" if flag else "fixed"}
            elif owner == prog == CPMM_PROGRAM:
                rates = decode_cpmm_config(b)
                if rates is not None:
                    r = {"fee_pct": round((rates[0] + (rates[1] if flag else 0)) / 10000.0, 6), "kind": "fixed"}
            put(addr, r if r and _ok(r["fee_pct"]) else None)
    for addr in todo:       # a pool still unknown: an older fee read on-chain beats the assumption. It is marked fee_older so the page can say
        rec = prior.get(addr)   # when it was read ("read on-chain on 7 Dec 2026"); a fee reused within 7 days (cached, above) is not marked
        if addr not in fees and reusable(rec, now, FEE_STALE_OK_S):
            fees[addr] = {"fee_pct": float(rec["fee_pct"]), "fee_src": rec["fee_src"], "fee_kind": rec.get("fee_kind") or "fixed", "fee_at": rec["fee_at"],
                          "fee_older": True}
            st[src_of[addr]]["stale"] += 1
    for s in ("orca", "raydium", "meteora"):
        info = st[s]
        if st["error"] and info["asked"] > info["found"] + info["cached"] + info["rejected"]:
            info["error"] = st["error"]
        log("Pool fees (%s, on-chain): %d asked, %d read now, %d reused, %d older, %d not readable%s" % (
            SOURCE_NAMES[s], info["asked"], info["found"], info["cached"], info["stale"], info["rejected"], "; " + info["error"] if info["error"] else ""))
    log("Pool fees: %d Solana RPC calls (getMultipleAccounts; not CoinGecko calls)%s" % (st["calls"], "; " + st["error"] if st["error"] else ""))
    return fees, st
