"""Public page for Paper vs Pocket (self-contained HTML: no external scripts, fonts or images)."""
import html
import json
from datetime import datetime, timezone

ATTRIBUTION_URL = "https://www.coingecko.com/en/api?utm_source=paper-vs-pocket&utm_medium=referral"
SITE_URL = "https://sl6an2165.github.io/paper-vs-pocket/"
GT_URL = "https://www.geckoterminal.com/?utm_source=paper-vs-pocket&utm_medium=referral"


def json_for_html(obj):
    s = json.dumps(obj, ensure_ascii=True, allow_nan=False, default=str)
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _clean(v):
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return None
    if isinstance(v, float):
        return float("%.6g" % v) if abs(v) < 1e15 else v
    return v


def clean_rows(rows, keys=None):
    out = []
    for r in rows:
        out.append({k: _clean(v) for k, v in r.items() if keys is None or k in keys})
    return out


def pick_cases(rows, lookalikes, n=3):
    """The most extreme 'paper vs pocket' examples, preferring gaps that persist across daily runs.

    Ranking: tokens whose gap was 1,000x or more on two or more days first, then by the smallest gap seen
    (the gap a skeptic cannot explain away with one odd day), then by today's gap.
    """
    look = {x["address"]: x for x in lookalikes}
    cands = [r for r in rows if r.get("gap_ratio") and (r.get("valuation_usd") or 0) >= 1e6
             and r["gap_ratio"] >= 1000]

    def key(r):
        persistent = min(r.get("gap_days_1000") or 0, 2)
        floor = r.get("gap_min") if (r.get("days_seen") or 0) >= 2 and r.get("gap_min") else r["gap_ratio"]
        return (-persistent, -(floor or 0), -r["gap_ratio"])
    cands.sort(key=key)
    cases, seen_pools = [], set()
    for r in cands:
        if r.get("main_pool") and r["main_pool"] in seen_pools:
            continue        # two lookalikes paired in one pool tell the same story once
        seen_pools.add(r.get("main_pool"))
        c = {k: _clean(r.get(k)) for k in (
            "symbol", "name", "address", "valuation_usd", "valuation_basis", "token_side_reserve_all_pools_usd",
            "gap_ratio", "main_pool", "main_dex", "main_pool_tvl_usd", "main_pool_token_side_usd",
            "main_pool_quote_side_usd", "volume_24h_usd", "buys_24h", "sells_24h", "sell_10k_loss_pct_main",
            "sell_1k_loss_pct_main", "pool_age_days", "flags", "price_usd", "days_seen", "gap_days_1000",
            "reserve_min", "reserve_max", "gap_min", "gap_max", "unstable", "unstable_reasons")}
        if r["address"] in look:
            c["lookalike"] = look[r["address"]]
        cases.append(c)
        if len(cases) >= n:
            break
    return cases


