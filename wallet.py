"""
"Check my wallet": what a Solana wallet shows on paper vs what it could get out.

Read-only. Uses public Solana JSON-RPC calls (getBalance, getTokenAccountsByOwner
for the Token and Token-2022 programs, base64 encoding) and CoinGecko onchain
token data. No private key, no signing, no wallet connection.
"""
import base64
import hashlib
import json
import os
import struct
import time
import urllib.error
import urllib.request

DEFAULT_RPC = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
WSOL = "So11111111111111111111111111111111111111112"
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class WalletError(Exception):
    pass


def b58encode(b):
    n = int.from_bytes(b, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = B58[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + s


def b58decode(s):
    n = 0
    for ch in s:
        if ch not in B58:
            raise WalletError("not a base58 address")
        n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(s) - len(s.lstrip("1"))) + raw


# Burn addresses: tokens sent here cannot be moved by anyone, so a paper or pocket value is not meaningful. Same list as worker/src/index.js.
BURN_ADDRESSES = {
    "11111111111111111111111111111111": "the Solana System Program address",
    "1nc1nerator11111111111111111111111111111111": "the Solana incinerator address",
}


class BurnAddressError(WalletError):
    """The address is a burn address; nothing is checked."""


def burn_note(addr):
    who = BURN_ADDRESSES.get(addr)
    return None if who is None else ("This is %s, a burn address. Tokens sent here cannot be moved by anyone, so a paper or pocket value is "
                                     "not meaningful. Nothing was checked." % who)


def valid_address(addr):
    try:
        return 32 <= len(addr) <= 44 and len(b58decode(addr)) == 32
    except WalletError:
        return False


class Rpc:
    """Minimal JSON-RPC client with a small on-disk cache so demo runs can replay."""

    def __init__(self, url=DEFAULT_RPC, cache_dir=None, ttl=600, offline=False, opener=None, sleep=time.sleep):
        self.url = url
        self.cache_dir = cache_dir
        self.ttl = ttl
        self.offline = offline
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self.calls = 0

    def _cf(self, payload):
        h = hashlib.sha256(("rpc:" + payload).encode()).hexdigest()[:40]
        return os.path.join(self.cache_dir, "rpc_" + h + ".json") if self.cache_dir else None

    def call(self, method, params):
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, sort_keys=True)
        cf = self._cf(payload)
        if cf and os.path.exists(cf):
            with open(cf) as f:
                rec = json.load(f)
            if self.offline or time.time() - rec["fetched_at"] < self.ttl:
                return rec["result"]
        if self.offline:
            raise WalletError("no recorded RPC answer for %s (demo mode is offline)" % method)
        last = None
        for attempt in range(3):
            if self.calls:
                self.sleep(0.4)
            self.calls += 1
            req = urllib.request.Request(self.url, payload.encode(), {"Content-Type": "application/json",
                                                                    "user-agent": "paper-vs-pocket/1.0"})
            try:
                with self.opener(req, timeout=60) as r:
                    body = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                last = "HTTP %s" % e.code
                self.sleep(2 * (attempt + 1))
                continue
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = repr(e).replace(self.url, "<rpc url>")     # the URL may carry a private key (SOLANA_RPC_URL): never in an error text
                self.sleep(2 * (attempt + 1))
                continue
            if "error" in body:
                raise WalletError("RPC %s refused: %s" % (method, body["error"].get("message")))
            result = body["result"]
            if cf:
                os.makedirs(self.cache_dir, exist_ok=True)
                with open(cf, "w") as f:
                    json.dump({"fetched_at": time.time(), "method": method, "result": result}, f)
            return result
        raise WalletError("RPC %s failed: %s" % (method, last))


def read_holdings(rpc, owner):
    """Return (sol_lamports, {mint: raw_amount}, n_accounts, n_empty)."""
    if not valid_address(owner):
        raise WalletError("%r is not a valid Solana address" % owner)
    if burn_note(owner):
        raise BurnAddressError(burn_note(owner))
    lamports = rpc.call("getBalance", [owner])["value"]
    amounts, n_acc, n_empty = {}, 0, 0
    for prog in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
        # jsonParsed is refused by the public endpoint; base64 is allowed. Layout:
        # mint[0:32] owner[32:64] amount u64 LE [64:72] (same for Token-2022).
        res = rpc.call("getTokenAccountsByOwner", [owner, {"programId": prog}, {"encoding": "base64"}])
        for acc in res["value"]:
            data = base64.b64decode(acc["account"]["data"][0])
            if len(data) < 72:
                continue
            n_acc += 1
            mint = b58encode(data[0:32])
            amt = struct.unpack("<Q", data[64:72])[0]
            if amt == 0:
                n_empty += 1
                continue
            amounts[mint] = amounts.get(mint, 0) + amt
    return lamports, amounts, n_acc, n_empty


