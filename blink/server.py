#!/usr/bin/env python3
"""
Paper vs Pocket as a read-only Solana Action (Blink).

Nothing is ever signed. Both actions use the spec's `post` type: the client POSTs,
we answer with the result as an inline `completed` next action (title/description),
so the blink simply shows the numbers.

  GET  /actions.json                          action rules for Blink clients
  GET  /api/actions/liquidity-check           Action metadata (two buttons)
  POST /api/actions/liquidity-check?mint=...  token: paper valuation vs token in pools, $1k/$10k exit cost
  POST /api/actions/liquidity-check?wallet=me the caller's own wallet (body.account): paper vs pocket

Run locally:   python3 blink/server.py --port 8787
Optional env:  COINGECKO_DEMO_API_KEY (live lookups; otherwise the latest saved snapshot is used)
               PVP_PUBLIC_URL (absolute base for the icon, e.g. https://<user>.github.io/paper-vs-pocket)
Hosting is NOT included: a Blink needs a public HTTPS host (any small Python host or serverless function).
"""
import argparse
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import lookalike  # noqa: E402
import pvp  # noqa: E402
import trustmeter  # noqa: E402
import wallet  # noqa: E402

PATH = "/api/actions/liquidity-check"
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, Content-Encoding, Accept-Encoding",
    "X-Action-Version": "2.4",
    "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
}
NOTE = " Educational, not investment advice. Data provided by CoinGecko."
DATA_NOTE = " Data provided by CoinGecko."   # token answers: the trust line already carries "Educational, not investment advice."


def fmt_usd(v):
    if v is None:
        return "n/a"
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if a >= div:
            return "$%.2f%s" % (v / div, suf)
    return "$%.2f" % v


def load_snapshot():
    """The latest published page payload (rows, lookalikes, trust, meta; no key needed), or {}."""
    p = os.path.join(ROOT, "docs", "index.html")
    try:
        with open(p, encoding="utf-8") as f:
            s = f.read()
        payload = s.split('type="application/json">')[1].split("</script>")[0]
        return json.loads(payload.replace("\\u003c", "<").replace("\\u003e", ">").replace("\\u0026", "&"))
    except (OSError, IndexError, ValueError):
        return {}


def load_snapshot_rows():
    """Rows from the latest published page (no key needed)."""
    d = load_snapshot()
    rows = {r["address"]: r for r in d.get("rows", [])}
    for x in d.get("lookalikes", []):
        rows.setdefault(x["address"], x)
    return rows, d.get("meta", {}).get("generated", "")


def live_api():
    key = os.environ.get(pvp.KEY_ENV, "").strip()
    if not key:
        return None
    return pvp.LiveApi(key, os.path.join(ROOT, "cache_data"), max_calls=60)


def token_result(mint):
    if not wallet.valid_address(mint):
        return None, "That is not a valid Solana mint address."
    snap = load_snapshot()
    rows = {r["address"]: r for r in snap.get("rows", [])}
    for x in snap.get("lookalikes", []):
        rows.setdefault(x["address"], x)
    when = (snap.get("meta") or {}).get("generated", "")
    r = rows.get(mint)
    src = "snapshot %s UTC" % when
    trust_line = trustmeter.score_for(snap, r)["line"] if r is not None else trustmeter.NOT_IN_SNAPSHOT_LINE
    if r is None:
        api = live_api()
        if api is None:
            return None, "Token not in the latest snapshot and this server has no CoinGecko key for live lookups."
        try:
            t, p = pvp.fetch_token_batches(api, [mint])
        except pvp.PvpError as e:
            return None, "CoinGecko lookup failed: %s" % e
        if not t:
            return None, "CoinGecko has no onchain data for this mint."
        r = pvp.build_rows(t, p)[0]
        src = "live CoinGecko data"
    lead = ""
    gap = r.get("gap_ratio")
    gap_s = ("%.0fx" % gap) if gap else "n/a"
    if r.get("unstable") and r.get("reserve_min") is not None and r.get("reserve_max"):
        # UNSTABLE numbers lead with the lowest daily reading and the range, never the latest reading alone.
        pools = "as little as %s in pools (UNSTABLE)" % fmt_usd(r["reserve_min"])
        lead = "UNSTABLE: pool liquidity ranged %s to %s over %s daily runs (latest %s), so no single reading is reliable. " % (
            fmt_usd(r["reserve_min"]), fmt_usd(r["reserve_max"]), r.get("days_seen") or "several", fmt_usd(r.get("token_side_reserve_all_pools_usd")))
        if r.get("gap_min") and r.get("gap_max"):
            gap_s = "{:,.0f}x to {:,.0f}x".format(r["gap_min"], r["gap_max"])
    else:
        pools = "%s in pools" % fmt_usd(r.get("token_side_reserve_all_pools_usd"))
    lk_row = next((x for x in snap.get("lookalikes", []) if x.get("address") == mint), None)
    shown = lookalike.marked_symbol(mint, r.get("symbol"), (lk_row.get("looks_like") or "a major token") if lk_row else None, same_name=bool(lk_row and lk_row.get("letters") == []))   # only when the snapshot says so; otherwise the broader word
    title = "%s: %s on paper, %s" % (shown, fmt_usd(r.get("valuation_usd")), pools)
    desc = lead + ("Gap %s. Estimated loss selling $1k: %s; selling $10k: %s.%s (%s)" % (
        gap_s,
        ("%.2f%%" % r["sell_1k_loss_pct_main"]) if r.get("sell_1k_loss_pct_main") is not None else "n/a",
        ("%.2f%%" % r["sell_10k_loss_pct_main"]) if r.get("sell_10k_loss_pct_main") is not None else "n/a",
        DATA_NOTE, src))
    if r.get("flags"):
        desc = "Flags: %s. %s" % (r["flags"], desc)
    desc = trust_line + " " + desc
    return {"title": title, "description": desc}, None