def write_page(path, rows, summary, meta, method_html, disclaimer, lookalikes=(), wallets=(), history=None, trust=None):
    generated = meta.get("generated") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    lookalikes = list(lookalikes)
    payload = {
        "rows": clean_rows(rows), "summary": summary, "meta": meta,
        "lookalikes": clean_rows(lookalikes), "cases": pick_cases(rows + [x for x in lookalikes if x.get("_extra")], lookalikes),
        "wallets": [_trim_wallet(w) for w in wallets], "history": history or {}, "trust": _clean_trust(trust),
    }
    for x in payload["lookalikes"]:
        x.pop("_extra", None)
    out = (TEMPLATE.replace("__DISCLAIMER__", html.escape(disclaimer))
           .replace("__ATTR__", ATTRIBUTION_URL).replace("__GT__", GT_URL).replace("__METHOD__", method_html)
           .replace("__GENERATED__", html.escape(generated)).replace("__SITE__", SITE_URL).replace("__PAYLOAD__", json_for_html(payload)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)


def _clean_trust(trust):
    out = {}
    for m, t in (trust or {}).items():
        out[m] = {k: _clean(v) for k, v in t.items() if k not in ("supply_raw",)}
    return out


def _trim_wallet(w, top=40):
    w = dict(w)
    hs = w.get("holdings") or []
    w["holdings"] = [{k: _clean(v) for k, v in h.items()} for h in hs[:top]]
    w["holdings_hidden"] = max(0, len(hs) - top)
    for h in hs:
        if h.get("mint") == "So11111111111111111111111111111111111111112":
            w["sol_paper_usd"], w["sol_pocket_usd"] = _clean(h.get("paper_usd")), _clean(h.get("pocket_usd"))
    return {k: _clean(v) if not isinstance(v, list) else v for k, v in w.items()}


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper vs Pocket: what Solana tokens are worth on paper vs what you could get out</title>
<meta name="description" content="Paper vs Pocket compares the headline valuation of Solana tokens with the liquidity you could actually sell into: case file, lookalike-token alert with on-chain red flags, wallet check, daily history. Data provided by CoinGecko.">
<meta property="og:type" content="website">
<meta property="og:title" content="Paper vs Pocket: Solana tokens on paper vs in the pools">
<meta property="og:description" content="Billions on paper, almost nothing to sell into. A daily, open-source view of Solana valuation vs real liquidity, lookalike stablecoins and on-chain red flags. Data provided by CoinGecko.">
<meta property="og:image" content="__SITE__og.png">
<meta property="og:url" content="__SITE__">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Paper vs Pocket">
<meta name="twitter:description" content="What Solana tokens and wallets are worth on paper vs what their pools could pay out. Data provided by CoinGecko.">
<meta name="twitter:image" content="__SITE__og.png">
<link rel="icon" type="image/png" href="icon.png">
<style>
:root{--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--bg:#f1f5f9;--card:#fff;--brand:#0b1f3a;--brand2:#12355f;--acc:#16a34a;--warn:#b45309;--bad:#b91c1c;--badbg:#fef2f2;--warnbg:#fff7ed;--okbg:#ecfdf5;--link:#1d4ed8;--r:16px}
*{box-sizing:border-box}
body{font:15px/1.55 Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans",Arial,sans-serif;margin:0;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
header.top{background:radial-gradient(1200px 400px at 15% -10%,#1e4a80 0,transparent 60%),linear-gradient(135deg,var(--brand),var(--brand2));color:#fff;padding:34px 24px 30px}
.wrapw{max-width:1200px;margin:0 auto}
header.top h1{margin:0;font-size:36px;letter-spacing:-.6px;font-weight:800}
header.top p.lead{margin:8px 0 16px;font-size:18px;opacity:.92;max-width:780px}
nav.jump{display:flex;flex-wrap:wrap;gap:8px}
nav.jump a{color:#fff;background:rgba(255,255,255,.12);padding:6px 12px;border-radius:999px;font-size:13px;border:1px solid rgba(255,255,255,.18)}
nav.jump a:hover{background:rgba(255,255,255,.22);text-decoration:none}
.badge{display:inline-flex;align-items:center;gap:6px;background:#fff;color:var(--ink);border-radius:999px;padding:5px 12px 5px 6px;font-size:13px;font-weight:700}
.badge i{display:inline-block;width:16px;height:16px;border-radius:50%;background:#8dc63f;box-shadow:inset -4px -3px 0 #4f8a1e}
.meta{font-size:13px;opacity:.9;margin-top:14px;display:flex;flex-wrap:wrap;gap:12px;align-items:center}
.updated{background:rgba(255,255,255,.12);border-radius:999px;padding:5px 12px;font-weight:600}
main{padding:20px 24px 40px}
section.blk{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:24px 26px;margin:18px 0;box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px rgba(15,23,42,.04)}
section.blk h2{margin:0 0 6px;font-size:22px;letter-spacing:-.3px}
section.blk h3{font-size:16px;margin:16px 0 6px}
p.sub{margin:0 0 16px;color:var(--mut);max-width:900px}
.disc{background:#fff;border:1px solid var(--line);border-left:4px solid #f59e0b;border-radius:12px;padding:10px 14px;font-size:13.5px;color:#334155}
.testb{background:#fff3cd;border:1px solid #e0c36b;border-radius:12px;padding:10px 14px;margin-top:12px;font-weight:600}
.cta{display:inline-block;background:var(--brand);color:#fff!important;border-radius:10px;padding:9px 16px;font-size:14px;font-weight:600;margin:4px 8px 4px 0}.cta:hover{text-decoration:none;filter:brightness(1.08)}.cta.alt{background:#eef2f6;color:var(--ink)!important}.urlbox{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0}.urlbox code{flex:1;min-width:220px;background:#f1f5f9;border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12.5px;overflow-wrap:anywhere}
.tour{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin-top:18px}
.tour a{display:block;background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px 16px;color:var(--ink);box-shadow:0 1px 2px rgba(15,23,42,.05)}
.tour a:hover{border-color:#93c5fd;text-decoration:none;box-shadow:0 6px 20px rgba(29,78,216,.10)}
.tour b{display:block;font-size:15px;margin-bottom:2px}.tour span{color:var(--mut);font-size:13px}.tour em{font-style:normal;color:var(--link);font-weight:700;font-size:12px;letter-spacing:.4px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.stat{border:1px solid var(--line);border-radius:12px;padding:14px 16px;background:#f8fafc}
.stat b{display:block;font-size:26px;line-height:1.2;letter-spacing:-.4px}
.stat span{color:var(--mut);font-size:13px}
.cases{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.case{border:1px solid #fecaca;background:linear-gradient(180deg,#fff,#fffafa);border-radius:14px;padding:18px}
.case h3{margin:0 0 2px;font-size:19px}
.case .mint{font:12px ui-monospace,Menlo,Consolas,monospace;color:var(--mut);word-break:break-all}
.pvp{display:flex;gap:10px;margin:12px 0}
.pvp div{flex:1;border-radius:12px;padding:10px 12px}
.pvp .paper{background:#eef2f7}.pvp .pocket{background:var(--badbg)}
.pvp small{display:block;color:var(--mut);font-size:12px}
.pvp b{font-size:24px;letter-spacing:-.4px}
.pvp a.v{color:inherit}.pvp a.v:after,.vf:after{content:" ↗";font-size:11px;color:var(--link);font-weight:600}
.vf{font-size:12px}
.case ul{margin:6px 0 8px;padding-left:18px;font-size:14px}
.range{font-size:12.5px;color:#7c2d12;background:var(--warnbg);border-radius:8px;padding:6px 9px;margin:6px 0}
.rf{margin:10px 0 4px;padding:10px 12px;background:#fff7f7;border:1px solid #fde2e2;border-radius:10px;font-size:13.5px}
.rf b{display:block;font-size:12px;letter-spacing:.5px;color:var(--bad);margin-bottom:3px}
.rf ul{margin:0;padding-left:18px}.rf .ok{color:var(--mut)}
.tablew{overflow:auto;border:1px solid var(--line);border-radius:12px;max-height:680px}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff}
th,td{padding:9px 10px;border-bottom:1px solid #eef2f6;text-align:right;white-space:nowrap;vertical-align:top}
td.w,th.w{white-space:normal;min-width:140px}
th{position:sticky;top:0;background:#f1f5f9;cursor:pointer;user-select:none;z-index:1;font-weight:600;color:#334155}
td.l,th.l{text-align:left}
td small{display:block;color:var(--mut);font-size:11.5px;white-space:normal}
tr.clickable{cursor:pointer}tr.clickable:hover td{background:#f5f9ff}
.hi{background:var(--badbg)}.mid{background:var(--warnbg)}
.flag{display:inline-block;background:#eef2f6;border-radius:999px;padding:1px 8px;margin:1px;font-size:11px;white-space:nowrap}
.flag.r{background:var(--badbg);color:var(--bad)}.flag.u{background:#fff7ed;color:#9a3412}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 12px}
input[type=text],input[type=number],input[type=password]{padding:9px 12px;border:1px solid #cbd5e1;border-radius:10px;font-size:14px;min-width:0}
button{background:var(--brand);color:#fff;border:0;border-radius:10px;padding:9px 16px;font-size:14px;cursor:pointer;font-weight:600}
button.ghost{background:#eef2f6;color:var(--ink)}
button:disabled{opacity:.5;cursor:default}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
.tabs button{background:#eef2f6;color:var(--ink)}.tabs button.on{background:var(--brand);color:#fff}
.walletsum{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:10px 0 12px}
.big{font-size:30px;font-weight:800;letter-spacing:-.6px}
.kept{height:12px;border-radius:6px;background:var(--badbg);overflow:hidden;margin:6px 0}
.kept i{display:block;height:100%;background:var(--acc)}
.note{font-size:13px;color:var(--mut);overflow-wrap:anywhere}
.mono{font:12px ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
details{border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:10px 0;background:#f8fafc}
summary{cursor:pointer;font-weight:600}
.honest{background:#f8fafc;border:1px solid var(--line);border-left:4px solid #64748b;border-radius:10px;padding:10px 14px;font-size:14px;margin:12px 0}
.chart{width:100%;overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12.5px;color:#334155;margin:6px 0}
.legend i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:5px;vertical-align:middle}
.toggle{display:inline-flex;align-items:center;gap:6px;font-size:13.5px;margin:4px 0 8px}
#drawer{display:none;position:fixed;inset:0;background:rgba(10,15,25,.5);z-index:10;padding:16px;overflow:auto}
#drawer .panel{background:#fff;max-width:760px;margin:20px auto;border-radius:18px;padding:22px}
.kv{display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;font-size:14px}
.kv div:nth-child(odd){color:var(--mut)}
.share{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}
.copied{color:var(--acc);font-size:13px;word-break:break-all}
footer{max-width:1200px;margin:0 auto;padding:6px 24px 48px;color:var(--mut);font-size:13px}
.attr{font-size:13px;color:var(--mut);margin:10px 0 0}
@media (max-width:700px){header.top{padding:24px 16px}header.top h1{font-size:27px}header.top p.lead{font-size:15.5px}.pvp b{font-size:19px}.big{font-size:24px}main{padding:10px 12px}section.blk{padding:16px 14px}.kv{grid-template-columns:1fr}
 .tablew{max-height:none;border:0}.rt thead{display:none}.rt,.rt tbody,.rt tr,.rt td{display:block;width:100%}
 .rt tr{border:1px solid var(--line);border-radius:12px;margin:0 0 10px;padding:6px 10px;background:#fff}
 .rt td{border:0;padding:4px 0;text-align:left;white-space:normal;display:grid;grid-template-columns:36% minmax(0,1fr);column-gap:10px;overflow-wrap:anywhere}
 .rt td:before{content:attr(data-label);color:var(--mut);font-size:12px;grid-column:1;grid-row:1 / span 20}
 .rt td>*{grid-column:2;min-width:0}.rt .flag{white-space:normal}.rt td.hi,.rt td.mid{border-radius:6px;padding:4px}}
</style></head><body>
<header class="top"><div class="wrapw">
<h1>Paper vs Pocket</h1>
<p class="lead">What Solana tokens are worth on paper, and what you could actually get out of the pools today.</p>
<nav class="jump"><a href="#case">Case file</a><a href="#lookalike">Lookalike alert</a><a href="#wallet">Check a wallet</a><a href="#blink">Blink</a><a href="#gaps">Top gaps</a><a href="#history">History</a><a href="#method">Methodology</a><a href="#faq">FAQ</a></nav>
<div class="meta"><a class="badge" href="__ATTR__" target="_blank" rel="noopener"><i></i>Data provided by CoinGecko</a><span class="updated" id="updated"></span><span id="snap"></span></div>
</div></header>
<main class="wrapw">
<div class="disc"><b>Educational, not investment advice.</b> __DISCLAIMER__ A red flag is a reason to look closer, not proof of wrongdoing.</div>
<div id="modebanner"></div>
<section class="blk" id="tourbox"><h2>30-second tour</h2><p class="sub">Three links that show what this does. Every one is a shareable URL.</p><div class="tour" id="tour"></div></section>

<section class="blk" id="case"><h2>Case file: when the paper number is not real money</h2>
<p class="sub">The biggest gaps between headline valuation and the money in a token's pools, ranked by gaps that held across daily runs (one odd day is not enough). Every number links to GeckoTerminal so you can check it. A gap is a reason to look closer, not proof of wrongdoing.</p>
<div class="cases" id="cases"></div></section>

<section class="blk" id="stats"><h2>This snapshot at a glance</h2><div class="grid" id="cards"></div></section>

<section class="blk" id="lookalike"><h2>Lookalike alert</h2>
<p class="sub">Tokens whose ticker reads like a major asset (USDT, USDC, SOL, JUP and others) once lookalike letters are folded to Latin, but whose mint is not the one CoinGecko lists for that asset. Each one gets on-chain red-flag checks: mint and freeze authority, top-holder share, and Pyth. Always compare the mint, not the ticker.</p>
<div class="tablew"><table id="lktbl" class="rt"><thead></thead><tbody></tbody></table></div>
<p class="note" id="lknote"></p></section>

<section class="blk" id="wallet"><h2>Check a wallet: paper value vs pocket value</h2>
<p class="sub">Read-only. Holdings come from Solana RPC (both token programs); prices and pool depth from CoinGecko. Nothing is signed and no wallet connection is needed.</p>
<div class="tabs" id="wtabs"></div>
<label class="toggle"><input type="checkbox" id="nosol"> Exclude native SOL (see only the long tail)</label>
<div id="wout"></div>
<details id="livebox"><summary id="livesum">Check any address live in your browser</summary>
<p class="note" id="livenote">Your browser calls a Solana RPC and CoinGecko directly; there is no server. Two things you bring: (1) your own free CoinGecko Demo key, because CoinGecko's onchain token endpoint needs one; it stays in this tab's memory, is sent only to api.coingecko.com, and is never saved. (2) An RPC URL that accepts browser requests: the public api.mainnet-beta endpoint refuses token-account lookups from browsers, so use your own provider URL (free tiers work). No key or RPC? Run <code>python3 pvp.py --live --wallet ADDRESS</code>.</p>
<div class="controls"><input type="text" id="waddr" placeholder="Solana wallet address" style="flex:2;min-width:240px">
<input type="password" id="wkey" placeholder="Your CoinGecko Demo API key" autocomplete="off" style="flex:1;min-width:200px">
<button id="wgo">Check wallet</button></div>
<div class="controls" id="rpcrow"><label class="note">RPC <input type="text" id="wrpc" value="" placeholder="https://your-rpc-provider/…" style="min-width:280px"></label>
<label class="note">Max tokens to price <input type="number" id="wmax" value="300" min="1" max="1500" style="width:90px"></label></div>
<div id="wstatus" class="note"></div></details>
</section>

<section class="blk" id="blink" style="display:none"><h2>Use it anywhere: the Blink</h2>
<p class="sub">The same check as a Solana Action (a "Blink"). Open it in any Blink-aware place, such as dial.to, a Blink-enabled wallet or an X post, and get the answer in one click. Two buttons: <b>Check token</b> (paste a mint) and <b>Check my wallet</b> (paper value vs what the pools could pay).</p>
<p><a class="cta" id="blinkgo" href="#" target="_blank" rel="noopener">Open the Blink on dial.to</a><a class="cta alt" id="blinkjson" href="#" target="_blank" rel="noopener">Action metadata (JSON)</a></p>
<div class="urlbox"><span class="note">Actions URL</span><code id="blinkurl"></code><button id="blinkcopy" type="button">Copy</button></div>
<p class="note"><b>Read-only. It never asks you to sign.</b> It returns an inline result, never a transaction, so there is nothing to approve and no wallet connection is needed beyond the address your Blink client already sends. Token answers come from the latest published snapshot on this page (refreshed after every daily run, no redeploy); wallet answers use live CoinGecko prices and Solana balances through the same small proxy. Estimates only; educational, not investment advice. Data provided by CoinGecko. Details: <a href="https://github.com/sl6an2165/paper-vs-pocket/blob/main/BLINK.md" target="_blank" rel="noopener">BLINK.md</a>.</p></section>

<section class="blk" id="gaps"><h2>Top gaps: valuation vs sellable liquidity</h2>
<p class="sub">Solana tokens from CoinGecko's top pools by 24h volume. Click a row for details, on-chain red flags and a shareable link. Click a header to sort.</p>
<div class="controls"><input type="text" id="q" placeholder="Search symbol, name or mint">
<label class="note">Min main-pool TVL $ <input type="number" id="minTvl" value="0" min="0" step="1000" style="width:110px"></label>
<label class="note"><input type="checkbox" id="onlyFlag"> Flagged only</label><span id="count" class="note"></span></div>
<div class="tablew"><table id="tbl" class="rt"><thead></thead><tbody></tbody></table></div>
<p class="attr">On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a> via the <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko API</a>.</p></section>

<section class="blk" id="history"><h2>History: how gaps move day to day</h2>
<p class="sub">Every daily run saves a dated CSV in <code>history/</code>. Liquidity that drains while the valuation stays put is the pattern to watch, and numbers that jump wildly are labelled unstable.</p>
<div id="hist"></div></section>

<section class="blk" id="method"><h2>Methodology and assumptions</h2>__METHOD__</section>

<section class="blk" id="faq"><h2>FAQ</h2>
<details><summary>Why not just use DexScreener, Birdeye or RugCheck?</summary><p>Those are excellent for one token or one pair at a time. A DexScreener pair page shows that pair's FDV and liquidity; RugCheck lists risks such as low liquidity or unlocked LP for one mint. Paper vs Pocket answers a different question across the whole market at once: ranked by how far the headline valuation outruns the token-side liquidity in all of its pools, with an estimated cost of exiting $1k and $10k, lookalike tickers checked against CoinGecko's own canonical mints, a per-wallet "what could I actually get out" total, and a dated history so you can see liquidity drain over time. It is open source and runs from a static page.</p></details>
<details><summary>Can an oracle tell me a token is a scam?</summary><p>No. Oracles such as Pyth publish prices for established assets. We use Pyth's public feed list as one signal: if a token calls itself USDT, real USDT has a Pyth feed, and this mint is not CoinGecko's canonical USDT mint, that is worth knowing. Pyth's list names assets, not Solana mints, so we never claim a feed belongs to a mint. The stronger checks are on the token itself: whether mint and freeze authority are still set, and how concentrated the holders are. All of these are red flags, not verdicts.</p></details>
<details><summary>Is this telling me to buy or sell anything?</summary><p>No. It describes public data. It never recommends buying, selling or holding any token.</p></details>
<details><summary>How accurate are the exit estimates?</summary><p>They are rough. Constant-product maths at a consistent mid price, ignoring fees, MEV and routing. Concentrated-liquidity pools can be deeper or shallower near the price than TVL suggests. Treat the numbers as an order of magnitude, and see the UNSTABLE and CIRCULAR TVL labels.</p></details>
<details><summary>Does the wallet check need my keys or a wallet connection?</summary><p>Never. It reads public balances from Solana RPC with your address only. No signing, no seed phrase, no private key, ever.</p></details>
<details><summary>Can I run it myself?</summary><p>Yes. <code>make demo</code> rebuilds this page from recorded real CoinGecko and Solana responses with no key in under a second. <code>make live</code> uses your own free Demo key from an environment variable.</p></details>
</section>
</main>
<div id="drawer"><div class="panel" id="dpanel"></div></div>
<footer>__DISCLAIMER__<br>Data provided by <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko</a>. On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a>. Wallet balances, mint accounts and holder lists from Solana RPC. Pyth feed list from Pyth Hermes. Not affiliated with or endorsed by CoinGecko or Pyth. Generated __GENERATED__ UTC.</footer>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function(){
'use strict';
var P=JSON.parse(document.getElementById('payload').textContent);
var PMAX=600,rows=P.rows||[],meta=P.meta||{},sum=P.summary||{},LK=P.lookalikes||[],CASES=P.cases||[],WAL=P.wallets||[],HIST=P.history||{},TRUST=P.trust||{},DAYS=meta.days||[],PROXY=meta.proxy_url||'';
var MINT_RE=/^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
function $(id){return document.getElementById(id);}
function el(t,txt,cls){var e=document.createElement(t);if(txt!==undefined&&txt!==null)e.textContent=txt;if(cls)e.className=cls;return e;}
function nz(v){return v===null||v===undefined||v==='';}
function usd(v){if(nz(v))return '–';var a=Math.abs(v);
 if(a>=1e12)return '$'+(v/1e12).toFixed(2)+'T';if(a>=1e9)return '$'+(v/1e9).toFixed(2)+'B';if(a>=1e6)return '$'+(v/1e6).toFixed(2)+'M';
 if(a>=1e3)return '$'+(v/1e3).toFixed(1)+'k';if(a>=1)return '$'+v.toFixed(2);if(a===0)return '$0';return '$'+v.toPrecision(3);}
function pct(v){return nz(v)?'–':(v<0.01&&v>0?v.toPrecision(2):v.toFixed(2))+'%';}
function xx(v){if(nz(v))return '–';return v>=1e9?(v/1e9).toFixed(2)+'B×':v>=1e6?(v/1e6).toFixed(2)+'M×':v>=1e4?Math.round(v).toLocaleString('en-US')+'×':v.toFixed(1)+'×';}
function short(m){return m?m.slice(0,4)+'…'+m.slice(-4):'';}
function link(href,txt){var a=el('a',txt);a.href=href;a.target='_blank';a.rel='noopener';return a;}
function gtToken(m){return 'https://www.geckoterminal.com/solana/tokens/'+encodeURIComponent(m)+'?utm_source=paper-vs-pocket&utm_medium=referral';}
function gtPool(p){return 'https://www.geckoterminal.com/solana/pools/'+encodeURIComponent(p)+'?utm_source=paper-vs-pocket&utm_medium=referral';}
function baseUrl(){return location.href.split('#')[0];}
function shareRow(parent,hash,label){var d=el('div',undefined,'share');var b=el('button',label||'Copy shareable link','ghost');var s=el('span','','copied');
 var url=baseUrl()+'#'+hash;b.addEventListener('click',function(){var done=function(){s.textContent='Copied: '+url;};
 if(navigator.clipboard){navigator.clipboard.writeText(url).then(done,function(){s.textContent=url;});}else{s.textContent=url;}});
 d.appendChild(b);d.appendChild(s);parent.appendChild(d);}
function pad(n){return (n<10?'0':'')+n;}
var MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
function dubai(utc){if(!utc)return '';var d=new Date(String(utc).replace(' ','T')+':00Z');if(isNaN(d))return utc;var x=new Date(d.getTime()+4*3600e3);
 return x.getUTCDate()+' '+MON[x.getUTCMonth()]+' '+x.getUTCFullYear()+', '+pad(x.getUTCHours())+':'+pad(x.getUTCMinutes())+' Dubai time (UTC+4)';}
function dshort(ds){var p=String(ds).split('-');return p.length===3?(+p[2])+' '+MON[+p[1]-1]:ds;}
function vlink(href,txt){var a=link(href,txt);a.className='v';a.title='Verify on GeckoTerminal';return a;}
function labelize(t){var hs=Array.prototype.map.call(t.querySelectorAll('thead th'),function(h){return h.textContent;});
 Array.prototype.forEach.call(t.querySelectorAll('tbody tr'),function(r){Array.prototype.forEach.call(r.children,function(td,i){if(hs[i])td.setAttribute('data-label',hs[i]);});});}
function redFlags(m,box){var t=TRUST[m];if(!t)return;var d=el('div',undefined,'rf');var rf=t.red_flags||[];
 d.appendChild(el('b',(rf.length?rf.length+' ON-CHAIN RED FLAG'+(rf.length>1?'S':''):'ON-CHAIN CHECKS')+' · read '+dubai(t.checked)));var ul=el('ul');
 rf.forEach(function(f){ul.appendChild(el('li',f));});
 if(t.mint_authority_set===false)ul.appendChild(el('li','Mint authority revoked: supply is fixed.','ok'));
 if(t.freeze_authority_set===false)ul.appendChild(el('li','No freeze authority.','ok'));
 (t.notes||[]).forEach(function(n){ul.appendChild(el('li',n,'ok'));});
 if(t.pyth&&t.pyth.text)ul.appendChild(el('li','Pyth: '+t.pyth.text,'ok'));
 if(t.error_mint)ul.appendChild(el('li','Mint account could not be read this run.','ok'));
 if(t.error_holders)ul.appendChild(el('li','Holder list could not be read this run (public RPC limit).','ok'));
 if(t.program)ul.appendChild(el('li','Token program: '+t.program+'.','ok'));
 d.appendChild(ul);box.appendChild(d);}
function rangeNote(r,box){if(!r||(r.days_seen||0)<2)return;var t='Over '+r.days_seen+' daily runs: token in pools ranged '+usd(r.reserve_min)+' to '+usd(r.reserve_max)+'; gap '+xx(r.gap_min)+' to '+xx(r.gap_max)+(r.gap_days_1000?' (above 1,000× on '+r.gap_days_1000+' of '+r.days_seen+' days)':'')+'.';
 box.appendChild(el('div',(r.unstable?'UNSTABLE: ':'')+t,'range'));}
/* header + banner */
$('updated').textContent=(meta.mode==='live'?'Last updated ':'Snapshot ')+dubai(meta.generated);
$('snap').textContent=[(sum.tokens||0)+' tokens',DAYS.length?DAYS.length+' daily run'+(DAYS.length>1?'s':'')+' ('+dshort(DAYS[0])+(DAYS.length>1?' – '+dshort(DAYS[DAYS.length-1]):'')+')':'',meta.mode==='test'?'synthetic sample':'',meta.calls_note].filter(Boolean).join(' · ');
if(meta.mode==='test'){$('modebanner').appendChild(el('div','TEST MODE: SYNTHETIC sample data, not real market data. Do not quote these numbers.','testb'));}
if(meta.mode==='demo'){$('modebanner').appendChild(el('div','DEMO MODE: rebuilt offline from recorded real CoinGecko responses (snapshot '+dubai(meta.source_snapshot)+'). Values are not live.','testb'));}
/* 30-second tour */
(function(){var box=$('tour');function item(n,href,t,sub){var a=el('a');a.href=href;a.appendChild(el('em','STEP '+n));a.appendChild(el('b',t));a.appendChild(el('span',sub));box.appendChild(a);}
 var c=CASES[0];if(c)item(1,'#token='+c.address,c.symbol+': '+usd(c.valuation_usd)+' on paper, '+usd(c.token_side_reserve_all_pools_usd)+' in its pools','Open the token card: numbers, red flags, history, share link.');
 var w=WAL[0];if(w)item(2,'#wallet='+w.owner,(w.label||short(w.owner)).replace(' (public)','')+': '+usd(w.paper_usd)+' on paper vs '+usd(w.pocket_usd),'What a real wallet could sell for, holding by holding.');
 item(3,'#lookalike',LK.length+' lookalike stablecoin'+(LK.length===1?'':'s')+' flagged','Tickers that read as USDT or USDC but are not the canonical mint.');
 if(!box.children.length)$('tourbox').style.display='none';})();
/* case file */
(function(){var box=$('cases');if(!CASES.length){box.appendChild(el('p','No token in this snapshot crossed the case-file bar (valuation of $1M or more and a gap above 1,000×).','note'));return;}
 CASES.forEach(function(c){var d=el('div',undefined,'case');d.appendChild(el('h3',c.symbol+' · '+c.name));d.appendChild(el('div',c.address,'mint'));
  var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper ('+(c.valuation_basis==='fdv'?'FDV':'market cap')+')'));var ab=el('b');ab.appendChild(vlink(gtToken(c.address),usd(c.valuation_usd)));a.appendChild(ab);
  var b=el('div',undefined,'pocket');b.appendChild(el('small','Token held in all its pools'));var bb=el('b');bb.appendChild(vlink(gtToken(c.address),usd(c.token_side_reserve_all_pools_usd)));b.appendChild(bb);pv.appendChild(a);pv.appendChild(b);d.appendChild(pv);rangeNote(c,d);
  var ul=el('ul');function li(t){ul.appendChild(el('li',t));}
  li('Headline valuation is '+xx(c.gap_ratio)+' the token-side liquidity across all pools.');
  function lil(parts){var x=el('li');parts.forEach(function(q){x.appendChild(typeof q==='string'?document.createTextNode(q):q);});ul.appendChild(x);}
  if(!nz(c.main_pool_tvl_usd))lil(['Its main pool reports ',c.main_pool?vlink(gtPool(c.main_pool),usd(c.main_pool_tvl_usd)):usd(c.main_pool_tvl_usd),' TVL, of which ',c.main_pool?vlink(gtPool(c.main_pool),usd(c.main_pool_quote_side_usd)):usd(c.main_pool_quote_side_usd),' is the other side of the pair (what a seller would actually receive).']);
  if(!nz(c.volume_24h_usd))lil(['Reported 24h volume: ',c.main_pool?vlink(gtPool(c.main_pool),usd(c.volume_24h_usd)):usd(c.volume_24h_usd),(nz(c.buys_24h)?'':' from '+c.buys_24h+' buys and '+c.sells_24h+' sells in the main pool')+'.']);
  if(!nz(c.sell_10k_loss_pct_main))li('Estimated loss on a $10k sale, even on the generous model: '+pct(c.sell_10k_loss_pct_main)+'.');
  if(c.lookalike){var L=c.lookalike;li((L.letters&&L.letters.length?'Ticker reads as '+L.looks_like+' but uses '+L.letters.length+' non-Latin lookalike letters':'Same ticker as '+L.looks_like+', but a different mint')+'; the canonical '+L.looks_like+' mint on CoinGecko is '+short(L.canonical_mint)+'.');}
  if(!nz(c.pool_age_days))li('Main pool age: '+c.pool_age_days+' days.');
  (c.unstable_reasons||[]).forEach(function(t){li('Unstable number: '+t+'.');});
  d.appendChild(ul);redFlags(c.address,d);var p=el('p',undefined,'note');p.appendChild(document.createTextNode('Verify on GeckoTerminal: '));p.appendChild(link(gtToken(c.address),'token on GeckoTerminal'));
  if(c.main_pool){p.appendChild(document.createTextNode(' · '));p.appendChild(link(gtPool(c.main_pool),'main pool'));}d.appendChild(p);
  shareRow(d,'token='+c.address);box.appendChild(d);});})();
/* stats */
(function(){var g=$('cards');function card(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v));c.appendChild(el('span',l));g.appendChild(c);}
 card(String(sum.tokens||0),'Solana tokens analysed');card(String(sum.gap_over||0),'valued at more than '+meta.gap_flag+'× their token-side liquidity');
 card(String(sum.loss10k_over||0)+' of '+(sum.with_loss||0),'where a $10k sale is estimated to lose more than '+meta.loss_flag+'%');
 card(nz(sum.median_loss_10k)?'–':pct(sum.median_loss_10k),'median estimated loss on a $10k sale');card(String(LK.length),'lookalike or same-ticker tokens flagged');})();
/* lookalike table */
(function(){var th=document.querySelector('#lktbl thead'),tb=document.querySelector('#lktbl tbody');var tr=el('tr');
 [['Ticker shown','l'],['Mint','l'],['Valuation',''],['Token in pools',''],['Gap',''],['On-chain red flags','l w']].forEach(function(h){tr.appendChild(el('th',h[0],h[1]));});th.appendChild(tr);
 var list=LK.slice().sort(function(a,b){return (b.severity-a.severity)||((b.valuation_usd||0)-(a.valuation_usd||0));});
 if(!list.length){var r=el('tr');var td=el('td','No lookalikes found in this snapshot.','l');td.colSpan=6;r.appendChild(td);tb.appendChild(r);}
 list.forEach(function(x){var r=el('tr',undefined,'clickable');r.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(x.address);});
  var c0=el('td',undefined,'l');c0.appendChild(el('b',x.symbol+' → reads as '+x.looks_like));var fl=el('span',x.level,'flag'+(x.severity>=3?' r':''));var sm=el('small');sm.appendChild(fl);c0.appendChild(sm);
  if(x.letters&&x.letters.length)c0.appendChild(el('small',x.letters.join(' · ')));r.appendChild(c0);
  var c1=el('td',undefined,'l mono');c1.appendChild(vlink(gtToken(x.address),short(x.address)));r.appendChild(c1);
  var c2=el('td');c2.appendChild(vlink(gtToken(x.address),usd(x.valuation_usd)));r.appendChild(c2);
  var c3=el('td');c3.appendChild(vlink(gtToken(x.address),usd(x.token_side_reserve_all_pools_usd)));if(x.unstable)c3.appendChild(el('small','unstable','flag u'));r.appendChild(c3);
  r.appendChild(el('td',xx(x.gap_ratio)));
  var c5=el('td',undefined,'l w');var t=TRUST[x.address];if(t){var rf=t.red_flags||[];c5.appendChild(el('b',rf.length?rf.length+' red flag'+(rf.length>1?'s':''):'none found'));
   rf.slice(0,3).forEach(function(f){c5.appendChild(el('small','• '+f.split(':')[0]));});if(t.pyth&&t.pyth.status==='canonical_has_feed')c5.appendChild(el('small','• Real '+x.looks_like+' has a Pyth feed; this mint is not it'));}
  else c5.appendChild(el('small','not checked this run'));r.appendChild(c5);tb.appendChild(r);});
 labelize(document.getElementById('lktbl'));
 $('lknote').textContent='Canonical mints come from CoinGecko /coins/list (include_platform=true): '+Object.keys(meta.canonical||{}).map(function(k){return k+' '+short(meta.canonical[k]);}).join(', ')+'. Click a row for the full on-chain checks.';})();
/* gap table */
var COLS=[['symbol','Token','l',null],['valuation_usd','Valuation',null,usd],['token_side_reserve_all_pools_usd','Token in pools',null,usd],
['gap_ratio','Gap',null,xx],['sell_1k_loss_pct_main','Loss $1k',null,pct],['sell_10k_loss_pct_main','Loss $10k',null,pct],
['volume_24h_usd','24h volume',null,usd],['liq_change_pct_vs_prev_snapshot','Liq. vs prev.',null,pct],['flags','Flags','l w',null]];
var sortKey='gap_ratio',sortDir=-1;
(function(){var tr=el('tr');COLS.forEach(function(c){var th=el('th',c[1],c[2]);th.addEventListener('click',function(){if(sortKey===c[0])sortDir=-sortDir;else{sortKey=c[0];sortDir=-1;}render();});tr.appendChild(th);});document.querySelector('#tbl thead').appendChild(tr);})();
function flagsCell(td,v){(v?v.split(' | '):[]).forEach(function(f){td.appendChild(el('span',f,'flag'+(/UNSTABLE|CIRCULAR/.test(f)?' u':/GAP|EXIT|NO USABLE|SUSPECT|UNUSUAL|LIQ DOWN/.test(f)?' r':'')));});}
function render(){var q=$('q').value.toLowerCase(),minT=parseFloat($('minTvl').value)||0,only=$('onlyFlag').checked;
 var list=rows.filter(function(r){if(q&&(r.symbol+' '+r.name+' '+r.address).toLowerCase().indexOf(q)<0)return false;if((r.main_pool_tvl_usd||0)<minT)return false;if(only&&!r.flags)return false;return true;});
 list.sort(function(a,b){var x=a[sortKey],y=b[sortKey],xn=nz(x),yn=nz(y);if(xn&&yn)return 0;if(xn)return 1;if(yn)return -1;if(typeof x==='string')return sortDir*x.localeCompare(y);return sortDir*(x-y);});
 var tb=document.querySelector('#tbl tbody');tb.textContent='';
 list.forEach(function(r){var tr=el('tr',undefined,'clickable');tr.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(r.address);});
  COLS.forEach(function(c){var v=r[c[0]],td=el('td',undefined,c[2]);if(c[0]==='flags'){flagsCell(td,v);var tt=TRUST[r.address];if(tt&&(tt.red_flags||[]).length)td.appendChild(el('span',tt.red_flags.length+' on-chain red flag'+(tt.red_flags.length>1?'s':''),'flag r'));}
   else if(c[0]==='symbol'){td.appendChild(el('b',r.symbol));td.appendChild(el('small',r.name&&r.name!==r.symbol?r.name:short(r.address)));}
   else if(c[0]==='valuation_usd'||c[0]==='token_side_reserve_all_pools_usd'){if(nz(v))td.textContent='–';else td.appendChild(vlink(gtToken(r.address),c[3](v)));}
   else if(c[0]==='volume_24h_usd'&&r.main_pool&&!nz(v)){td.appendChild(vlink(gtPool(r.main_pool),c[3](v)));}
   else td.textContent=c[3]?c[3](v):(nz(v)?'':String(v));
   if(c[0]==='sell_10k_loss_pct_main'&&!nz(v))td.className=v>meta.loss_flag?'hi':(v>meta.loss_flag/2?'mid':'');
   if(c[0]==='gap_ratio'&&!nz(v))td.className=v>meta.gap_flag?'hi':(v>meta.gap_flag/2?'mid':'');tr.appendChild(td);});tb.appendChild(tr);});
 labelize(document.getElementById('tbl'));$('count').textContent=list.length+' of '+rows.length+' shown';}
['q','minTvl','onlyFlag'].forEach(function(id){$(id).addEventListener('input',render);});render();
/* sparkline */
function spark(series,key){var pts=series.filter(function(p){return !nz(p[key]);});var w=320,h=70;var svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 svg.setAttribute('viewBox','0 0 '+w+' '+h);svg.setAttribute('width','100%');svg.setAttribute('height',h);
 if(pts.length<2){var t=document.createElementNS('http://www.w3.org/2000/svg','text');t.setAttribute('x',4);t.setAttribute('y',38);t.setAttribute('font-size','12');t.setAttribute('fill','#5b6472');
  t.textContent=pts.length?'One day so far ('+pts[0].date+'). A point is added each day.':'No history yet.';svg.appendChild(t);return svg;}
 var vs=pts.map(function(p){return Math.log10(Math.max(p[key],1e-9));});var mn=Math.min.apply(null,vs),mx=Math.max.apply(null,vs);if(mx===mn){mx+=1;}
 var d=pts.map(function(p,i){return (i?'L':'M')+(6+i*(w-12)/(pts.length-1)).toFixed(1)+' '+(h-8-(vs[i]-mn)/(mx-mn)*(h-16)).toFixed(1);}).join(' ');
 var path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',d);path.setAttribute('fill','none');path.setAttribute('stroke','#0f2a44');path.setAttribute('stroke-width','2');svg.appendChild(path);return svg;}
/* history section */
var PALETTE=['#1d4ed8','#dc2626','#16a34a','#9333ea','#ea580c','#0891b2'];
function lineChart(series,dates,key,title){var W=1000,H=260,L=64,R=16,T=18,B=34;var wrap=el('div',undefined,'chart');wrap.appendChild(el('h3',title));
 var svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('width','100%');
 function S(t,at){var e=document.createElementNS('http://www.w3.org/2000/svg',t);for(var k in at)e.setAttribute(k,at[k]);svg.appendChild(e);return e;}
 var vals=[];series.forEach(function(s){s.pts.forEach(function(p){if(p[key]>0)vals.push(Math.log10(p[key]));});});if(!vals.length)return null;
 var mn=Math.floor(Math.min.apply(null,vals)),mx=Math.ceil(Math.max.apply(null,vals));if(mx===mn)mx+=1;
 function X(i){return dates.length<2?L+(W-L-R)/2:L+i*(W-L-R)/(dates.length-1);}function Y(v){return T+(H-T-B)*(1-(Math.log10(v)-mn)/(mx-mn));}
 for(var e=mn;e<=mx;e++){var y=T+(H-T-B)*(1-(e-mn)/(mx-mn));S('line',{x1:L,x2:W-R,y1:y,y2:y,stroke:'#e2e8f0'});var tx=S('text',{x:L-8,y:y+4,'text-anchor':'end','font-size':12,fill:'#64748b'});tx.textContent=usd(Math.pow(10,e));}
 dates.forEach(function(d,i){var tx=S('text',{x:X(i),y:H-10,'text-anchor':'middle','font-size':12,fill:'#64748b'});tx.textContent=dshort(d);});
 var leg=el('div',undefined,'legend');
 series.forEach(function(s,si){var col=PALETTE[si%PALETTE.length];var pts=[];dates.forEach(function(d,i){s.pts.forEach(function(p){if(p.date===d&&p[key]>0)pts.push([X(i),Y(p[key])]);});});
  if(pts.length>1)S('path',{d:pts.map(function(q,i){return (i?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1);}).join(' '),fill:'none',stroke:col,'stroke-width':2.5});
  pts.forEach(function(q){S('circle',{cx:q[0],cy:q[1],r:4,fill:col});});var li=el('span');var i=el('i');i.style.background=col;li.appendChild(i);li.appendChild(document.createTextNode(s.label));leg.appendChild(li);});
 wrap.appendChild(svg);wrap.appendChild(leg);return wrap;}
(function(){var box=$('hist');var ds=DAYS.slice();if(!ds.length){Object.keys(HIST).forEach(function(m){HIST[m].forEach(function(p){if(ds.indexOf(p.date)<0)ds.push(p.date);});});ds.sort();}
 box.appendChild(el('p','Daily runs recorded: '+(ds.length?ds.length+' ('+ds.map(dshort).join(', ')+')':'none yet')+'.','note'));
 var pick=[],seen={};CASES.concat(LK).forEach(function(c){if(!seen[c.address]&&HIST[c.address]&&pick.length<6){seen[c.address]=1;pick.push({label:c.symbol+' '+short(c.address),pts:HIST[c.address]});}});
 if(pick.length&&ds.length){var ch=lineChart(pick,ds,'reserve','Token-side liquidity in all pools, case-file and lookalike tokens (log scale)');if(ch)box.appendChild(ch);
  var ch2=lineChart(pick,ds,'valuation','Headline valuation, same tokens (log scale)');if(ch2)box.appendChild(ch2);}
 var unst=rows.concat(LK).filter(function(r){return r.unstable;});var useen={};unst=unst.filter(function(r){if(useen[r.address])return false;useen[r.address]=1;return true;});
 if(unst.length){var h=el('div',undefined,'honest');h.appendChild(el('b','Honest note on unstable numbers. '));
  h.appendChild(document.createTextNode('CoinGecko reports pool liquidity in dollars, and for thin or self-paired pools that dollar value comes from the token\u2019s own price. When a token\u2019s pools are priced against another lookalike token, one day\u2019s reading can jump by a factor of a million and drop back the next day. We do not hide those days. We label the number UNSTABLE or CIRCULAR TVL, show the full range, and rank the case file by gaps that held on two or more days. Unstable this run: '));
  h.appendChild(document.createTextNode(unst.slice(0,6).map(function(r){return r.symbol+' '+short(r.address)+' ('+(r.unstable_reasons||[]).join('; ')+')';}).join(' · ')+'.'));box.appendChild(h);}
 var movers=rows.filter(function(r){return !nz(r.liq_change_pct_vs_prev_snapshot);}).sort(function(a,b){return a.liq_change_pct_vs_prev_snapshot-b.liq_change_pct_vs_prev_snapshot;}).slice(0,8);
 if(movers.length){box.appendChild(el('h3','Biggest liquidity drops since the previous day'));var ul=el('ul');movers.forEach(function(r){ul.appendChild(el('li',r.symbol+': token-side liquidity '+pct(r.liq_change_pct_vs_prev_snapshot)+', gap now '+xx(r.gap_ratio)+(r.unstable?' (unstable)':'')));});box.appendChild(ul);}
 else{box.appendChild(el('p','Day-over-day changes appear once two daily runs exist. Click any token to see its gap and liquidity trend.','note'));}})();
/* token drawer */
function openToken(m){var r=null,i;for(i=0;i<rows.length;i++)if(rows[i].address===m)r=rows[i];var lk=null;for(i=0;i<LK.length;i++)if(LK[i].address===m)lk=LK[i];
 if(!r&&lk)r=lk;if(!r)return;var p=$('dpanel');p.textContent='';var close=el('button','Close','ghost');close.style.float='right';close.addEventListener('click',closeDrawer);p.appendChild(close);
 p.appendChild(el('h2',r.symbol+' · '+r.name));p.appendChild(el('div',r.address,'mono'));
 var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper'));var ab=el('b');ab.appendChild(vlink(gtToken(m),usd(r.valuation_usd)));a.appendChild(ab);
 var b=el('div',undefined,'pocket');b.appendChild(el('small','Token in all pools'));var bb=el('b');bb.appendChild(vlink(gtToken(m),usd(r.token_side_reserve_all_pools_usd)));b.appendChild(bb);pv.appendChild(a);pv.appendChild(b);p.appendChild(pv);rangeNote(r,p);(r.unstable_reasons||[]).forEach(function(t){p.appendChild(el('p','Unstable number: '+t+'.','note'));});redFlags(m,p);
 var kv=el('div',undefined,'kv');function k(n,v){kv.appendChild(el('div',n));kv.appendChild(el('div',v));}
 k('Gap (valuation ÷ token in pools)',xx(r.gap_ratio));k('Est. loss selling $1k',pct(r.sell_1k_loss_pct_main));k('Est. loss selling $10k',pct(r.sell_10k_loss_pct_main));
 k('Valuation basis',r.valuation_basis||'–');k('Price',usd(r.price_usd));function kl(n,href,v){kv.appendChild(el('div',n));var d=el('div');if(href&&v!=='–')d.appendChild(vlink(href,v));else d.textContent=v;kv.appendChild(d);}
 kl('Main pool TVL',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_tvl_usd));kl('Main pool other side',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_quote_side_usd));
 kl('24h volume',r.main_pool&&gtPool(r.main_pool),usd(r.volume_24h_usd));k('Main DEX',r.main_dex||'–');k('Pool age (days)',nz(r.pool_age_days)?'–':String(r.pool_age_days));k('Model',r.model_note||'–');p.appendChild(kv);
 if(r.flags){var f=el('p');flagsCell(f,r.flags);p.appendChild(f);}
 if(lk){p.appendChild(el('p','Lookalike: reads as '+lk.looks_like+' ('+lk.level+'). Canonical mint per CoinGecko: '+lk.canonical_mint+'.'+(lk.letters&&lk.letters.length?' Letters: '+lk.letters.join(', '):''),'note'));}
 var hs=HIST[m]||[];p.appendChild(el('h3','Gap over time'));p.appendChild(spark(hs,'gap'));p.appendChild(el('h3','Token-side liquidity over time'));p.appendChild(spark(hs,'reserve'));
 var lp=el('p',undefined,'note');lp.appendChild(link(gtToken(m),'Open on GeckoTerminal'));if(r.main_pool){lp.appendChild(document.createTextNode(' · '));lp.appendChild(link(gtPool(r.main_pool),'main pool'));}p.appendChild(lp);
 shareRow(p,'token='+m);p.appendChild(el('p','On-chain data provided by GeckoTerminal via the CoinGecko API. Educational, not investment advice.','note'));
 $('drawer').style.display='block';if(location.hash!=='#token='+m)history.replaceState(null,'','#token='+m);}
function closeDrawer(){$('drawer').style.display='none';if(/^#token=/.test(location.hash))history.replaceState(null,'','#gaps');}
$('drawer').addEventListener('click',function(e){if(e.target===$('drawer'))closeDrawer();});
document.addEventListener('keydown',function(e){if(e.key==='Escape')closeDrawer();});
/* wallets */
var CURW=null;
function renderWallet(w,box){CURW=w;box.textContent='';var nos=$('nosol').checked&&!nz(w.sol_paper_usd);var h=el('div');h.appendChild(el('div','Wallet '+w.owner,'mono'));
 h.appendChild(el('div',(w.live?'Checked live in your browser ':'Checked ')+dubai(w.generated||'')+' · '+w.mints_held+' tokens held · '+w.priced+' priced · '+Math.max(0,w.unpriced-(w.not_priced_over_limit||0))+' with no CoinGecko price'+(w.not_priced_over_limit?' · '+w.not_priced_over_limit+' not priced (limit)':'')+' · '+(w.token_accounts||0)+' token accounts ('+(w.empty_accounts||0)+' empty)','note'));box.appendChild(h);
 var s=el('div',undefined,'walletsum');function cell(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v,'big'));c.appendChild(el('span',l));s.appendChild(c);}
 var PA=w.paper_usd,PO=w.pocket_usd;if(nos){PA=PA-(w.sol_paper_usd||0);PO=PO-(w.sol_pocket_usd||0);}var KP=PA>0?100*PO/PA:null;
 cell(usd(PA),'on paper (price × balance)'+(nos?', without native SOL':''));cell(usd(PO),'estimated if each holding were sold into its pools');cell(usd(PA-PO),'lost to thin liquidity or no market');
 cell(nz(KP)?'–':pct(KP),'of the paper value you could get out');box.appendChild(s);
 if(!nz(KP)){var bar=el('div',undefined,'kept');var i=el('i');i.style.width=Math.max(0,Math.min(100,KP))+'%';bar.appendChild(i);box.appendChild(bar);}
 var tw=el('div',undefined,'tablew');var t=el('table');t.className='rt';var th=el('thead');var tr=el('tr');
 ['Token','Amount','Paper value','Token in pools','Est. you get','Lost','Loss $1k','Status'].forEach(function(x,j){tr.appendChild(el('th',x,j===0?'l':(j===7?'l w':'')));});th.appendChild(tr);t.appendChild(th);
 var tb=el('tbody');(w.holdings||[]).forEach(function(x){if(nos&&x.mint==='So11111111111111111111111111111111111111112')return;var r=el('tr');var c0=el('td',undefined,'l');c0.appendChild(el('b',x.symbol||short(x.mint)));c0.appendChild(el('div',short(x.mint),'note mono'));r.appendChild(c0);
  r.appendChild(el('td',nz(x.amount)?'–':(x.amount>=1e6?(x.amount/1e6).toFixed(2)+'M':x.amount.toLocaleString('en-US',{maximumFractionDigits:4}))));r.appendChild(el('td',usd(x.paper_usd)));
  r.appendChild(el('td',usd(x.reserve_usd)));r.appendChild(el('td',usd(x.pocket_usd)));var lt=el('td',pct(x.loss_pct));if(!nz(x.loss_pct))lt.className=x.loss_pct>50?'hi':(x.loss_pct>10?'mid':'');r.appendChild(lt);
  r.appendChild(el('td',pct(x.loss_1k_pct)));var st=el('td',undefined,'l w');st.appendChild(el('span',x.status,'note'));if(x.flags){st.appendChild(el('br'));flagsCell(st,x.flags);}r.appendChild(st);tb.appendChild(r);});
 t.appendChild(tb);tw.appendChild(t);labelize(t);box.appendChild(tw);
 if(w.not_priced_over_limit>0)box.appendChild(el('p','Priced native SOL and the '+(w.mints_held-w.not_priced_over_limit-1)+' largest balances first. '+w.not_priced_over_limit+' smaller balances were not priced (limit), so the totals can only be higher.','note'));
 if(w.holdings_hidden)box.appendChild(el('p',w.holdings_hidden+' smaller holdings not shown here (full list in wallets/'+w.owner+'.csv).','note'));
 shareRow(box,'wallet='+w.owner);box.appendChild(el('p','Prices and pool depth: CoinGecko onchain data. Balances: Solana RPC. Estimates only; educational, not investment advice.','attr'));}
var wtabs=$('wtabs'),wout=$('wout');
$('nosol').addEventListener('change',function(){if(CURW)renderWallet(CURW,wout);});
function showWallet(addr){var w=null;WAL.forEach(function(x){if(x.owner===addr)w=x;});Array.prototype.forEach.call(wtabs.children,function(b){b.className=b.getAttribute('data-a')===addr?'on':'';});
 if(w){renderWallet(w,wout);return true;}return false;}
WAL.forEach(function(w){var b=el('button',(w.label||short(w.owner)));b.setAttribute('data-a',w.owner);b.addEventListener('click',function(){showWallet(w.owner);history.replaceState(null,'','#wallet='+w.owner);});wtabs.appendChild(b);});
if(WAL.length)showWallet(WAL[0].owner);else wout.appendChild(el('p','No saved wallet checks in this build.','note'));
/* live wallet check (browser) */
var B58='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
function b58(bytes){var n=0n;for(var i=0;i<bytes.length;i++)n=n*256n+BigInt(bytes[i]);var s='';while(n>0n){s=B58[Number(n%58n)]+s;n=n/58n;}for(i=0;i<bytes.length&&bytes[i]===0;i++)s='1'+s;return s;}
function b64(s){var bin=atob(s),u=new Uint8Array(bin.length);for(var i=0;i<bin.length;i++)u[i]=bin.charCodeAt(i);return u;}
function u64(u,o){var v=0n;for(var i=7;i>=0;i--)v=v*256n+BigInt(u[o+i]);return v;}
function sleep(ms){return new Promise(function(r){setTimeout(r,ms);});}
async function rpc(url,method,params){var r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:method,params:params})});
 var j=await r.json().catch(function(){return {error:{message:'HTTP '+r.status}};});if(j.error)throw new Error('RPC '+method+' refused ('+j.error.message+'); this RPC may not accept browser requests');return j.result;}
async function liveCheck(){var addr=$('waddr').value.trim(),key=$('wkey').value.trim(),url=$('wrpc').value.trim(),max=parseInt($('wmax').value,10)||300,st=$('wstatus');
 if(PROXY){url=PROXY+'/rpc';key='';max=PMAX;}
 if(!MINT_RE.test(addr)){st.textContent='That does not look like a Solana address.';return;}if(!PROXY&&!/^https:\/\//.test(url)){st.textContent='Paste an RPC URL that starts with https:// and accepts browser requests (the public mainnet endpoint does not).';return;}
 if(!PROXY&&!key){st.textContent='Paste your own free CoinGecko Demo API key (CoinGecko requires a key for onchain token data).';return;}
 $('wgo').disabled=true;try{st.textContent='Reading balances from Solana RPC…';
  var lam=(await rpc(url,'getBalance',[addr])).value;var amounts={},nacc=0,nempty=0;
  var progs=['TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'];
  for(var p=0;p<progs.length;p++){var res=await rpc(url,'getTokenAccountsByOwner',[addr,{programId:progs[p]},{encoding:'base64'}]);
   res.value.forEach(function(a){var d=b64(a.account.data[0]);if(d.length<72)return;nacc++;var mint=b58(d.slice(0,32)),amt=u64(d,64);if(amt===0n){nempty++;return;}amounts[mint]=(amounts[mint]||0n)+amt;});}
  var WS='So11111111111111111111111111111111111111112';if(lam>0)amounts[WS]=(amounts[WS]||0n)+BigInt(lam);
  var rest=Object.keys(amounts).filter(function(m){return m!==WS;}).sort(function(a,b){return amounts[a]>amounts[b]?-1:(amounts[a]<amounts[b]?1:(a<b?-1:1));});
  var mints=(amounts[WS]?[WS]:[]).concat(rest);var priced=mints.slice(0,max);var toks={};/* native SOL first, then the largest raw balances: account order is arbitrary and used to drop SOL and most of a big wallet's value */
  for(var i=0;i<priced.length;i+=30){st.textContent='Pricing tokens with CoinGecko (SOL and the largest balances first)… '+Math.min(i+30,priced.length)+' of '+priced.length;
   var cgPath='/onchain/networks/solana/tokens/multi/'+priced.slice(i,i+30).join(',')+'?include=top_pools&include_composition=true';
   var r=await fetch(PROXY?PROXY+'/cg'+cgPath:'https://api.coingecko.com/api/v3'+cgPath,PROXY?{headers:{'accept':'application/json'}}:{headers:{'x-cg-demo-api-key':key,'accept':'application/json'}});
   if(!r.ok)throw new Error('CoinGecko answered HTTP '+r.status+(r.status===401?' (check your Demo key)':''));var j=await r.json();var pl={};(j.included||[]).forEach(function(p){pl[p.id]=p;});
   (j.data||[]).forEach(function(t){var a=t.attributes;a._cap=null;try{var pid=t.relationships.top_pools.data[0].id,p=pl[pid];if(p){var isb=p.relationships.base_token.data.id==='solana_'+a.address;
    var tk=parseFloat(isb?p.attributes.base_token_liquidity_usd:p.attributes.quote_token_liquidity_usd),qu=parseFloat(isb?p.attributes.quote_token_liquidity_usd:p.attributes.base_token_liquidity_usd);
    if(tk>=1&&qu>=0)a._tok=tk,a._quo=qu;}}catch(e){}toks[a.address]=a;});if(i+30<priced.length)await sleep(2200);}
  key='';var hs=[];var paper=0,pocket=0;
  mints.forEach(function(m){var a=toks[m];var h={mint:m,symbol:'',amount:null,paper_usd:null,reserve_usd:null,pocket_usd:null,loss_pct:null,loss_1k_pct:null,status:'',flags:''};
   if(priced.indexOf(m)<0){h.status='not priced (over the max-tokens limit)';hs.push(h);return;}
   if(!a){h.status='not indexed by CoinGecko onchain: counted as $0';hs.push(h);return;}h.symbol=a.symbol;
   var dec=a.decimals,price=parseFloat(a.price_usd);if(dec===null||dec===undefined||!(price>0)){h.status='no price on CoinGecko: counted as $0';hs.push(h);return;}
   h.amount=Number(amounts[m])/Math.pow(10,dec);h.paper_usd=h.amount*price;var R=parseFloat(a.total_reserve_in_usd)||0;
   var ld=a.launchpad_details;if(ld&&ld.completed===false&&R<10000){h.status='bonding curve: pool maths not applicable, counted as $0';h.pocket_usd=0;h.loss_pct=100;}
   else{h.reserve_usd=R;h.pocket_usd=R>=1?R*h.paper_usd/(R+h.paper_usd):0;h.status=R>=1?'estimated':'no usable liquidity: counted as $0';
    if(R>=1&&a._tok){var cap=a._quo*R/a._tok;if(h.pocket_usd>cap){h.pocket_usd=cap;h.status='estimated; capped at the cash on the other side of its pools';}}
    h.loss_pct=h.paper_usd>0?100*(h.paper_usd-h.pocket_usd)/h.paper_usd:null;h.loss_1k_pct=R>=1?100*1000/(R+1000):null;}
   paper+=h.paper_usd||0;pocket+=h.pocket_usd||0;hs.push(h);});
  hs.sort(function(a,b){return (b.paper_usd||0)-(a.paper_usd||0);});var np=hs.filter(function(h){return h.paper_usd;}).length;
  var w={owner:addr,live:true,generated:new Date().toISOString().slice(0,16).replace('T',' '),mints_held:mints.length,not_priced_over_limit:Math.max(0,mints.length-priced.length),priced:np,unpriced:mints.length-np,token_accounts:nacc,empty_accounts:nempty,
   paper_usd:paper,pocket_usd:pocket,lost_usd:paper-pocket,sol_paper_usd:(hs.filter(function(h){return h.mint===WS;})[0]||{}).paper_usd||0,sol_pocket_usd:(hs.filter(function(h){return h.mint===WS;})[0]||{}).pocket_usd||0,kept_pct:paper>0?100*pocket/paper:null,holdings:hs.slice(0,60),holdings_hidden:Math.max(0,hs.length-60)};
  Array.prototype.forEach.call(wtabs.children,function(b){b.className='';});renderWallet(w,wout);history.replaceState(null,'','#wallet='+addr);st.textContent='Done. Your key was not stored.';
 }catch(e){st.textContent='Could not finish: '+e.message+'. Public RPCs sometimes rate-limit; try again or use another RPC URL.';}finally{$('wgo').disabled=false;}}
$('wgo').addEventListener('click',liveCheck);
/* deep links: #token=MINT, #wallet=ADDR (also ?token= / ?wallet=) */
function route(){var h=location.hash.replace(/^#/,''),q=new URLSearchParams(location.search),m;
 m=h.match(/^token=([1-9A-HJ-NP-Za-km-z]{32,44})$/)||(q.get('token')&&MINT_RE.test(q.get('token'))?[0,q.get('token')]:null);if(m){openToken(m[1]);return;}
 m=h.match(/^wallet=([1-9A-HJ-NP-Za-km-z]{32,44})$/)||(q.get('wallet')&&MINT_RE.test(q.get('wallet'))?[0,q.get('wallet')]:null);
 if(m){if(!new URLSearchParams(location.search).get('section'))$('wallet').scrollIntoView();if(!showWallet(m[1])){$('livebox').open=true;$('waddr').value=m[1];$('wstatus').textContent=PROXY?'This wallet is not in the saved checks. Press Check wallet.':'This wallet is not in the saved checks. Paste your CoinGecko Demo key and press Check wallet.';}}}
/* ?section=wallet|case|lookalike|gaps|history shows one section only (for embeds and screenshots) */
(function(){var sec=new URLSearchParams(location.search).get('section');if(!sec||!/^(case|lookalike|wallet|blink|gaps|history|stats)$/.test(sec))return;
 Array.prototype.forEach.call(document.querySelectorAll('section.blk'),function(s){if(s.id!==sec)s.style.display='none';});document.querySelector('nav.jump').style.display='none';})();
if(PROXY){$('livesum').textContent='Check any Solana address now (no key needed)';$('wkey').style.display='none';$('rpcrow').style.display='none';
 $('livenote').textContent='Your address is sent to our small read-only proxy, which reads balances from Solana RPC and prices them with CoinGecko (cached, rate-limited). Nothing is signed or stored.';$('livebox').open=true;}
if(PROXY){var act=PROXY+'/api/actions/liquidity-check';$('blink').style.display='';$('blinkurl').textContent=act;$('blinkjson').href=act;$('blinkgo').href='https://dial.to/?action=solana-action:'+encodeURIComponent(act);
 $('blinkcopy').addEventListener('click',function(){var b=this;(navigator.clipboard?navigator.clipboard.writeText(act):Promise.reject()).then(function(){b.textContent='Copied';},function(){b.textContent='Select and copy';});setTimeout(function(){b.textContent='Copy';},1800);});}
window.addEventListener('hashchange',route);route();
})();
</script></body></html>"""