def prioritize(amounts, lamports=0):
    """Order the mints to price: native SOL (as wrapped SOL) always first, then the largest raw balances.

    Account order is arbitrary, so cutting a long wallet at N accounts used to drop native SOL and most of
    the value. The raw balance is a heuristic: it ignores decimals and price, but unpriced spam usually has
    tiny balances, and the largest balances are where the value sits in practice (see METHODOLOGY.md).
    """
    rest = sorted((m for m in amounts if m != WSOL), key=lambda m: (-amounts[m], m))
    head = [WSOL] if (lamports or amounts.get(WSOL)) else []
    return head + rest


def exit_value(position_usd, reserve_usd):
    """Constant-product proceeds for selling the whole position into reserve R (token side, USD)."""
    if position_usd is None or position_usd <= 0:
        return 0.0
    if not reserve_usd or reserve_usd < 1.0:
        return 0.0
    return reserve_usd * position_usd / (reserve_usd + position_usd)


def quote_cap(row, reserve_usd):
    """
    Upper bound on what a seller can receive: the cash on the other side of the pools.
    Estimated from the main pool's composition, scaled to all pools by R / main-pool token side.
    Returns None when the main pool's composition is missing or unusable (then no cap is applied).
    """
    tok = row.get("main_pool_token_side_usd")
    quo = row.get("main_pool_quote_side_usd")
    if not tok or tok < 1.0 or quo is None or quo < 0 or not reserve_usd:
        return None
    return quo * reserve_usd / tok


def score_wallet(owner, lamports, amounts, tokens, rows_by_mint, n_acc=0, n_empty=0, generated=""):
    """
    tokens: CoinGecko onchain token objects keyed by mint (attributes: price_usd, decimals, ...)
    rows_by_mint: rows from pvp.build_rows() for the same tokens (gives the usable reserve R).
    """
    holdings = []
    if lamports:
        amounts = dict(amounts)
        amounts[WSOL] = amounts.get(WSOL, 0) + lamports  # native SOL scored with wrapped SOL (9 decimals)
    for mint, raw in amounts.items():
        t = tokens.get(mint)
        row = rows_by_mint.get(mint) or {}
        h = {"mint": mint, "raw_amount": raw, "symbol": "", "name": "", "amount": None, "price_usd": None,
             "paper_usd": None, "reserve_usd": None, "pocket_usd": None, "loss_pct": None,
             "loss_1k_pct": None, "status": "", "flags": row.get("flags", "")}
        if mint == WSOL and lamports:
            h["note"] = "includes native SOL"
        if not t:
            h["status"] = "not indexed by CoinGecko onchain: no price, counted as $0"
            holdings.append(h)
            continue
        a = t["attributes"]
        dec = a.get("decimals")
        price = None
        try:
            price = float(a.get("price_usd")) if a.get("price_usd") not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        h["symbol"], h["name"] = a.get("symbol") or "", a.get("name") or ""
        if dec is None:
            h["status"] = "no decimals reported: skipped"
            holdings.append(h)
            continue
        h["amount"] = raw / (10 ** int(dec))
        if price is None or price <= 0:
            h["status"] = "no price on CoinGecko: counted as $0"
            holdings.append(h)
            continue
        h["price_usd"] = price
        paper = h["amount"] * price
        h["paper_usd"] = paper
        R = row.get("token_side_reserve_all_pools_usd") or row.get("main_pool_token_side_usd")
        note = row.get("model_note", "")
        if "bonding curve" in note or "same mint" in note:
            h["status"] = "pool maths not applicable (%s): counted as $0" % note.split(":")[0]
            h["pocket_usd"] = 0.0
            h["loss_pct"] = 100.0 if paper > 0 else None
            holdings.append(h)
            continue
        h["reserve_usd"] = R
        pocket = exit_value(paper, R)
        cap = quote_cap(row, R)
        h["quote_cap_usd"] = cap
        if cap is not None and pocket > cap:
            pocket = cap
            h["capped"] = True
        h["pocket_usd"] = pocket
        h["loss_pct"] = 100.0 * (paper - pocket) / paper if paper > 0 else None
        h["loss_1k_pct"] = (100.0 * 1000 / (R + 1000)) if R and R >= 1 else None
        if not R or R < 1:
            h["status"] = "no usable liquidity: counted as $0"
        elif h.get("capped"):
            h["status"] = "estimated; capped at the cash on the other side of its pools"
        else:
            h["status"] = "estimated"
        holdings.append(h)
    holdings.sort(key=lambda x: -(x["paper_usd"] or 0))
    paper_total = sum(h["paper_usd"] or 0 for h in holdings)
    pocket_total = sum(h["pocket_usd"] or 0 for h in holdings)
    priced = [h for h in holdings if h["paper_usd"]]
    return {
        "owner": owner, "generated": generated,
        "sol": lamports / 1e9 if lamports else 0.0,
        "token_accounts": n_acc, "empty_accounts": n_empty,
        "mints_held": len(amounts), "priced": len(priced),
        "unpriced": len(holdings) - len(priced),
        "paper_usd": paper_total, "pocket_usd": pocket_total,
        "lost_usd": paper_total - pocket_total,
        "kept_pct": (100.0 * pocket_total / paper_total) if paper_total > 0 else None,
        "holdings": holdings,
    }