def wallet_result(account):
    if not wallet.valid_address(account or ""):
        return None, "No valid wallet account in the request."
    api = live_api()
    if api is None:
        return None, "This server has no CoinGecko key configured, so wallet checks are off."
    try:
        res = pvp.check_wallet(api, wallet.Rpc(), account, max_mints=300)
    except (pvp.PvpError, wallet.WalletError) as e:
        return None, "Wallet check failed: %s" % e
    kept = res.get("kept_pct")
    return {"title": "Your wallet: %s on paper, about %s you could get out" % (fmt_usd(res["paper_usd"]), fmt_usd(res["pocket_usd"])),
            "description": "%s tokens held, %s priced by CoinGecko, %s with no price. Kept if everything were sold: %s.%s"
            % (res["mints_held"], res["priced"], res["unpriced"], ("%.1f%%" % kept) if kept is not None else "n/a", NOTE)}, None


def metadata(base):
    icon = (os.environ.get("PVP_PUBLIC_URL") or base).rstrip("/") + "/icon.png"
    return {
        "type": "action", "icon": icon, "title": "Paper vs Pocket: liquidity check",
        "description": "What a Solana token or wallet is worth on paper vs what its pools could pay out. Read-only: nothing to sign." + NOTE,
        "label": "Check",
        "links": {"actions": [
            {"type": "post", "label": "Check token", "href": PATH + "?mint={mint}",
             "parameters": [{"name": "mint", "label": "Token mint address", "required": True}]},
            {"type": "post", "label": "Check my wallet", "href": PATH + "?wallet=me"},
        ]},
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "pvp-blink/1.0"

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        for k, v in CORS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):   # keep logs free of query strings with addresses
        sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    def do_OPTIONS(self):
        self._send(200, {})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/actions.json":
            return self._send(200, {"rules": [{"pathPattern": "/liquidity-check", "apiPath": PATH},
                                              {"pathPattern": "/api/actions/**", "apiPath": "/api/actions/**"}]})
        if u.path == PATH:
            base = "http://%s" % self.headers.get("Host", "localhost")
            return self._send(200, metadata(base))
        self._send(404, {"message": "not found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != PATH:
            return self._send(404, {"message": "not found"})
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 10000)) or b"{}")
        except ValueError:
            body = {}
        if q.get("wallet") == "me":
            res, err = wallet_result(body.get("account"))
        else:
            res, err = token_result((q.get("mint") or "").strip())
        if err:
            return self._send(400, {"message": err})
        icon = metadata("http://%s" % self.headers.get("Host", "localhost"))["icon"]
        self._send(200, {"type": "post", "message": res["title"],
                         "links": {"next": {"type": "inline", "action": {
                             "type": "completed", "icon": icon, "label": "Done",
                             "title": res["title"], "description": res["description"]}}}})


def main(argv=None):
    ap = argparse.ArgumentParser(description="Paper vs Pocket read-only Solana Action server (local)")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    print("Serving the Action at http://%s:%d%s (read-only, nothing to sign)" % (a.host, a.port, PATH))
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
