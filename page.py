"""Public page for Paper vs Pocket (self-contained HTML: no external scripts, fonts or images)."""
import html
import json
import os
import trustmeter
import wallet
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


def annotate_other_side(payload, real_mints=None):
    """Add `main_pool_other_mint` / `main_pool_other_is_lookalike` / `main_pool_other_real` to every payload row, case and lookalike.

    Live runs store the other mint of the main pool. Older snapshots don't, so it is inferred when another analysed
    token names the same main pool (a pool has two sides). The other side counts as a lookalike when that mint is on
    the lookalike list. It counts as a real asset (`main_pool_other_real`) when it is wrapped SOL, USDC, USDT or in `real_mints`
    (listed Solana tokens above the minimum market cap, see real_mints_from_coins_list) and is not a lookalike. Without a list of
    real mints, any other side outside SOL/USDC/USDT is unknown (None), never guessed."""
    lk = {x.get("address") for x in payload.get("lookalikes") or []}
    have_list = real_mints is not None
    real = set(real_mints or ()) | set(trustmeter.CORE_REAL_MINTS)
    groups = [payload.get("rows") or [], payload.get("lookalikes") or [], payload.get("cases") or []]
    by_pool = {}
    for g in groups:
        for r in g:
            if r.get("main_pool") and r.get("address"):
                by_pool.setdefault(r["main_pool"], set()).add(r["address"])
    known = {}
    for g in groups:
        for r in g:
            if r.get("main_pool_other_mint"):
                known.setdefault(r.get("address"), r["main_pool_other_mint"])
    for g in groups:
        for r in g:
            o = r.get("main_pool_other_mint") or known.get(r.get("address")) or ""
            if not o and r.get("main_pool"):
                others = by_pool.get(r["main_pool"], set()) - {r.get("address")}
                if len(others) == 1:
                    o = others.pop()
            r["main_pool_other_mint"] = o
            r["main_pool_other_is_lookalike"] = bool(o and o != r.get("address") and o in lk)
            if r.get("main_pool_other_real") is None:
                if not o:
                    r["main_pool_other_real"] = None
                elif o != r.get("address") and o in real and o not in lk:
                    r["main_pool_other_real"] = True
                elif o in lk or o == r.get("address") or have_list:
                    r["main_pool_other_real"] = False
                else:
                    r["main_pool_other_real"] = None


def real_mints_from_coins_list(coins, payload_rows=()):
    """Mints that count as a real pool partner: SOL, USDC, USDT, and every CoinGecko-listed Solana token (from a
    /coins/list?include_platform=true response) whose valuation in `payload_rows` is at least the minimum market cap.
    A listed token that is not among the analysed rows has no known market cap here and does not count."""
    import lookalike
    _, listed = lookalike.canonical_from_coins_list(coins)
    val = {r.get("address"): r.get("valuation_usd") for r in payload_rows}
    out = set(trustmeter.CORE_REAL_MINTS)
    out.update(m for m in listed if (val.get(m) or 0) >= trustmeter.OTHER_SIDE_MIN_MCAP_USD)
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
            "reserve_min", "reserve_max", "gap_min", "gap_max", "unstable", "unstable_reasons",
            "circular_tvl", "circular_reasons", "reserve_range_x", "main_pool_other_mint", "main_pool_other_is_lookalike",
            "main_pool_other_real")}
        if r["address"] in look:
            c["lookalike"] = look[r["address"]]
        cases.append(c)
        if len(cases) >= n:
            break
    return cases


def write_page(path, rows, summary, meta, method_html, disclaimer, lookalikes=(), wallets=(), history=None, trust=None, outside=None, pairs=None):
    generated = meta.get("generated") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    lookalikes = list(lookalikes)
    payload = {
        "rows": clean_rows(rows), "summary": summary, "meta": meta,
        "lookalikes": clean_rows(lookalikes), "cases": pick_cases(rows + [x for x in lookalikes if x.get("_extra")], lookalikes),
        "wallets": [_trim_wallet(w) for w in wallets], "history": history or {}, "trust": _clean_trust(trust),
        "outside": outside or {}, "pairs": pairs or None,
    }
    for x in payload["lookalikes"]:
        x.pop("_extra", None)
    annotate_other_side(payload)
    out = render(payload, method_html, disclaimer, generated)
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)


REPORT_URL = "https://github.com/sl6an2165/paper-vs-pocket/issues/new?template=report-fake-token.yml"
DISPUTE_URL = "https://github.com/sl6an2165/paper-vs-pocket/issues/new?template=dispute-label.yml"


def pairmath_js():
    """The slippage maths for the Best pair tab: pairmath.js (tested against pairs.py)."""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pairmath.js"), encoding="utf-8") as f:
        return f.read()


def trust_js():
    """The liquidity trust scorer for the page: worker/src/trustmeter.js (the Worker's ES module) without its `export`s."""
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "worker", "src", "trustmeter.js"), encoding="utf-8") as f:
        return f.read().replace("export ", "")


def render(payload, method_html, disclaimer, generated):
    """The page HTML for an (annotated) payload. Shared by pvp.py and rerender.py."""
    if "watchlist" not in payload:      # the pinned lookalike watchlist (display only), from lookalike_watchlist.json
        import watchlist
        payload = dict(payload, watchlist=watchlist.load())
    return (TEMPLATE.replace("__BURN__", json.dumps(wallet.BURN_ADDRESSES)).replace("__PAIRMATHJS__", pairmath_js()).replace("__REPORT__", REPORT_URL).replace("__DISPUTE__", DISPUTE_URL).replace("__TRUSTJS__", trust_js()).replace("__DISCLAIMER__", html.escape(disclaimer))
            .replace("__ATTR__", ATTRIBUTION_URL).replace("__GT__", GT_URL).replace("__METHOD__", method_html)
            .replace("__GENERATED__", html.escape(generated)).replace("__SITE__", SITE_URL)
            .replace("__PAYLOAD__", json_for_html(payload)))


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
<meta property="og:image:alt" content="Paper vs Pocket: a Solana token’s headline valuation compared with the money in its pools">
<meta property="og:url" content="__SITE__">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Paper vs Pocket">
<meta name="twitter:description" content="What Solana tokens and wallets are worth on paper vs what their pools could pay out. Data provided by CoinGecko.">
<meta name="twitter:image" content="__SITE__og.png">
<meta name="twitter:image:alt" content="Paper vs Pocket: a Solana token’s headline valuation compared with the money in its pools">
<link rel="icon" type="image/png" href="icon.png">
<style>
:root{--ink:#0f172a;--mut:#556275;--line:#e2e8f0;--bg:#f1f5f9;--card:#fff;--brand:#0b1f3a;--brand2:#12355f;--acc:#16a34a;--warn:#b45309;--bad:#b91c1c;--badbg:#fef2f2;--warnbg:#fff7ed;--okbg:#ecfdf5;--link:#1d4ed8;--r:16px}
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
.cases{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:16px}
.case{border:1px solid #fecaca;background:linear-gradient(180deg,#fff,#fffafa);border-radius:14px;padding:18px}
.case h3{margin:0 0 2px;font-size:19px}
.case .mint{font:12px ui-monospace,Menlo,Consolas,monospace;color:var(--mut);word-break:break-all}
.pvp{display:flex;gap:10px;margin:12px 0}
.pvp div{flex:1;border-radius:12px;padding:10px 12px}
.pvp .paper{background:#eef2f7}.pvp .pocket{background:var(--badbg)}
.pvp small{display:block;color:var(--mut);font-size:12px}
.pvp b{font-size:24px;letter-spacing:-.4px}
.pvp a.v{color:inherit}.pvp a.v:after,.vf:after{content:" ↗";font-size:12px;color:var(--link);font-weight:600}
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
td small{display:block;color:var(--mut);font-size:12px;white-space:normal}
tr.clickable{cursor:pointer}tr.clickable:hover td{background:#f5f9ff}
.hi{background:var(--badbg)}.mid{background:var(--warnbg)}
.flag{display:inline-block;background:#eef2f6;border-radius:999px;padding:1px 8px;margin:1px;font-size:12px;white-space:nowrap}
.flag.r{background:var(--c-vhighbg);color:var(--c-vhigh);font-weight:700}.flag.u{background:var(--c-highbg);color:var(--c-high);font-weight:700}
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

/* audit fixes: tooltips, legend, progress, collapsed case cards */
.flag[role=button]{cursor:help;border-bottom:1px dotted currentColor}
.flag[role=button]:focus{outline:2px solid var(--link);outline-offset:1px}
.flagtip{position:absolute;z-index:50;max-width:min(320px,calc(100vw - 16px));background:#0f172a;color:#fff;border-radius:10px;padding:8px 11px;font-size:13px;line-height:1.4;box-shadow:0 8px 24px rgba(0,0,0,.25)}
details.legend{margin:10px 0 0;font-size:13px}
details.legend summary{cursor:pointer;color:var(--link);font-weight:600}
details.legend dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 12px;margin:8px 0 4px}
details.legend dt{margin:0}details.legend dd{margin:0;color:#334155}
details.others{margin-top:12px;border-top:1px dashed var(--line);padding-top:8px}
details.others summary{cursor:pointer;color:var(--link);font-weight:600;font-size:13.5px}
.othercard{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin-top:8px;background:#f8fafc}
.othersum{font-size:13.5px;margin-top:2px}
small.rng{display:block;color:var(--mut);font-size:12px;white-space:normal}
.wprog{display:flex;align-items:center;gap:10px;margin:8px 0 4px;flex-wrap:wrap}
.wprog[hidden]{display:none}
.wprogtrack{flex:1 1 200px;height:10px;background:#e2e8f0;border-radius:999px;overflow:hidden}
.wprogfill{height:100%;width:0;background:linear-gradient(90deg,#2563eb,#0ea5e9);transition:width .3s}
.wprogtext{font-size:13px;color:#334155}
.partialnote{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:8px;padding:6px 10px;font-size:13px}
code{overflow-wrap:anywhere;word-break:break-word}

@media (max-width:700px){input[type],button,select{font-size:16px;min-height:44px}
 input[type=checkbox]{min-height:0;width:20px;height:20px}
 .flag,.tour em,.pvp a.v:after,.vf:after{font-size:12px}
 header.top{padding:18px 16px 16px}header.top p.lead{margin:6px 0 10px}
 .disc{font-size:12.5px;padding:8px 10px}
 .cases .case ul{font-size:14px}
 details.legend dl{grid-template-columns:1fr;gap:2px 0}details.legend dd{margin:0 0 6px}
 .wprog button{min-height:44px}
}

@media (max-width:700px){
 header.top{padding:14px 16px 12px}
 header.top h1{font-size:25px}
 nav.jump{flex-wrap:nowrap;overflow-x:auto;gap:6px;padding-bottom:4px;-webkit-overflow-scrolling:touch;scrollbar-width:none}
 nav.jump::-webkit-scrollbar{display:none}
 nav.jump a{flex:0 0 auto;padding:5px 10px;font-size:12.5px}
 .meta{margin-top:8px;gap:6px}
 .disc{margin:8px 0}
 #case>h2{font-size:21px;margin-bottom:4px}
 #case>.sub{margin-top:4px}
 .longsub{display:none}
 section.blk{margin:10px 0}
}
body.tabpairs section.blk:not(#pairs){display:none!important}body.tabpairs nav.jump{display:none}body:not(.tabpairs) #pairs{display:none}
details.discmore summary{cursor:pointer;list-style:none}
details.discmore summary::-webkit-details-marker{display:none}
details.discmore .morelink{color:var(--link);font-weight:600;margin-left:4px}
details.discmore[open] .morelink{display:none}
details.discmore div{margin-top:4px}
.msum{display:none}
.rt td.mtoggle{display:none}
@media (max-width:700px){.rt td.msum{display:block;font-weight:600;color:#0f172a;padding:2px 0 4px}.rt td.msum:before{content:none}
 .rt tr.mopen td.msum{border-bottom:1px dashed var(--line);margin-bottom:4px}
 .rt td.mtoggle{display:block;color:var(--link);font-weight:600;font-size:13px;cursor:pointer;padding:4px 0}.rt td.mtoggle:before{content:none}
 .rt tr:not(.mopen) td.mx{display:none}}

/* liquidity trust meter */
.tm{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:10px 0;background:#f8fafc}
.tm.tm-red{border-color:#fecaca;background:#fff7f7}.tm.tm-amber{border-color:#fed7aa;background:#fffaf3}.tm.tm-green{border-color:#bbf7d0;background:#f4fdf8}.tm.tm-grey{background:#f8fafc}
.tmhead{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 12px}
.tmtitle{font-size:12px;letter-spacing:.5px;text-transform:uppercase;color:#334155;font-weight:700}
.tmscore{display:flex;align-items:baseline;gap:4px}.tmscore b{font-size:30px;line-height:1;letter-spacing:-.8px}.tmscore small{color:var(--mut);font-size:13px}
.tmband{margin-left:6px;font-weight:700;font-size:14px;padding:1px 9px;border-radius:999px;border:1.5px solid currentColor}
.tm-red .tmband,.tm-red .tmscore b{color:var(--bad)}.tm-amber .tmband,.tm-amber .tmscore b{color:var(--warn)}.tm-green .tmband,.tm-green .tmscore b{color:#15803d}.tm-grey .tmband{color:#475569}
.tmbar{position:relative;height:10px;border-radius:999px;background:#e2e8f0;margin:8px 0 4px;overflow:hidden}
.tmbar i{display:block;height:100%;border-radius:999px;min-width:3px}
.tm-red .tmbar i{background:repeating-linear-gradient(135deg,#dc2626 0 6px,#ef4444 6px 12px)}.tm-amber .tmbar i{background:#b45309}.tm-green .tmbar i{background:#15803d}
.tmbar b{position:absolute;top:0;bottom:0;width:2px;background:#fff;opacity:.9}
.tmscale{display:flex;justify-content:space-between;font-size:11px;color:var(--mut);margin:0 0 6px}
.tchips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 2px}
.tchip{display:inline-block;border-radius:999px;padding:3px 10px;font-size:12.5px;line-height:1.3;border:1.5px solid;cursor:help}
.tchip.red{background:var(--badbg);color:var(--bad);border-color:#fca5a5}.tchip.amber{background:var(--warnbg);color:#9a3412;border-color:#fdba74}.tchip.green{background:var(--okbg);color:#166534;border-color:#86efac}
.tchip.grey{background:#f1f5f9;color:#475569;border-color:#cbd5e1}
.tmwrap{display:inline-flex;flex-wrap:wrap;gap:4px;align-items:center}.tmini.unck{font-weight:600}.tmscore{flex-wrap:wrap}
.tchip:focus{outline:2px solid var(--link);outline-offset:1px}
.tmdisc{font-size:12px;color:#475569;margin:6px 0 0;font-weight:600}
.tm details{border:0;background:none;padding:0;margin:6px 0 0}.tm details summary{font-size:13px;color:var(--link);font-weight:600}
table.tmtbl{width:100%;font-size:13px;margin-top:6px;border:1px solid var(--line);border-radius:8px;overflow:hidden}
table.tmtbl td{padding:5px 8px;white-space:normal;text-align:left;vertical-align:top}table.tmtbl td:last-child{text-align:right;white-space:nowrap;font-weight:700}
table.tmtbl tr.tot td{background:#f1f5f9;font-weight:800}
table.tmtbl small{display:block;color:var(--mut);font-size:12px}
.tmini{display:inline-block;font-weight:700;font-size:12.5px;border-radius:8px;padding:2px 8px;border:1.5px solid;white-space:nowrap}
.tmini.red{color:var(--bad);background:var(--badbg);border-color:#fca5a5}.tmini.amber{color:#9a3412;background:var(--warnbg);border-color:#fdba74}.tmini.green{color:#166534;background:var(--okbg);border-color:#86efac}.tmini.grey{color:#475569;background:#f1f5f9;border-color:#cbd5e1}
@media (max-width:700px){.tchip{padding:6px 11px;font-size:13px}.tmscore b{font-size:26px}.tm{padding:10px}.rt td .tchips{margin:2px 0}}
.mdet{border:1px solid var(--line);border-radius:8px;padding:6px 10px;margin:8px 0;background:#f8fafc}.mdet>summary{cursor:pointer;font-weight:600;color:var(--link)}
.tmini.ns{background:transparent;border-style:dashed;color:#556275;font-weight:600}
.tmini.unck{background:#e2e8f0;border-style:solid;color:#334155;font-weight:600}
.tmleg{font-size:12.5px;color:#475569;margin:8px 0 0}.tmleg .tmini{font-size:11.5px;padding:1px 6px}
.tmmore{font-size:12.5px;color:#475569;margin:2px 0 0}
table.tmtbl tr.tmgrey td{color:#556275;font-weight:400}
.gapline{margin:8px 0;font-size:15px}
details.cdet{border:0;background:none;padding:0;margin:8px 0 0}details.cdet>summary{font-size:13.5px;color:var(--link);font-weight:600;cursor:pointer}
details.rowflags{margin:4px 0 0;padding:0;border:0;background:none}details.rowflags>summary{font-size:12px;color:var(--link);cursor:pointer;font-weight:600}
details.rowflags .fl{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}
details.lkl{margin:2px 0 0;padding:0;border:0;background:none}details.lkl>summary{font-size:12px;color:var(--link);cursor:pointer}details.lkl .lkletters{font-size:11.5px;color:#475569;margin-top:2px;max-width:260px;white-space:normal;overflow-wrap:anywhere}
.lklvl{color:var(--bad);font-size:12px}
.chiprow{display:flex;flex-wrap:wrap;gap:4px;margin-top:3px;justify-content:flex-end}
#lktbl td,#lktbl th{padding-left:6px;padding-right:6px}
#tbl td,#tbl th{padding-left:7px;padding-right:7px}
#lktbl td.l.w{max-width:210px;white-space:normal}
/* lookalike watchlist (11 Dec) */
#lkwatch h3{font-size:15px;margin:14px 0 4px}#lkwatch .sub{margin-top:0}#lkwatch td.l.w{max-width:260px;white-space:normal}#lkwatch td>small{display:block}.lkempty{font-weight:600;margin:6px 0}
@media (max-width:700px){#tourbox{display:none}.chiprow{justify-content:flex-start}}

/* outside lists + report link */
.ochips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0 2px}
.olabel{font-size:11.5px;letter-spacing:.4px;text-transform:uppercase;color:#475569;font-weight:700;cursor:help}
.ochip{display:inline-block;border-radius:8px;padding:2px 9px;font-size:12.5px;line-height:1.35;border:1.5px solid #cbd5e1;background:#f8fafc;color:#334155;cursor:pointer;font-weight:600}
.ochip.pos{background:var(--okbg);border-color:#86efac;color:#166534}.ochip.note{background:#f1f5f9;border-style:dashed}.ochip.info{background:#f8fafc}
.ochip.flag{background:var(--warnbg);border-color:#fdba74;color:#9a3412}
.ochip:focus{outline:2px solid var(--link);outline-offset:1px}
.odetail{font-size:12.5px;color:#334155;margin:2px 0 4px;background:#f8fafc;border:1px solid var(--line);border-radius:8px;padding:6px 10px}
.onote{font-size:12px;color:#475569;margin:2px 0 6px}
details.odet{margin:6px 0 2px}details.odet>summary{cursor:pointer;font-size:12.5px;font-weight:600;color:#334155;list-style:none}details.odet>summary::-webkit-details-marker{display:none}details.odet>summary:before{content:"\25B8\00a0";color:var(--link)}details.odet[open]>summary:before{content:"\25BE\00a0"}details.odet>summary.hasflag{color:#9a3412}
.warnbox{background:var(--warnbg);border:1px solid #fdba74;color:#9a3412;border-radius:10px;padding:7px 10px;margin:8px 0;font-size:13.5px}
.warnbox.soft{background:#f1f5f9;border-color:#cbd5e1;color:#334155}
.jbox{margin:10px 0 0;padding:8px 10px;background:#f8fafc;border:1px dashed #cbd5e1;border-radius:10px;font-size:13px}.jbox b{display:block;margin-bottom:2px}
.snapnote{font-size:13px;font-weight:600;color:#334155;margin:6px 0}.snapnote.stale{color:var(--bad)}
.ticknote{font-size:12.5px;color:#475569;margin:4px 0}
a.reportfake{display:inline-block;font-size:13px;font-weight:600}
nav.jump a.rf{border-style:dashed}
.lkreport{font-size:12.5px;margin:6px 0 0}
/* tabs */
.tabs{display:flex;gap:6px;margin:14px 0 0;flex-wrap:wrap}
.tabs button{font:inherit;font-size:14px;font-weight:700;border:1.5px solid rgba(255,255,255,.35);background:rgba(255,255,255,.08);color:#fff;padding:7px 16px;border-radius:999px;cursor:pointer}
.tabs button[aria-selected=true]{background:#fff;color:var(--brand);border-color:#fff}
.tabs button:focus{outline:2px solid #fff;outline-offset:2px}
.tabs .newb{font-size:10.5px;letter-spacing:.5px;background:#15803d;color:#fff;border-radius:6px;padding:1px 5px;margin-left:6px;vertical-align:1px}
/* best pair + slippage meter */
.sizebar{display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center;margin:10px 0;padding:10px 12px;background:#fff;border:1px solid var(--line);border-radius:12px;position:sticky;top:0;z-index:5}
.sizebar b{font-size:15px}.sizebar .sz{font-size:20px;font-weight:800;min-width:92px}
.sizebar button{font:inherit;color:var(--ink);font-size:13px;font-weight:700;border:1.5px solid var(--line);background:#f8fafc;border-radius:8px;padding:4px 11px;cursor:pointer}
.sizebar button[aria-pressed=true]{background:var(--brand);color:#fff!important;border-color:var(--brand)}
.sizebar input[type=range]{flex:1 1 220px;min-width:160px}
.bandkey{display:flex;flex-wrap:wrap;gap:6px 12px;font-size:12.5px;color:#334155;margin:4px 0 8px}
.bandkey i,.sbar i{display:inline-block}
.bandkey i{width:12px;height:12px;border-radius:3px;margin-right:4px;vertical-align:-1px}
.b-low{--bc:#16a34a}.b-moderate{--bc:#ca8a04}.b-high{--bc:#ea580c}.b-very-high{--bc:#b91c1c}.b-na{--bc:#94a3b8}
.bandkey i{background:var(--bc)}
.ptok{background:#fff;border:1px solid var(--line);border-radius:var(--r);padding:12px 14px;margin:12px 0}
.ptok h3{margin:0;font-size:18px;display:flex;flex-wrap:wrap;gap:2px 10px;align-items:baseline}.ptok h3 small{font-size:12.5px;color:var(--mut);font-weight:500}
.pbest{margin:6px 0;font-size:14.5px}
.sbar{position:relative;height:10px;border-radius:999px;background:#e2e8f0;overflow:hidden;min-width:80px}
.sbar i{height:100%;background:var(--bc);border-radius:999px;min-width:3px}
.sbar .tick{position:absolute;top:0;bottom:0;width:2px;background:#fff;opacity:.9}
.sline{font-size:13px;color:#334155;margin:3px 0 0}
.spct{font-weight:800;color:var(--bc)}
.sband{display:inline-block;font-size:11.5px;font-weight:700;border:1.5px solid var(--bc);color:var(--bc);border-radius:999px;padding:0 7px;margin-left:5px}
.pool{display:grid;grid-template-columns:minmax(150px,1.2fr) minmax(0,.9fr) minmax(0,2fr);gap:4px 14px;padding:9px 0;border-top:1px solid var(--line);align-items:start}
.pool.best{background:#f4fdf8;margin:0 -8px;padding:9px 8px;border-radius:8px;border-top-color:transparent}
.pool .nm{font-weight:700;overflow-wrap:anywhere}.pool .nm small{display:block;font-weight:400;color:var(--mut);font-size:12.5px}
.pool .nums{font-size:12.5px;color:#334155}.pool .nums span{display:block}
.pool .qg{display:inline-block;font-size:11.5px;font-weight:800;border-radius:6px;padding:0 6px;background:#e0e7ff;color:#3730a3;margin-right:6px}
.pool .qg.USDC{background:#dbeafe;color:#1e40af}.pool .qg.USDT{background:#dcfce7;color:#166534}.pool .qg.SOL{background:#f3e8ff;color:#6b21a8}
.pflags{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}
.pf{font-size:11.5px;font-weight:700;border-radius:6px;padding:1px 6px;background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;cursor:pointer}
.pf.r{background:var(--warnbg);color:#9a3412;border-color:#fdba74}
.pf.bestchip{background:var(--okbg);color:#166534;border-color:#86efac}
.jline{font-size:13px;margin:8px 0 0;padding:7px 10px;background:#f8fafc;border:1px solid var(--line);border-radius:8px}
.oolbox{background:#fff7ed;border:1px solid #fed7aa;border-radius:12px;padding:8px 12px;margin:8px 0;font-size:13.5px}
.pmeth{font-size:12.5px;color:#475569}
@media (max-width:700px){.pool{grid-template-columns:1fr}.pool.best{margin:0 -6px}.sizebar{padding:8px 10px}.sizebar .sz{font-size:18px}.tabs button{padding:8px 14px;min-height:40px}.sizebar button{min-height:36px}}
/* keyboard focus: two-tone ring (white + navy) so it stays visible on light and dark surfaces, header included */
:focus-visible{outline:2px solid #ffffff!important;outline-offset:1px;box-shadow:0 0 0 4px #0b1f3a!important}
/* one colour system: green = lower concern, amber = mixed, orange = high, red = very high, grey = no data */
:root{--c-low:#15803d;--c-mid:#92400e;--c-high:#c2410c;--c-vhigh:#b91c1c;--c-na:#475569;--c-lowbg:#ecfdf5;--c-midbg:#fefce8;--c-highbg:#fff7ed;--c-vhighbg:#fef2f2;--c-nabg:#f1f5f9}
.b-low{--bc:var(--c-low)}.b-moderate{--bc:var(--c-mid)}.b-high{--bc:var(--c-high)}.b-very-high{--bc:var(--c-vhigh)}.b-na{--bc:var(--c-na)}
.hl{font-weight:800;color:var(--bc,inherit)}
.pill{display:inline-block;font-size:12px;font-weight:700;border:1.5px solid var(--bc);color:var(--bc);border-radius:999px;padding:0 8px;line-height:1.5;white-space:nowrap}
.clegend{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;font-size:12.5px;color:#334155;margin:8px 0 0;padding:6px 10px;background:#f8fafc;border:1px solid var(--line);border-radius:10px}
.clegend b{margin-right:2px}
.clegend .pill{background:#fff}
details.how{margin:6px 0 0;font-size:12.5px;color:#475569}details.how>summary{cursor:pointer;color:var(--link);font-weight:600}
details.how p,details.how ul{margin:4px 0}
.sline.routed{font-size:14px;margin:3px 0 0}.sline.routed .why{display:block;font-size:12.5px;margin-top:2px}
.jbox .j1{margin:2px 0 0}.jbox .j2{margin:1px 0 0;color:#475569;font-size:12.5px}
.klabel{font-weight:700;color:#334155}
/* dark scheme (follows the device setting): same colour system, lightened so every highlight keeps WCAG AA on a dark background */
@media (prefers-color-scheme:dark){
:root{--ink:#e2e8f0;--mut:#94a3b8;--line:#334155;--bg:#0b1220;--card:#111a2e;--link:#93c5fd;--warn:#fbbf24;--bad:#f87171;--warnbg:#3b2412;--okbg:#0f2a1c;--badbg:#3a1515;--c-low:#86efac;--c-mid:#facc15;--c-high:#fb923c;--c-vhigh:#f87171;--c-na:#e2e8f0}
body{background:var(--bg);color:var(--ink)}
.blk,.ptok,.case,.disc,.tour a,table,details,#drawer .panel,.rt tr,.sizebar,.jbox,.clegend,.tm,.mdet,.othercard,.stat{background:var(--card);color:var(--ink)}
.case{border-color:#7f1d1d}
.disc{border-left-color:#f59e0b;color:#e2e8f0}
.badge{background:#1e293b;color:#e2e8f0}
th,.pvp .paper,.flag,.cta.alt,button.ghost,table.tmtbl tr.tot td,.tchip.grey,.tmini.grey,.tmini.unck,.ochip.note,.pf,.urlbox code{background:#1e293b;color:#e2e8f0}
.tm.tm-green{background:#0f2a1c;border-color:#166534}.tm.tm-amber{background:#3b2412;border-color:#9a3412}.tm.tm-red{background:#3a1515;border-color:#7f1d1d}
.tm-green .tmband,.tm-green .tmscore b{color:#4ade80}
.ochip{background:#1e293b;color:#e2e8f0;border-color:#475569}
.ochip.pos,.pf.bestchip{background:#0f2a1c;color:#86efac;border-color:#166534}
.ochip.flag,.flag.u,.partialnote,.warnbox,.oolbox{background:#3b2412;color:#fdba74;border-color:#9a3412}
.warnbox.soft{background:#1e293b;color:#e2e8f0;border-color:#475569}
.sbar{background:#334155}.sbar .tick{background:#0b1220}
.sub,.note,.onote,.ticknote,.legend,.tmdisc,.tmleg,.tmmore,.pmeth,.bandkey,.sline,.pool .nums,.snapnote,.clegend,.klabel,.jbox .j2,details.how,.wprogtext,.olabel,.tmtitle,details.odet>summary{color:#cbd5e1}
details.odet>summary.hasflag{color:#fdba74}
.odetail{background:#1e293b;color:#e2e8f0}
.sizebar button{background:#1e293b;color:#e2e8f0}
.sizebar button[aria-pressed=true]{background:#1d4ed8;color:#fff!important}
a{color:var(--link)}
.range{color:#fed7aa}.pvp .pocket,.pvp .paper{background:#1e293b}
.tchip.red{color:#fca5a5;border-color:#b91c1c}.tchip.amber{color:#fdba74;border-color:#9a3412}.tchip.green{color:#86efac;border-color:#166534}
.tm-red .tmband,.tm-red .tmscore b{color:#f87171}
.pool .qg,.qg{background:#1e293b;color:#c7d2fe}
.pool.best{background:#0f2a1c}
.clegend .pill,.pill{background:#1e293b}
.pool .nm small,.nums small,small{color:#cbd5e1}
.sband{background:#1e293b}
.testb{background:#3b3412;color:#fde68a;border-color:#854d0e}
}

/* form fields: visible boundary (3:1) in light; dark fields in dark */
input[type=text],input[type=number],input[type=password],textarea,select{border-color:#7c8a9c}
/* contrast fixes (audit of 9aa3c8c): wallet tabs sit on the page, not the dark header */
#wtabs button{background:#eef2f6;color:var(--ink);border-color:#cbd5e1}
#wtabs button.on{background:var(--brand);color:#fff;border-color:var(--brand)}
#wtabs button:focus{outline:2px solid var(--link);outline-offset:2px}
@media (prefers-color-scheme:dark){
/* contrast fixes: every text >= 4.5:1 and every bar >= 3:1 on the dark surfaces */
.honest{background:var(--card);color:var(--ink);border-left-color:#94a3b8}
.rf{background:var(--badbg);border-color:#7f1d1d;color:var(--ink)}
.rf b{color:#fca5a5}.rf .ok{color:#cbd5e1}
.tmini.amber,.pf.r{color:#fdba74}
.tmini.green{color:#86efac}
details.lkl .lkletters,details.legend dd{color:#cbd5e1}
.rt td.msum{color:var(--ink)}
.tmini.ns,table.tmtbl tr.tmgrey td{color:#cbd5e1}
.tmbar{background:#334155}.tmbar b{background:#0b1220}
.tm-amber .tmbar i{background:#facc15}.tm-green .tmbar i{background:#4ade80}
.tm-red .tmbar i{background:repeating-linear-gradient(135deg,#f87171 0 6px,#fca5a5 6px 12px)}
#wtabs button{background:#1e293b;color:#e2e8f0;border-color:#475569}
#wtabs button.on{background:#1d4ed8;color:#fff;border-color:#1d4ed8}
input[type=text],input[type=number],input[type=password],textarea,select{background:#0b1220;color:#e2e8f0;border-color:#64748b}
input::placeholder,textarea::placeholder{color:#94a3b8;opacity:1}
/* audit of 39001cf: SVG chart text and marks, hovered rows, flag chips in the key colours */
svg text.ax,svg text.svnote{fill:#cbd5e1}svg line.grid{stroke:#334155}svg path.spk{stroke:#93c5fd}
svg .ser.s0{stroke:#60a5fa}svg circle.ser.s0,.legend i.s0{fill:#60a5fa;background:#60a5fa!important}
svg .ser.s1{stroke:#f87171}svg circle.ser.s1,.legend i.s1{fill:#f87171;background:#f87171!important}
svg .ser.s2{stroke:#4ade80}svg circle.ser.s2,.legend i.s2{fill:#4ade80;background:#4ade80!important}
svg .ser.s3{stroke:#c084fc}svg circle.ser.s3,.legend i.s3{fill:#c084fc;background:#c084fc!important}
svg .ser.s4{stroke:#fb923c}svg circle.ser.s4,.legend i.s4{fill:#fb923c;background:#fb923c!important}
svg .ser.s5{stroke:#22d3ee}svg circle.ser.s5,.legend i.s5{fill:#22d3ee;background:#22d3ee!important}
tr.clickable:hover td,tr.clickable:focus-within td{background:#1e293b}
.flag.r{background:#3a1515;color:var(--c-vhigh)}.flag.u{background:#3b2412;color:var(--c-high)}
}

</style></head><body>
<header class="top"><div class="wrapw">
<h1>Paper vs Pocket</h1>
<p class="lead">What Solana tokens are worth on paper, and what you could actually get out of the pools today.</p>
<nav class="jump"><a href="#case">Case file</a><a href="#lookalike">Lookalike alert</a><a href="#wallet">Check a wallet</a><a href="#blink">Blink</a><a href="#gaps">Top gaps</a><a href="#history">History</a><a href="#method">Methodology</a><a href="#faq">FAQ</a><a class="rf" href="__REPORT__" target="_blank" rel="noopener">Report a fake ↗</a></nav>
<div class="meta"><a class="badge" href="__ATTR__" target="_blank" rel="noopener"><i></i>Data provided by CoinGecko</a><span class="updated" id="updated"></span><span id="snap"></span></div>
<div class="tabs" id="tabs" role="tablist"><button type="button" role="tab" id="tabmain" aria-selected="true">Paper vs Pocket</button><button type="button" role="tab" id="tabpairs" aria-selected="false">Best pair<span class="newb">NEW</span></button></div>
</div></header>
<main class="wrapw">
<details class="disc discmore"><summary><b>Educational, not investment advice.</b> A red flag is a reason to look closer, not proof of wrongdoing. <span class="morelink">More</span></summary><div>__DISCLAIMER__</div></details>
<div id="modebanner"></div>
<div class="clegend" id="clegend" aria-label="Colour key"><b>Colour key:</b><span class="pill b-low">&#9679; Green: lower concern</span><span class="pill b-moderate">&#9679; Amber: mixed</span><span class="pill b-high">&#9679; Orange: high</span><span class="pill b-very-high">&#9679; Red: very high</span><span class="pill b-na">&#9679; Grey: no data</span><span>Loss bands, warnings and flags use these colours. Liquidity trust uses its own bands: Lower concern is green and Mixed is amber, but High concern and Very high concern are both red.</span></div>
<section class="blk" id="case"><h2>Case file: when the paper number is not real money</h2>
<p class="sub">The biggest gaps between headline valuation and the money in a token's pools, ranked by gaps that held across daily runs (one odd day is not enough).<span class="longsub"> Every number links to GeckoTerminal so you can check it. A gap is a reason to look closer, not proof of wrongdoing.</span></p>
<div class="cases" id="cases"></div><p class="onote" id="reportnote"><b>Spotted a fake?</b> <a href="__REPORT__" target="_blank" rel="noopener">Report the token</a> · <a href="__DISPUTE__" target="_blank" rel="noopener">Dispute a label</a><br>Tokens, not people. Reviewed by hand; outside-list chips never change a score.</p><p class="note tmcov"></p><div class="legendbox"></div></section>


<section class="blk" id="tourbox"><h2>30-second tour</h2><p class="sub">Three links that show what this does. Every one is a shareable URL.</p><div class="tour" id="tour"></div></section>

<section class="blk" id="stats"><h2>This snapshot at a glance</h2><div class="grid" id="cards"></div></section>

<section class="blk" id="lookalike"><h2>Lookalike alert</h2>
<p class="sub">Tokens whose ticker reads like a major asset (USDT, USDC, SOL, JUP and others) once lookalike letters are folded to Latin, but whose mint is not the one CoinGecko lists for that asset. Each one gets on-chain red-flag checks: mint and freeze authority, top-holder share, and Pyth. Always compare the mint, not the ticker.</p>
<p class="lkempty" id="lkempty" hidden></p>
<div class="tablew" id="lktblw"><table id="lktbl" class="rt"><thead></thead><tbody></tbody></table></div>
<div id="lkwatch" hidden></div>
<p class="note" id="lknote"></p></section>

<section class="blk" id="wallet"><h2>Check a wallet: paper value vs pocket value</h2>
<p class="sub">Read-only. Holdings come from Solana RPC (both token programs); prices and pool depth from CoinGecko. Nothing is signed and no wallet connection is needed.</p>
<div class="tabs" id="wtabs"></div>
<label class="toggle"><input type="checkbox" id="nosol" aria-label="Exclude native SOL"> Exclude native SOL (see only the long tail)</label>
<div id="wout"></div>
<details id="livebox"><summary id="livesum">Check any address live in your browser</summary>
<p class="note" id="livenote">Your browser calls a Solana RPC and CoinGecko directly; there is no server. Two things you bring: (1) your own free CoinGecko Demo key, because CoinGecko's onchain token endpoint needs one; it stays in this tab's memory, is sent only to api.coingecko.com, and is never saved. (2) An RPC URL that accepts browser requests: the public api.mainnet-beta endpoint refuses token-account lookups from browsers, so use your own provider URL (free tiers work). No key or RPC? Run <code>python3 pvp.py --live --wallet ADDRESS</code>.</p>
<div class="controls"><input type="text" id="waddr" aria-label="Solana wallet address" placeholder="Solana wallet address" style="flex:2;min-width:240px">
<input type="password" id="wkey" aria-label="Your CoinGecko Demo API key" placeholder="Your CoinGecko Demo API key" autocomplete="off" style="flex:1;min-width:200px">
<button id="wgo">Check wallet</button></div>
<div class="controls" id="rpcrow"><label class="note">RPC <input type="text" id="wrpc" aria-label="Solana RPC URL" value="" placeholder="https://your-rpc-provider/…" style="min-width:280px"></label>
<label class="note">Max tokens to price <input type="number" id="wmax" aria-label="Maximum tokens to price" value="300" min="1" max="1500" style="width:90px"></label></div>
<div class="wprog" id="wprog" hidden role="progressbar" aria-label="Wallet check progress" aria-valuemin="0" aria-valuemax="1" aria-valuenow="0"><div class="wprogtrack"><div class="wprogfill" id="wprogfill"></div></div><span class="wprogtext" id="wprogtext"></span><button type="button" id="wcancel" disabled>Cancel</button></div>
<div id="wstatus" class="note" role="status" aria-live="polite"></div></details>
</section>

<section class="blk" id="blink" style="display:none"><h2>Use it anywhere: the Blink</h2>
<p class="sub">The same check as a Solana Action (a "Blink"). Open it in any Blink-aware place, such as dial.to, a Blink-enabled wallet or an X post, and get the answer in one click. Two buttons: <b>Check token</b> (paste a mint) and <b>Check my wallet</b> (paper value vs what the pools could pay).</p>
<p><a class="cta" id="blinkgo" href="#" target="_blank" rel="noopener">Open the Blink on dial.to</a><a class="cta alt" id="blinkjson" href="#" target="_blank" rel="noopener">Action metadata (JSON)</a></p>
<div class="urlbox"><span class="note">Actions URL</span><code id="blinkurl"></code><button id="blinkcopy" type="button">Copy</button></div>
<p class="note"><b>Read-only. It never asks you to sign.</b> It returns an inline result, never a transaction, so there is nothing to approve and no wallet connection is needed beyond the address your Blink client already sends. Token answers come from the latest published snapshot on this page (refreshed after every daily run, no redeploy); wallet answers use live CoinGecko prices and Solana balances through the same small proxy. Estimates only; educational, not investment advice. Data provided by CoinGecko. Details: <a href="https://github.com/sl6an2165/paper-vs-pocket/blob/main/BLINK.md" target="_blank" rel="noopener">BLINK.md</a>.</p></section>

<section class="blk" id="gaps"><h2>Top gaps: valuation vs sellable liquidity</h2>
<p class="sub">Solana tokens from CoinGecko's top pools by 24h volume. Click a row for details, on-chain red flags and a shareable link. Click a header to sort.</p>
<div class="legendbox"></div>
<p class="note tmcov"></p>
<div class="controls"><input type="text" id="q" aria-label="Search symbol, name or mint" placeholder="Search symbol, name or mint">
<label class="note">Min main-pool TVL $ <input type="number" id="minTvl" aria-label="Minimum main-pool TVL in dollars" value="0" min="0" step="1000" style="width:110px"></label>
<label class="note"><input type="checkbox" id="onlyFlag" aria-label="Show tokens with red flags only"> Red flags only</label><span id="count" class="note"></span></div>
<div class="tablew"><table id="tbl" class="rt"><thead></thead><tbody></tbody></table></div>
<p class="attr">On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a> via the <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko API</a>.</p></section>

<section class="blk" id="history"><h2>History: how gaps move day to day</h2>
<p class="sub">Every daily run saves a dated CSV in <code>history/</code>. Liquidity that drains while the valuation stays put is the pattern to watch, and numbers that jump wildly are labelled unstable.</p>
<div id="hist"></div></section>

<section class="blk" id="pairs"><h2>Best pair: where is it cheapest to sell, and is the price real?</h2>
<p class="sub"><b>Top tokens by 24h volume:</b> pools grouped by paired coin (USDC, USDT, SOL, other), and the estimated loss at a size you choose.<br>Information only; it does not change any score.</p>
<div class="snapnote" id="pairsnap"></div><div class="sizebar" id="sizebar"></div><div class="bandkey" id="bandkey"></div><div id="pairsum" class="note"></div><div id="pairool"></div><div id="pairsbox"></div><p class="pmeth" id="pairmeth"></p></section>

<section class="blk" id="method"><h2>Methodology and assumptions</h2>__METHOD__</section>

<section class="blk" id="faq"><h2>FAQ</h2>
<details><summary>Why not just use DexScreener, Birdeye or RugCheck?</summary><p>Those are excellent for one token or one pair at a time. A DexScreener pair page shows that pair's FDV and liquidity; RugCheck lists risks such as low liquidity or unlocked LP for one mint. Paper vs Pocket answers a different question across the whole market at once: ranked by how far the headline valuation outruns the token-side liquidity in all of its pools, with an estimated cost of exiting $1k and $10k, lookalike tickers checked against CoinGecko's own canonical mints, a per-wallet "what could I actually get out" total, and a dated history so you can see liquidity drain over time. It is open source and runs from a static page.</p></details>
<details><summary>Can an oracle tell me a token is a scam?</summary><p>No. Oracles such as Pyth publish prices for established assets. We use Pyth's public feed list as one signal: if a token calls itself USDT, real USDT has a Pyth feed, and this mint is not CoinGecko's canonical USDT mint, that is worth knowing. Pyth's list names assets, not Solana mints, so we never claim a feed belongs to a mint. The stronger checks are on the token itself: whether mint and freeze authority are still set, and how concentrated the holders are. All of these are red flags, not verdicts.</p></details>
<details><summary>Is this telling me to buy or sell anything?</summary><p>No. It describes public data. It never recommends buying, selling or holding any token.</p></details>
<details><summary>How accurate are the exit estimates?</summary><p>They are rough. A simple pool model (the pool\u2019s price moves as you sell into it, at a consistent mid price), ignoring fees, MEV and routing. Concentrated-liquidity pools can be deeper or shallower near the price than TVL suggests. Treat the numbers as an order of magnitude, and see the UNSTABLE and CIRCULAR TVL labels.</p></details>
<details><summary>Does the wallet check need my keys or a wallet connection?</summary><p>Never. It reads public balances from Solana RPC with your address only. No signing, no seed phrase, no private key, ever.</p></details>
<details><summary>Can I run it myself?</summary><p>Yes. <code>make demo</code> rebuilds this page from recorded real CoinGecko and Solana responses with no key in under a second. <code>make live</code> uses your own free Demo key from an environment variable.</p></details>
</section>
</main>
<div id="drawer"><div class="panel" id="dpanel"></div></div>
<footer>__DISCLAIMER__<br><b>Report a fake:</b> <a href="__REPORT__" target="_blank" rel="noopener">Report a token</a> · <a href="__DISPUTE__" target="_blank" rel="noopener">Dispute or remove a label</a><br>Tokens, not people. Reviewed by hand; a label means reported, not proven.<br>Data provided by <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko</a>. On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a>. Wallet balances, mint accounts and holder lists from Solana RPC. Pyth feed list from Pyth Hermes. Token list data and quotes: <a href="https://jup.ag" target="_blank" rel="noopener">Powered by Jupiter</a>. Not affiliated with or endorsed by CoinGecko, Pyth or Jupiter. Generated __GENERATED__ UTC.<br><b>Keys and plans.</b> This page and the demo need no key and no paid plan: the page is a static file with its data built in, and the daily refresh runs on CoinGecko's free Demo plan (the key stays on the server, never in the page). The "check any wallet" box and the Blink go through a free Cloudflare Worker that holds that key. The Worker's wallet lookups also use a Solana RPC address (a free-tier provider such as Helius); without it the wallet check cannot run, and the token check still works. Pool fees (Orca, Raydium, Meteora DLMM) are read from public on-chain data via Solana RPC, and Jupiter quotes from its public, keyless API. <a href="https://github.com/sl6an2165/paper-vs-pocket#keys-and-plans">More in the README</a>.</footer>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function(){
'use strict';
var P=JSON.parse(document.getElementById('payload').textContent);
var PMAX=300,rows=P.rows||[],meta=P.meta||{},sum=P.summary||{},LK=P.lookalikes||[],CASES=P.cases||[],WAL=P.wallets||[],HIST=P.history||{},TRUST=P.trust||{},DAYS=meta.days||[],PROXY=meta.proxy_url||'';
var MINT_RE=/^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
var OUT=P.outside||{},PAIRS=P.pairs||null,REPORT_URL='__REPORT__',BURN=__BURN__;
__PAIRMATHJS__
function $(id){return document.getElementById(id);}
function el(t,txt,cls){var e=document.createElement(t);if(txt!==undefined&&txt!==null)e.textContent=txt;if(cls)e.className=cls;return e;}
function nz(v){return v===null||v===undefined||v==='';}
/* liquidity trust scorer: inlined from worker/src/trustmeter.js (same file the Worker uses) */
__TRUSTJS__
// UNSTABLE numbers lead with the lowest daily reading and the range, never the latest reading alone.
function unst(r){return !!(r&&r.unstable&&!nz(r.reserve_min)&&!nz(r.reserve_max));}
function poolsTxt(r){return unst(r)?'as little as '+usd(r.reserve_min):usd(r.token_side_reserve_all_pools_usd);}
function gapTxt(r){return unst(r)&&!nz(r.gap_min)&&!nz(r.gap_max)?xx(r.gap_min)+' to '+xx(r.gap_max):xx(r.gap_ratio);}
// The other token in the main pool, when it is itself a flagged lookalike: returns a short label, else ''.
function otherLk(r){if(!r||!r.main_pool_other_is_lookalike||!r.main_pool_other_mint)return '';var o=LK.filter(function(x){return x.address===r.main_pool_other_mint;})[0];
 return (o&&o.looks_like?'a lookalike '+o.looks_like+' ':'a lookalike ')+'('+short(r.main_pool_other_mint)+')';}
function unstSub(r){return unst(r)?'Lowest of '+r.days_seen+' daily readings; the latest is '+usd(r.token_side_reserve_all_pools_usd)+'.':'';}
function cardTitle(c,lkOf){var t=c.symbol+(c.name&&c.name!==c.symbol?' \u00b7 '+c.name:'');if(LKSET[c.address])t+=' \u00b7 lookalike'+(lkOf?' of '+lkOf:'');return t;}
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
function dubaiShort(utc){if(!utc)return '';var d=new Date(String(utc).replace(' ','T')+':00Z');if(isNaN(d))return utc;var x=new Date(d.getTime()+4*3600e3);return x.getUTCDate()+' '+MON[x.getUTCMonth()]+' '+pad(x.getUTCHours())+':'+pad(x.getUTCMinutes())+' Dubai';}
function dshort(ds){var p=String(ds).split('-');return p.length===3?(+p[2])+' '+MON[+p[1]-1]:ds;}
function vlink(href,txt){var a=link(href,txt);a.className='v';a.title='Verify on GeckoTerminal';return a;}
function labelize(t){var hs=Array.prototype.map.call(t.querySelectorAll('thead th'),function(h){return h.textContent;});
 Array.prototype.forEach.call(t.querySelectorAll('tbody tr'),function(r){var i=0;Array.prototype.forEach.call(r.children,function(td){if(td.classList.contains('msum')||td.classList.contains('mtoggle'))return;if(hs[i])td.setAttribute('data-label',hs[i]);i++;});});}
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
function circEnd(r){return (r.circular_reasons||[]).join(' ').indexOf('priced by the token')>=0?', priced by the token\u2019s own price.':'.';}
function rangeNote(r,box){if(!r)return;if((r.days_seen||0)>=2){var t='Over '+r.days_seen+' daily runs: token in pools ranged '+usd(r.reserve_min)+' to '+usd(r.reserve_max)+(r.gap_days_1000?' (gap above 1,000× on '+r.gap_days_1000+' of '+r.days_seen+' days)':'')+'.';
 box.appendChild(el('div',(r.unstable?'UNSTABLE: ':'')+t,'range'));}if(r.circular_tvl&&(r.circular_reasons||[]).length){var cd=el('div',undefined,'range');cd.appendChild(el('span','\u26a0 Circular TVL','pill b-high'));cd.appendChild(document.createTextNode(' \u00b7 '+r.circular_reasons[0].split(' TVL is')[0].replace('its main pool\'s','Main pool')+'; other side '+r.circular_reasons[0].split('other side ')[1].split(')')[0]+circEnd(r)));var ch=el('details',undefined,'how');ch.appendChild(el('summary','How we worked this out'));r.circular_reasons.forEach(function(x){ch.appendChild(el('p',x.charAt(0).toUpperCase()+x.slice(1)+'.'));});cd.appendChild(ch);box.appendChild(cd);}}
/* header + banner */
$('updated').textContent=(meta.mode==='live'?'Last updated ':'Snapshot ')+dubai(meta.generated);
$('snap').textContent=[(sum.tokens||0)+' tokens',DAYS.length?DAYS.length+' day'+(DAYS.length>1?'s':'')+' of snapshots ('+dshort(DAYS[0])+(DAYS.length>1?' – '+dshort(DAYS[DAYS.length-1]):'')+')':'',meta.mode==='test'?'synthetic sample':'',meta.calls_note].filter(Boolean).join(' · ');
if(meta.mode==='test'){$('modebanner').appendChild(el('div','TEST MODE: SYNTHETIC sample data, not real market data. Do not quote these numbers.','testb'));}
if(meta.mode==='demo'){$('modebanner').appendChild(el('div','DEMO MODE: rebuilt offline from recorded real CoinGecko responses (snapshot '+dubai(meta.source_snapshot)+'). Values are not live.','testb'));}
/* 30-second tour */
(function(){var box=$('tour');function item(n,href,t,sub){var a=el('a');a.href=href;a.appendChild(el('em','STEP '+n));a.appendChild(el('b',t));a.appendChild(el('span',sub));box.appendChild(a);}
 var c=CASES[0];if(c)item(1,'#token='+c.address,c.symbol+': '+usd(c.valuation_usd)+' on paper, '+poolsTxt(c)+' in its pools'+(unst(c)?' (UNSTABLE)':''),'Open the token card: numbers, red flags, history, share link.');
 var w=WAL[0];if(w)item(2,'#wallet='+w.owner,(w.label||short(w.owner)).replace(' (public)','')+': '+usd(w.paper_usd)+' on paper vs '+usd(w.pocket_usd),'What a real wallet could sell for, holding by holding.');
 item(3,'#lookalike',LK.length+' lookalike stablecoin'+(LK.length===1?'':'s')+' detected','Tickers that read as USDT or USDC but are not the canonical mint.');
 if(!box.children.length)$('tourbox').style.display='none';})();
function legendBox(){var d=el('details',undefined,'legend');d.appendChild(el('summary','What the labels mean'));var dl=el('dl');
 ['GAP>','EXIT10k>','CONCENTRATED','SUSPECT TOP POOL','MC EXCEEDS FDV','UNSTABLE','CIRCULAR TVL','FDV'].forEach(function(k){var x=FLAGHELP.filter(function(q){return q[0]===k;})[0];if(!x)return;var dt=el('dt');dt.appendChild(flagChip(k==='GAP>'?'GAP>100×':(k==='EXIT10k>'?'EXIT10k>10%':k)));dl.appendChild(dt);dl.appendChild(el('dd',x[1]));});
 d.appendChild(dl);d.appendChild(el('p','Tap or hover a label anywhere on the page to see its meaning.','note'));return d;}
var FLAGHELP=[['FDV','Fully diluted valuation: price × the token\u2019s total (or max) supply. The valuation uses this when CoinGecko provides it, otherwise its market cap.'],
 ['GAP>','The headline valuation divided by the token-side liquidity in all its pools. GAP>100× means the valuation is more than 100 times what sits in the pools.'],
 ['EXIT10k>','Estimated loss on a $10,000 sale into the token\u2019s pools, even on the generous model, is above 10%.'],
 ['CONCENTRATED','The pool uses concentrated liquidity (CLMM/DLMM), so its TVL is not the depth near the current price and the result is only a rough guide. Keyword guess on the DEX id; may miss some.'],
 ['SUSPECT TOP POOL','Less than 1% of its main pool\u2019s value is this token, so the reported pool value mostly comes from the other coin.'],
 ['MC EXCEEDS FDV','CoinGecko\u2019s market cap is more than 1.5× its FDV, which cannot be true if both are right: a data problem.'],
 ['UNSTABLE','Across the daily runs so far, the largest reading of token-side liquidity is 50× or more the smallest (zero readings ignored). Don\u2019t lean on any single day\u2019s number.'],
 ['CIRCULAR TVL','The main pool\u2019s reported TVL is at least $100k but its other side is under 0.1% of it, so that TVL is priced by the token\u2019s own price. A separate label: it says nothing about day-to-day movement.'],
 ['THIN POOL','The main pool\u2019s TVL is under $50,000.'],
 ['NO USABLE LIQUIDITY','No usable token-side liquidity was reported in any pool.'],
 ['BONDING CURVE','Still on a launchpad bonding curve, not a pool, so pool maths does not apply.'],
 ['UNUSUAL SYMBOL','The ticker has non-standard or lookalike characters.'],
 ['SAME-ASSET POOL','The main pool pairs the token with itself or a wrapped version of itself.'],
 ['LIQ DOWN','Token-side liquidity fell more than 20% since the previous daily run.'],
 ['NO VALUATION','CoinGecko gives neither a market cap nor an FDV.']];
function flagHelp(f){for(var i=0;i<FLAGHELP.length;i++){if(f.indexOf(FLAGHELP[i][0])===0)return FLAGHELP[i][1];}return '';}
function flagChip(f){var s=el('span',f,'flag'+(/UNSTABLE|CIRCULAR/.test(f)?' u':/GAP|EXIT|NO USABLE|SUSPECT|UNUSUAL|LIQ DOWN/.test(f)?' r':''));var h=flagHelp(f);
 if(h){s.title=h;s.setAttribute('tabindex','0');s.setAttribute('role','button');s.setAttribute('aria-label',f+': '+h+' (tap for details)');
  s.addEventListener('click',function(e){e.stopPropagation();showFlagTip(s,f,h);});
  s.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();showFlagTip(s,f,h);}});}
 return s;}
var FLAGTIP=null;
function showFlagTip(anchor,f,h){if(FLAGTIP){var same=FLAGTIP._for===anchor;FLAGTIP.remove();FLAGTIP=null;if(same)return;}
 var t=el('div',undefined,'flagtip');t.setAttribute('role','tooltip');t.appendChild(el('b',f+' '));t.appendChild(document.createTextNode(h));t._for=anchor;
 document.body.appendChild(t);var r=anchor.getBoundingClientRect();var top=r.bottom+window.scrollY+6,left=Math.max(8,Math.min(r.left+window.scrollX,window.scrollX+document.documentElement.clientWidth-t.offsetWidth-8));
 t.style.top=top+'px';t.style.left=left+'px';FLAGTIP=t;
 setTimeout(function(){document.addEventListener('click',tipAway);document.addEventListener('keydown',tipEsc);},0);}
function tipAway(){if(FLAGTIP){FLAGTIP.remove();FLAGTIP=null;}document.removeEventListener('click',tipAway);document.removeEventListener('keydown',tipEsc);}
function tipEsc(e){if(e.key==='Escape')tipAway();}
function flagsCell(td,v){(v?v.split(' | '):[]).forEach(function(f){td.appendChild(flagChip(f));});}
Array.prototype.forEach.call(document.querySelectorAll('.legendbox'),function(b){b.appendChild(legendBox());});

/* liquidity trust meter UI */
var LKSET={};LK.forEach(function(x){LKSET[x.address]=1;});
var ROWBY={};rows.forEach(function(r){ROWBY[r.address]=r;});LK.forEach(function(r){if(!ROWBY[r.address])ROWBY[r.address]=r;});
function trustFor(r){return trustScore(r,TRUST[r.address],!!LKSET[r.address]);}
var BANDNOTE='Concern here refers to the liquidity data in this snapshot, not to the project or its team.';
var TMGLYPH={red:'\u2715',amber:'\u25B2',green:'\u2713',grey:'\u25CB'},TMWORD={red:'Red flag',amber:'Caution',green:'Check passed',grey:'Note'};
function tmHelp(it){return (it.flag?flagHelp(it.flag):it.help)+(it.detail?' Here: '+it.detail+'.':'');}
function tmChip(it,res){var h=tmHelp(it);var s=el('span',TMGLYPH[it.level]+' '+it.label+(it.points?' \u2212'+(-it.points):'')+(res?tmNoChange(it,res):''),'tchip '+it.level);
 s.title=h;s.setAttribute('tabindex','0');s.setAttribute('role','button');
 s.setAttribute('aria-label',TMWORD[it.level]+': '+it.label+(it.points?', '+(-it.points)+' points deducted':', no points deducted')+'. '+h+' (tap for details)');
 s.addEventListener('click',function(e){e.stopPropagation();showFlagTip(s,it.label,h);});
 s.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();showFlagTip(s,it.label,h);}});return s;}
function tmTop(res,n){var neg=res.items.filter(function(i){return i.points<0;});return (neg.length?neg:res.items).slice(0,n);}
function tmChips(res,n){var d=el('div',undefined,'tchips');tmTop(res,n).forEach(function(i){d.appendChild(tmChip(i,res));});return d;}
function tmNoChange(it,res){return it.points===0&&it.level==='green'&&res.score<=24?' (doesn\u2019t change the score here)':'';}
function tmBands(){var out=[],hi=100;TRUST_BANDS.forEach(function(b){out.push(b[0]+'\u2013'+hi+' '+b[1]);hi=b[0]-1;});return out.join(', ');}
function tmBreakdown(res){var d=el('details');d.appendChild(el('summary','How this score was made'));var t=el('table',undefined,'tmtbl');t.setAttribute('aria-label','Liquidity trust score breakdown');
 function row(a,b,cls,sub){var tr=el('tr',undefined,cls);var c=el('td',a);if(sub)c.appendChild(el('small',sub));tr.appendChild(c);tr.appendChild(el('td',b));t.appendChild(tr);}
 row('Start','100');var passed=[];res.items.forEach(function(i){if(i.points===0&&i.level==='green'){passed.push(i.label);return;}row(TMGLYPH[i.level]+' '+i.label,i.points?'\u2212'+(-i.points):'0','',i.detail?'Because '+i.detail+'.':'');});
 if(passed.length)row('Also checked, no effect on the score: '+passed.join('; '),'0','tmgrey');
 if(res.cap_reason==='lookalike')row('Capped: a lookalike mint can never score above '+LOOKALIKE_CAP,String(LOOKALIKE_CAP));
 if(res.unchecked)row('Unchecked: without on-chain checks the score cannot exceed '+UNCHECKED_CAP,res.cap_reason==='unchecked'?String(UNCHECKED_CAP):'not binding');
 row('Liquidity trust',res.score+'/100 ('+res.band+')','tot');d.appendChild(t);
 var n=el('p','Bands: '+tmBands()+'. Rule-based and fully shown: nothing here is hidden or weighted by a model. See the methodology below.','note');d.appendChild(n);return d;}
function tmUncheckedChip(){var s=el('span','\u25CB unchecked','tchip grey');var h='On-chain checks (mint and freeze authority, top holders) were not run for this token, so its score cannot exceed '+UNCHECKED_CAP+' (Mixed).';
 s.title=h;s.setAttribute('tabindex','0');s.setAttribute('role','button');s.setAttribute('aria-label','Unchecked on-chain: '+h+' (tap for details)');
 s.addEventListener('click',function(e){e.stopPropagation();showFlagTip(s,'Unchecked',h);});
 s.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();showFlagTip(s,'Unchecked',h);}});return s;}
function tmMeter(res,opts){opts=opts||{};var box=el('div',undefined,'tm tm-'+res.level);box.setAttribute('role','group');
 box.setAttribute('aria-label',res.line.replace(' '+TRUST_DISCLAIMER,''));
 var head=el('div',undefined,'tmhead');head.appendChild(el('span','Liquidity trust','tmtitle'));box.appendChild(head);
 if(!res.scored){head.appendChild(el('span','Not scored','tmband'));box.appendChild(el('p','Not enough data for this token: its pool partner is unknown or nothing could be measured. A missing score is not a good score.','note'));
  box.appendChild(el('p',TRUST_DISCLAIMER,'tmdisc'));return box;}
 var sc=el('div',undefined,'tmscore');sc.appendChild(el('b',String(res.score)));sc.appendChild(el('small','/100'));var bp=el('span',res.band,'tmband');bp.title=BANDNOTE;sc.appendChild(bp);if(res.unchecked)sc.appendChild(tmUncheckedChip());head.appendChild(sc);
 var bar=el('div',undefined,'tmbar');bar.setAttribute('role','meter');bar.setAttribute('aria-label','Liquidity trust score');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax','100');
 bar.setAttribute('aria-valuenow',String(res.score));bar.setAttribute('aria-valuetext',res.score+' out of 100, '+res.band+(res.unchecked?', unchecked on-chain':''));
 var fi=el('i');fi.style.width=res.score+'%';bar.appendChild(fi);TRUST_BANDS.slice(0,-1).forEach(function(b){var x=el('b');x.style.left=b[0]+'%';bar.appendChild(x);});box.appendChild(bar);
 var sl=el('div',undefined,'tmscale');sl.setAttribute('aria-hidden','true');['0'].concat(TRUST_BANDS.slice(0,-1).map(function(b){return String(b[0]);}).reverse(),['100']).forEach(function(x){sl.appendChild(el('span',x));});box.appendChild(sl);
 var nchip=opts.chips||3;box.appendChild(tmChips(res,nchip));
 var negs=res.items.filter(function(i){return i.points<0;});if(negs.length>nchip){var rest=negs.slice(nchip);box.appendChild(el('p',rest.length+' more deduction'+(rest.length>1?'s':'')+' in the breakdown ('+rest.reduce(function(a,i){return a+i.points;},0)+' points in total)','tmmore'));}
 if(res.cap_reason==='lookalike')box.appendChild(el('p','Capped at '+LOOKALIKE_CAP+': a lookalike mint can never score above this, however much liquidity it shows.','note'));
 if(res.unchecked)box.appendChild(el('p','Unchecked: on-chain checks were not run for this token, so the score cannot exceed '+UNCHECKED_CAP+' (Mixed).','note'));
 box.appendChild(tmBreakdown(res));box.appendChild(el('p',TRUST_DISCLAIMER,'tmdisc'));return box;}
function tmMini(res){var w=el('span',undefined,'tmwrap');var s=res.scored?el('span',TMGLYPH[res.level]+' '+res.score+'/100 \u00b7 '+res.band,'tmini '+res.level):el('span','Not scored','tmini ns');
 s.title=res.scored?BANDNOTE:'Not scored: this token is not in the daily snapshot, or has too little data.';s.setAttribute('aria-label',res.scored?'Liquidity trust '+res.score+' out of 100, '+res.band+(res.unchecked?', unchecked on-chain':''):'Liquidity trust not scored');w.appendChild(s);
 if(res.unchecked){var u=el('span','\u25CB unchecked','tmini unck');u.title='Unchecked: the score exists, but the on-chain checks were not run, so it cannot exceed '+UNCHECKED_CAP+'.';w.appendChild(u);}return w;}
function tmLegend(){var p=el('p',undefined,'tmleg');var a=el('span','\u25CB unchecked','tmini unck');var b=el('span','Not scored','tmini ns');
 p.appendChild(a);p.appendChild(document.createTextNode(' = the token has a score, but the on-chain checks (mint and freeze authority, top holders) were not run, so it is capped at '+UNCHECKED_CAP+'. '));p.appendChild(b);
 p.appendChild(document.createTextNode(' = the token is not in the daily snapshot (or has too little data), so there is no score.'));return p;}
function poolSrcTxt(s){return {coingecko_top:'CoinGecko\u2019s top pool',real_liquidity:'Replaced CoinGecko\u2019s top pool (it looked fake) with the pool holding the most real SOL, USDC or USDT liquidity',lookup_failed:'CoinGecko\u2019s top pool (the check for a better one failed, so it was kept)',fragmented_kept:'CoinGecko\u2019s top pool (real liquidity is split over many pools, so no pool was swapped in)'}[s]||'\u2013';}
function estNote(res,r){if(!res||!res.scored||!ESTABLISHED[r.address])return '';var neg=res.items.filter(function(i){return i.points<0;});if(!neg.length)return '';
 var sym=r.symbol||short(r.address);var s=sym+' scores '+res.score+', not 100: '+neg.map(function(i){return i.label.toLowerCase()+' \u2212'+(-i.points);}).join(', ')+'. These describe its main pool in this snapshot, not '+sym+' itself.';
 var clean=Object.keys(ESTABLISHED).map(function(m){return ROWBY[m];}).filter(function(o){if(!o||o.address===r.address)return false;var q=trustFor(o);return q.scored&&!q.items.some(function(i){return i.points<0;});});
 if(clean.length)s+=' '+clean.map(function(o){return o.symbol+' scores '+trustFor(o).score;}).join(' and ')+', because '+(clean.length>1?'their main pools have':'its main pool has')+' none of these deductions.';return s;}
rows.forEach(function(r){var t=trustFor(r);r._tm=t.score;r._tmres=t;});
var NCHK=(meta.trust_checked!==undefined&&meta.trust_checked!==null)?meta.trust_checked:Object.keys(TRUST).length;
Array.prototype.forEach.call(document.querySelectorAll('.tmcov'),function(b){b.textContent='On-chain checks (mint and freeze authority, top holders) ran on '+NCHK+' of '+rows.length+' tokens this run: every lookalike and the biggest flagged gaps. The rest are marked "unchecked" and their liquidity trust score cannot exceed '+UNCHECKED_CAP+' (Mixed), except SOL, USDC and USDT.';});
/* outside lists: chips from other public lists. Information only, never part of the score. One summary line per token; tap it to see the chips, tap a chip for its detail. */
function outChips(m,open){var o=OUT[m];if(!o||!o.chips||!o.chips.length)return null;
 var nf=0,nn=0,np=0,credit=false;o.chips.forEach(function(c){if(c.level==='flag')nf++;else if(c.level==='note')nn++;else np++;if(c.credit)credit=true;});
 var parts=[];if(nf)parts.push(nf+(nf>1?' flags':' flag'));if(nn)parts.push(nn+(nn>1?' not on a list':' not on a list'));if(np)parts.push(np+' confirmed');
 var d=el('details',undefined,'odet');if(open)d.open=true;var sm=el('summary',undefined,'osum');sm.appendChild(document.createTextNode('Outside lists: '));if(nf)sm.appendChild(el('span',nf+(nf>1?' flags':' flag'),'pill b-high'));if(nf&&(nn||np))sm.appendChild(document.createTextNode(' \u00b7 '));var rest=[];if(nn)rest.push(nn+' not on a list');if(np)rest.push(np+' confirmed');if(rest.length)sm.appendChild(el('span',rest.join(' \u00b7 '),nn&&!np?'pill b-na':(np&&!nn?'pill b-low':'')));d.appendChild(sm);
 var row=el('div',undefined,'ochips');var det=el('div',undefined,'odetail');det.style.display='none';var cur=null;
 o.chips.forEach(function(c){var s=el('span',c.text,'ochip '+c.level);s.tabIndex=0;s.setAttribute('role','button');s.title=c.detail||'';
  function openD(){if(cur===c){det.style.display='none';cur=null;return;}cur=c;det.textContent=c.detail||c.text;if(c.url){det.appendChild(document.createTextNode(' '));det.appendChild(link(c.url,'Source'));}det.style.display='block';}
  s.addEventListener('click',openD);s.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();openD();}});row.appendChild(s);});
 d.appendChild(row);d.appendChild(det);
 if(credit){var cr=el('div',undefined,'onote');cr.appendChild(link('https://jup.ag','Powered by Jupiter'));d.appendChild(cr);}
 return d;}
/* case file */
(function(){var box=$('cases');if(!CASES.length){box.appendChild(el('p','No token in this snapshot crossed the case-file bar (valuation of $1M or more and a gap above 1,000×).','note'));return;}
 var groups=[],gmap={};CASES.forEach(function(c){var k=(c.symbol||'')+'\u0000'+(c.name||'');if(!gmap[k]){gmap[k]={main:c,others:[]};groups.push(gmap[k]);}else gmap[k].others.push(c);});
 groups.forEach(function(g){var c=g.main;var d=el('div',undefined,'case');d.appendChild(el('h3',cardTitle(c,c.lookalike&&c.lookalike.looks_like)));d.appendChild(el('div',c.address,'mint'));
  if((c.symbol||'').toUpperCase()==='MONERO')d.appendChild(el('div','An unrelated Solana token that shares the name \u201cMONERO\u201d; not Monero (XMR) itself.','note'));
  if(c.lookalike){var L=c.lookalike;d.appendChild(el('div',(L.letters&&L.letters.length?'Ticker reads as '+L.looks_like+' but uses '+L.letters.length+' non-Latin lookalike letters':'Same ticker as '+L.looks_like+', but a different mint')+'. Canonical '+L.looks_like+' mint on CoinGecko: '+short(L.canonical_mint)+'.','note'));}
  d.appendChild(tmMeter(trustFor(c)));var oc=outChips(c.address);if(oc)d.appendChild(oc);
  var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper ('+(c.valuation_basis==='fdv'?'FDV':'market cap')+')'));var ab=el('b');ab.appendChild(vlink(gtToken(c.address),usd(c.valuation_usd)));a.appendChild(ab);
  var b=el('div',undefined,'pocket');b.appendChild(el('small',unst(c)?'Token held in all its pools (lowest daily reading)':'Token held in all its pools'));var bb=el('b');bb.appendChild(vlink(gtToken(c.address),poolsTxt(c)));b.appendChild(bb);if(unst(c))b.appendChild(el('small',unstSub(c),'rng'));pv.appendChild(a);pv.appendChild(b);d.appendChild(pv);
  var gl=el('p',undefined,'gapline');gl.appendChild(document.createTextNode('Paper valuation is '));gl.appendChild(el('b',gapTxt(c)));gl.appendChild(document.createTextNode(' the token in its pools.'));d.appendChild(gl);
  rangeNote(c,d);
  var cand=[];function lil(parts){var x=el('li');parts.forEach(function(q){x.appendChild(typeof q==='string'?document.createTextNode(q):q);});return x;}
  var tv=function(v){return c.main_pool?vlink(gtPool(c.main_pool),usd(v)):usd(v);};
  var olk=otherLk(c);
  if(!nz(c.main_pool_tvl_usd)&&!c.circular_tvl){cand.push(olk?lil(['The main pool\u2019s ',tv(c.main_pool_tvl_usd),' TVL is mostly the other side of the pair (',tv(c.main_pool_quote_side_usd),'): ',olk,' with no real value, so a seller would not get that amount.']):lil(['Its main pool reports ',tv(c.main_pool_tvl_usd),' TVL, of which ',tv(c.main_pool_quote_side_usd),' is the other side of the pair (what a seller would actually receive).']));}
  var tt=TRUST[c.address];if(tt&&(tt.red_flags||[]).length){var top=(tt.red_flags||[]).filter(function(f){return /^Top 10/.test(f);})[0];if(top)cand.push(el('li',top));}
  if(!nz(c.sell_10k_loss_pct_main)&&c.sell_10k_loss_pct_main>=meta.loss_flag)cand.push(el('li','Selling $10k loses an estimated '+pct(c.sell_10k_loss_pct_main)+', even on the generous model.'));
  if(!nz(c.pool_age_days)&&c.pool_age_days<7)cand.push(el('li','Main pool age: '+c.pool_age_days+' days.'));
  var more=[];
  if(!nz(c.volume_24h_usd))more.push(lil(['Reported 24h volume: ',c.main_pool?vlink(gtPool(c.main_pool),usd(c.volume_24h_usd)):usd(c.volume_24h_usd),(nz(c.buys_24h)?'':' from '+c.buys_24h+' buys and '+c.sells_24h+' sells in the main pool')+'.']));
  if(!nz(c.sell_10k_loss_pct_main)&&c.sell_10k_loss_pct_main<meta.loss_flag)more.push(el('li','Estimated loss on a $10k sale, even on the generous model: '+pct(c.sell_10k_loss_pct_main)+'.'));
  if(!nz(c.pool_age_days)&&c.pool_age_days>=7)more.push(el('li','Main pool age: '+c.pool_age_days+' days.'));
  if(!nz(c.main_pool_tvl_usd)&&c.circular_tvl)more.push(lil(['Its main pool reports ',tv(c.main_pool_tvl_usd),' TVL, of which ',tv(c.main_pool_quote_side_usd),' is the other side of the pair.']));
  var shown=cand.slice(0,3);cand.slice(3).forEach(function(x){more.push(x);});
  var ul=el('ul');shown.forEach(function(x){ul.appendChild(x);});if(shown.length)d.appendChild(ul);
  var dd=el('details',undefined,'cdet');dd.appendChild(el('summary','All details and on-chain checks'));
  if(more.length){var ul2=el('ul');more.forEach(function(x){ul2.appendChild(x);});dd.appendChild(ul2);}
  redFlags(c.address,dd);d.appendChild(dd);
  var p=el('p',undefined,'note');p.appendChild(document.createTextNode('Verify on GeckoTerminal: '));p.appendChild(link(gtToken(c.address),'token on GeckoTerminal'));
  if(c.main_pool){p.appendChild(document.createTextNode(' · '));p.appendChild(link(gtPool(c.main_pool),'main pool'));}d.appendChild(p);
  shareRow(d,'token='+c.address);
  if(g.others.length){var dt=el('details',undefined,'others');dt.appendChild(el('summary',g.others.length+' other mint'+(g.others.length>1?'s':'')+' share this name'));
   g.others.forEach(function(o){var od=el('div',undefined,'othercard');od.appendChild(el('div',o.address,'mint'));
    var line=el('div',undefined,'othersum');line.appendChild(document.createTextNode(usd(o.valuation_usd)+' on paper · '+poolsTxt(o)+' in pools · gap '+gapTxt(o)+' · '));var ol=el('a','open card');ol.href='#token='+o.address;line.appendChild(ol);
    od.appendChild(line);if(o.flags){var fp=el('div');flagsCell(fp,o.flags);od.appendChild(fp);}rangeNote(o,od);dt.appendChild(od);});
   d.appendChild(dt);}
  box.appendChild(d);});})();
/* stats */
(function(){var g=$('cards');function card(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v));c.appendChild(el('span',l));g.appendChild(c);}
 card(String(sum.tokens||0),'Solana tokens analysed');card(String(sum.gap_over||0),'valued at more than '+meta.gap_flag+'× their token-side liquidity');
 card(String(sum.loss10k_over||0)+' of '+(sum.with_loss||0),'where a $10k sale is estimated to lose more than '+meta.loss_flag+'%');
 card(nz(sum.median_loss_10k)?'–':pct(sum.median_loss_10k),'median estimated loss on a $10k sale');card(String(LK.length),'lookalike or same-ticker tokens detected');card(NCHK+' of '+rows.length,'tokens got on-chain checks (mint/freeze, holders) this run');})();
/* lookalike table */
(function(){var th=document.querySelector('#lktbl thead'),tb=document.querySelector('#lktbl tbody');var tr=el('tr');
 [['Ticker shown','l'],['Mint','l'],['Valuation',''],['Token in pools',''],['Gap',''],['Liquidity trust','l w'],['On-chain red flags','l w']].forEach(function(h){tr.appendChild(el('th',h[0],h[1]));});th.appendChild(tr);
 var list=LK.slice().sort(function(a,b){return (b.severity-a.severity)||((b.valuation_usd||0)-(a.valuation_usd||0));});
 if(!list.length){$('lktblw').hidden=true;$('lkempty').hidden=false;$('lkempty').textContent='No lookalikes this run: none among today\u2019s top '+rows.length+' by volume.';}  /* 11 Dec: no empty table headers */
 list.forEach(function(x){var r=el('tr',undefined,'clickable');r.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(x.address);});
  var c0=el('td',undefined,'l');c0.appendChild(el('b',x.symbol+' → reads as '+x.looks_like));c0.appendChild(el('small',x.level,'lklvl'));
  if(x.letters&&x.letters.length){var ld=el('details',undefined,'lkl');ld.appendChild(el('summary','Which letters?'));ld.appendChild(el('div',x.letters.join(' · '),'lkletters'));ld.addEventListener('click',function(e){e.stopPropagation();});c0.appendChild(ld);}r.appendChild(c0);
  var c1=el('td',undefined,'l mono');c1.appendChild(vlink(gtToken(x.address),short(x.address)));r.appendChild(c1);
  var c2=el('td');c2.appendChild(vlink(gtToken(x.address),usd(x.valuation_usd)));r.appendChild(c2);
  var c3=el('td');c3.appendChild(vlink(gtToken(x.address),poolsTxt(x)));var cr=el('div',undefined,'chiprow');if(x.unstable)cr.appendChild(flagChip('UNSTABLE'));if(x.circular_tvl)cr.appendChild(flagChip('CIRCULAR TVL'));if(cr.children.length)c3.appendChild(cr);if((x.days_seen||0)>=2&&!nz(x.reserve_min)&&!nz(x.reserve_max))c3.appendChild(el('small','range '+usd(x.reserve_min)+' – '+usd(x.reserve_max)+' over\u00a0'+x.days_seen+'\u00a0runs','rng'));r.appendChild(c3);
  r.appendChild(el('td',gapTxt(x)));
  var ct=el('td',undefined,'l w');var tres=trustFor(x);ct.appendChild(tmMini(tres));var oc3=outChips(x.address);if(oc3)ct.appendChild(oc3);r.appendChild(ct);
  var c5=el('td',undefined,'l w');var t=TRUST[x.address];if(t){var rf=t.red_flags||[];c5.appendChild(el('b',rf.length?rf.length+' red flag'+(rf.length>1?'s':''):'none found'));
   rf.slice(0,2).forEach(function(f){c5.appendChild(el('small','• '+f.split(':')[0].split(' (')[0]));});if(rf.length>2)c5.appendChild(el('small','• +'+(rf.length-2)+' more in the card'));}
  else c5.appendChild(el('small','not checked this run'));r.appendChild(c5);tb.appendChild(r);});
 labelize(document.getElementById('lktbl'));
 $('lknote').textContent='Letters are listed under "Which letters?". Canonical mints come from CoinGecko /coins/list (include_platform=true): '+Object.keys(meta.canonical||{}).map(function(k){return k+' '+short(meta.canonical[k]);}).join(', ')+'. Click a row for the full on-chain checks.';})();
/* lookalike watchlist (11 Dec): mints the lookalike check detected on earlier published pages, with when and why, frozen figures;
   display only (never in LKSET, never scored). Loaded from lookalike_watchlist.json by page.render. */
/* "9 published runs over 4 days (5 – 9 Dec)": both numbers are frozen with the entry and change only when the detection catches the mint again */
function wlRuns(n,days){var t=n+' published run'+(n===1?'':'s'),d=(days||[]).length;if(d>1)t+=' over '+d+' days ('+dshort(days[0])+' \u2013 '+dshort(days[d-1])+')';else if(d===1&&n>1)t+=' on '+dshort(days[0]);return t;}
(function(){var W=P.watchlist||[];if(!W.length)return;var box=$('lkwatch');box.hidden=false;
 box.appendChild(el('h3','Watchlist: detected as lookalikes on earlier runs'));
 box.appendChild(el('p','Lookalikes detected on earlier published runs, kept here with when and why so they stay visible after they drop out of the top 60. The figures are from the last published page that detected them, not today; they are not refreshed and do not count toward any score.','sub'));
 var w=el('div',undefined,'tablew'),t=el('table',undefined,'rt'),th=el('thead'),tb=el('tbody'),tr=el('tr');
 [['Ticker shown','l'],['Mint','l'],['Seen','l w'],['Why','l w'],['Last figures','l w']].forEach(function(h){tr.appendChild(el('th',h[0],h[1]));});th.appendChild(tr);t.appendChild(th);t.appendChild(tb);w.appendChild(t);box.appendChild(w);
 W.forEach(function(x){var R=x.reason||{},C=x.case||{},r=el('tr');
  var c0=el('td',undefined,'l');c0.appendChild(el('b',(R.symbol||'?')+' \u2192 reads as '+(R.looks_like||'?')));c0.appendChild(el('small',R.level||'','lklvl'));
  if(R.letters&&R.letters.length){var ld=el('details',undefined,'lkl');ld.appendChild(el('summary','Which letters?'));ld.appendChild(el('div',R.letters.join(' \u00b7 '),'lkletters'));c0.appendChild(ld);}r.appendChild(c0);
  var c1=el('td',undefined,'l mono');c1.appendChild(vlink(gtToken(x.address),short(x.address)));r.appendChild(c1);
  var c2=el('td',undefined,'l w'),n=x.published_runs_flagged||0,inTop=(x.in_top_runs===undefined?n:x.in_top_runs),out=(x.outside_top_runs||[]);
  if(out.length){if(inTop>0)c2.appendChild(el('span','Detected as a lookalike in the top 60 on '+wlRuns(inTop,null)));
   out.forEach(function(g){var d=new Date(String(g).replace(' ','T')+':00Z');c2.appendChild(el('small','Detected as a lookalike on '+d.getUTCDate()+' '+MON[d.getUTCMonth()]+' through the extra USDT/USDC pool search, outside that run\u2019s top 60'));});}
  else{c2.appendChild(el('span','In the top 60 on '+wlRuns(n,x.flagged_on)+', detected as a lookalike each time'));}
  c2.appendChild(el('small','First seen: '+dubai(x.first_flagged_utc)));c2.appendChild(el('small','Last seen: '+dubai(x.last_flagged_utc)));
  c2.appendChild(el('small',LKSET[x.address]?'Detected as a lookalike again in this run (see the table above)':'Not detected as a lookalike in this run'));r.appendChild(c2);
  r.appendChild(el('td',x.why||'','l w'));
  var c4=el('td',undefined,'l w');c4.appendChild(el('span','Valuation '+usd(C.valuation_usd)+' \u00b7 token in pools '+usd(C.token_side_reserve_all_pools_usd)+' \u00b7 gap '+xx(C.gap_ratio)));
  c4.appendChild(el('small','Liquidity trust '+C.trust_score+'/100 ('+C.trust_band+')'+((C.red_flags||[]).length?' \u00b7 '+C.red_flags.length+' red flag'+(C.red_flags.length>1?'s':''):'')));c4.appendChild(el('small','As of '+dubai(C.as_of_utc)));r.appendChild(c4);
  tb.appendChild(r);});
 labelize(t);
 var sizes=(W[0]&&W[0].top_sizes)||[60],small=sizes.filter(function(z){return z<60;});
 box.appendChild(el('p','We only check the top 60 tokens by 24h volume each run, plus a pool search for USDT and USDC, so lookalikes outside both are not covered.'
  +(small.length?' ('+small.join(' or ')+' tokens were on the list on some of the earlier runs.)':''),'sub lkcover'));})();
/* gap table */
var COLS=[['symbol','Token','l',null],['valuation_usd','Valuation',null,usd],['token_side_reserve_all_pools_usd','Token in pools',null,usd],
['gap_ratio','Gap',null,xx],['sell_1k_loss_pct_main','Loss $1k',null,pct],['sell_10k_loss_pct_main','Loss $10k',null,pct],
['volume_24h_usd','24h volume',null,usd],['liq_change_pct_vs_prev_snapshot','Liq. vs prev.',null,pct],['_tm','Liquidity trust','l',null]];
var sortKey='gap_ratio',sortDir=-1;
(function(){var tr=el('tr');COLS.forEach(function(c){var th=el('th',c[1],c[2]);th.addEventListener('click',function(){if(sortKey===c[0])sortDir=-sortDir;else{sortKey=c[0];sortDir=-1;}render();});tr.appendChild(th);});document.querySelector('#tbl thead').appendChild(tr);})();

function render(){var q=$('q').value.toLowerCase(),minT=parseFloat($('minTvl').value)||0,only=$('onlyFlag').checked;
 var list=rows.filter(function(r){if(q&&(r.symbol+' '+r.name+' '+r.address).toLowerCase().indexOf(q)<0)return false;if((r.main_pool_tvl_usd||0)<minT)return false;if(only&&!r.flags)return false;return true;});
 list.sort(function(a,b){var x=a[sortKey],y=b[sortKey],xn=nz(x),yn=nz(y);if(xn&&yn)return 0;if(xn)return 1;if(yn)return -1;if(typeof x==='string')return sortDir*x.localeCompare(y);return sortDir*(x-y);});
 var tb=document.querySelector('#tbl tbody');tb.textContent='';
 list.forEach(function(r){var tr=el('tr',undefined,'clickable');tr.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(r.address);});
  COLS.forEach(function(c){var v=r[c[0]],td=el('td',undefined,c[2]);if(c[0]==='_tm'){td.appendChild(tmMini(r._tmres));var tt=TRUST[r.address];var nrf=(tt&&tt.red_flags||[]).length;
    if(r.flags||nrf){var fd=el('details',undefined,'rowflags');fd.appendChild(el('summary','Flags ('+((r.flags?r.flags.split(' | ').length:0)+(nrf?1:0))+')'));var fl=el('div',undefined,'fl');flagsCell(fl,r.flags);if(nrf)fl.appendChild(el('span',nrf+' on-chain red flag'+(nrf>1?'s':''),'flag r'));fd.appendChild(fl);fd.addEventListener('click',function(e){e.stopPropagation();});td.appendChild(fd);}}
   else if(c[0]==='symbol'){td.appendChild(el('b',r.symbol));td.appendChild(el('small',(r.name&&r.name!==r.symbol?r.name:short(r.address))+(LKSET[r.address]?' \u00b7 lookalike':'')));}
   else if(c[0]==='token_side_reserve_all_pools_usd'&&unst(r)){td.appendChild(vlink(gtToken(r.address),poolsTxt(r)));var uc=el('div',undefined,'chiprow');uc.appendChild(flagChip('UNSTABLE'));td.appendChild(uc);}
   else if(c[0]==='gap_ratio'&&unst(r)&&!nz(r.gap_min)){td.textContent=gapTxt(r);td.className='hi';}
   else if(c[0]==='valuation_usd'||c[0]==='token_side_reserve_all_pools_usd'){if(nz(v))td.textContent='–';else td.appendChild(vlink(gtToken(r.address),c[3](v)));}
   else if(c[0]==='volume_24h_usd'&&r.main_pool&&!nz(v)){td.appendChild(vlink(gtPool(r.main_pool),c[3](v)));}
   else td.textContent=c[3]?c[3](v):(nz(v)?'':String(v));
   if(c[0]==='sell_10k_loss_pct_main'&&!nz(v))td.className=v>meta.loss_flag?'hi':(v>meta.loss_flag/2?'mid':'');
   if(c[0]==='gap_ratio'&&!nz(v))td.className=v>meta.gap_flag?'hi':(v>meta.gap_flag/2?'mid':'');tr.appendChild(td);});
  var ms=el('td',undefined,'msum');ms.textContent=usd(r.valuation_usd)+' on paper · '+poolsTxt(r)+' in pools · gap '+gapTxt(r);tr.insertBefore(ms,tr.children[1]||null);
  var tg=el('td',undefined,'mtoggle');tg.setAttribute('role','button');tg.setAttribute('tabindex','0');tg.textContent='Show all details ▾';
  function tog(e){e.stopPropagation();var o=tr.classList.toggle('mopen');tg.textContent=o?'Hide details ▴':'Show all details ▾';tg.setAttribute('aria-expanded',o?'true':'false');}
  tg.addEventListener('click',tog);tg.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();tog(e);}});
  tr.appendChild(tg);
  var keep={'symbol':1,'_tm':1},k=0;
  Array.prototype.forEach.call(tr.children,function(cell){if(cell===ms||cell===tg)return;var c=COLS[k++];if(c&&!keep[c[0]])cell.classList.add('mx');});
  tb.appendChild(tr);});
 if(!document.querySelector('#gaps .tmleg'))document.querySelector('#gaps .tablew').appendChild(tmLegend());labelize(document.getElementById('tbl'));$('count').textContent=list.length+' of '+rows.length+' shown';}
['q','minTvl','onlyFlag'].forEach(function(id){$(id).addEventListener('input',render);});render();
/* sparkline */
function spark(series,key){var pts=series.filter(function(p){return !nz(p[key]);});var w=320,h=70;var svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 svg.setAttribute('viewBox','0 0 '+w+' '+h);svg.setAttribute('width','100%');svg.setAttribute('height',h);
 if(pts.length<2){var t=document.createElementNS('http://www.w3.org/2000/svg','text');t.setAttribute('x',4);t.setAttribute('y',38);t.setAttribute('font-size','10.5');t.setAttribute('fill','#556275');t.setAttribute('class','svnote');
  t.textContent=pts.length?'One day so far ('+pts[0].date+'). A point is added each day.':'No history yet.';svg.appendChild(t);return svg;}
 var vs=pts.map(function(p){return Math.log10(Math.max(p[key],1e-9));});var mn=Math.min.apply(null,vs),mx=Math.max.apply(null,vs);if(mx===mn){mx+=1;}
 var d=pts.map(function(p,i){return (i?'L':'M')+(6+i*(w-12)/(pts.length-1)).toFixed(1)+' '+(h-8-(vs[i]-mn)/(mx-mn)*(h-16)).toFixed(1);}).join(' ');
 var path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',d);path.setAttribute('fill','none');path.setAttribute('stroke','#0f2a44');path.setAttribute('class','spk');path.setAttribute('stroke-width','2');svg.appendChild(path);return svg;}
/* history section */
var PALETTE=['#1d4ed8','#dc2626','#16a34a','#9333ea','#ea580c','#0891b2'];
function lineChart(series,dates,key,title){var W=1000,H=260,L=64,R=16,T=18,B=34;var wrap=el('div',undefined,'chart');wrap.appendChild(el('h3',title));
 var svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('width','100%');
 function S(t,at){var e=document.createElementNS('http://www.w3.org/2000/svg',t);for(var k in at)e.setAttribute(k,at[k]);svg.appendChild(e);return e;}
 var vals=[];series.forEach(function(s){s.pts.forEach(function(p){if(p[key]>0)vals.push(Math.log10(p[key]));});});if(!vals.length)return null;
 var mn=Math.floor(Math.min.apply(null,vals)),mx=Math.ceil(Math.max.apply(null,vals));if(mx===mn)mx+=1;
 function X(i){return dates.length<2?L+(W-L-R)/2:L+i*(W-L-R)/(dates.length-1);}function Y(v){return T+(H-T-B)*(1-(Math.log10(v)-mn)/(mx-mn));}
 for(var e=mn;e<=mx;e++){var y=T+(H-T-B)*(1-(e-mn)/(mx-mn));S('line',{x1:L,x2:W-R,y1:y,y2:y,stroke:'#e2e8f0','class':'grid'});var tx=S('text',{x:L-8,y:y+4,'text-anchor':'end','font-size':12,fill:'#556275','class':'ax'});tx.textContent=usd(Math.pow(10,e));}
 dates.forEach(function(d,i){var tx=S('text',{x:X(i),y:H-10,'text-anchor':'middle','font-size':12,fill:'#556275','class':'ax'});tx.textContent=dshort(d);});
 var leg=el('div',undefined,'legend');
 series.forEach(function(s,si){var col=PALETTE[si%PALETTE.length];var pts=[];dates.forEach(function(d,i){s.pts.forEach(function(p){if(p.date===d&&p[key]>0)pts.push([X(i),Y(p[key])]);});});
  if(pts.length>1)S('path',{d:pts.map(function(q,i){return (i?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1);}).join(' '),fill:'none',stroke:col,'stroke-width':2.5,'class':'ser s'+(si%PALETTE.length)});
  pts.forEach(function(q){S('circle',{cx:q[0],cy:q[1],r:4,fill:col,'class':'ser s'+(si%PALETTE.length)});});var li=el('span');var i=el('i','','s'+(si%PALETTE.length));i.style.background=col;li.appendChild(i);li.appendChild(document.createTextNode(s.label));leg.appendChild(li);});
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
 p.appendChild(el('h2',cardTitle(r,r.looks_like||(lk&&lk.looks_like))));p.appendChild(el('div',r.address,'mono'));p.appendChild(tmMeter(trustFor(r),{chips:4}));var oc2=outChips(r.address);if(oc2)p.appendChild(oc2);
 var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper'));var ab=el('b');ab.appendChild(vlink(gtToken(m),usd(r.valuation_usd)));a.appendChild(ab);
 var b=el('div',undefined,'pocket');b.appendChild(el('small',unst(r)?'Token in all pools (lowest daily reading)':'Token in all pools'));var bb=el('b');bb.appendChild(vlink(gtToken(m),poolsTxt(r)));b.appendChild(bb);if(unst(r))b.appendChild(el('small',unstSub(r),'rng'));pv.appendChild(a);pv.appendChild(b);p.appendChild(pv);rangeNote(r,p);redFlags(m,p);
 var kv=el('div',undefined,'kv');function k(n,v){kv.appendChild(el('div',n));kv.appendChild(el('div',v));}
 k('Gap (valuation ÷ token in pools)',gapTxt(r));k('Est. loss selling $1k',pct(r.sell_1k_loss_pct_main));k('Est. loss selling $10k',pct(r.sell_10k_loss_pct_main));
 k('Valuation basis',r.valuation_basis||'–');k('Price',usd(r.price_usd));function kl(n,href,v){kv.appendChild(el('div',n));var d=el('div');if(href&&v!=='–')d.appendChild(vlink(href,v));else d.textContent=v;kv.appendChild(d);}
 kl('Main pool TVL',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_tvl_usd));var olk2=otherLk(r);kl(olk2?'Main pool other side: '+olk2.replace(/^a /,'')+', no real value':'Main pool other side',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_quote_side_usd));
 kl('24h volume',r.main_pool&&gtPool(r.main_pool),usd(r.volume_24h_usd));k('Main DEX',r.main_dex||'–');if(r.main_pool_source)k('How we picked the pool',poolSrcTxt(r.main_pool_source));k('Pool age (days)',nz(r.pool_age_days)?'–':String(r.pool_age_days));k('Model',r.model_note||'–');p.appendChild(kv);if(ESTABLISHED[r.address])p.appendChild(el('p','The gap is not meaningful for reference assets (SOL, USDC, USDT).','note gapref'));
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
 var checked=(w.checked_count!==undefined&&w.checked_count!==null)?w.checked_count:(w.mints_held-(w.not_priced_over_limit||0));
 var counts=countLine(w.mints_held,checked,w.priced,Math.max(0,w.mints_held-checked));
 h.appendChild(el('div',(w.partial?'Partial result, still checking · ':'')+(w.live?'Checked live in your browser ':'Checked ')+dubai(w.generated||'')+' · '+counts+' · '+(w.token_accounts||0)+' token accounts ('+(w.empty_accounts||0)+' empty)','note'));box.appendChild(h);
 if(w.partial){var pb=el('p','Partial result: more tokens are still being priced, so these totals will change.','partialnote');pb.setAttribute('role','status');box.appendChild(pb);}
 var s=el('div',undefined,'walletsum');function cell(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v,'big'));c.appendChild(el('span',l));s.appendChild(c);}
 var PA=w.paper_usd,PO=w.pocket_usd;if(nos){PA=PA-(w.sol_paper_usd||0);PO=PO-(w.sol_pocket_usd||0);}var KP=PA>0?100*PO/PA:null;
 cell(usd(PA),'on paper (price × balance)'+(nos?', without native SOL':''));cell(usd(PO),'estimated if each holding were sold into its pools');cell(usd(PA-PO),'lost to thin liquidity or no market');
 cell(nz(KP)?'–':pct(KP),'of the paper value you could get out');box.appendChild(s);
 if(!nz(KP)){var bar=el('div',undefined,'kept');var i=el('i');i.style.width=Math.max(0,Math.min(100,KP))+'%';bar.appendChild(i);box.appendChild(bar);}
 var tw=el('div',undefined,'tablew');var t=el('table');t.className='rt';var th=el('thead');var tr=el('tr');
 ['Token','Amount','Paper value','Token in pools','Est. you get','Lost','Loss $1k','Liquidity trust','Status'].forEach(function(x,j){tr.appendChild(el('th',x,j===0?'l':(j>=7?'l w':'')));});th.appendChild(tr);t.appendChild(th);
 var ESTN={};var tb=el('tbody');(w.holdings||[]).forEach(function(x){if(nos&&x.mint==='So11111111111111111111111111111111111111112')return;var r=el('tr');var c0=el('td',undefined,'l');c0.appendChild(el('b',x.symbol||short(x.mint)));c0.appendChild(el('div',short(x.mint),'note mono'));r.appendChild(c0);
  r.appendChild(el('td',nz(x.amount)?'–':(x.amount>=1e6?(x.amount/1e6).toFixed(2)+'M':x.amount.toLocaleString('en-US',{maximumFractionDigits:4}))));r.appendChild(el('td',usd(x.paper_usd)));
  r.appendChild(el('td',usd(x.reserve_usd)));r.appendChild(el('td',usd(x.pocket_usd)));var lt=el('td',pct(x.loss_pct));if(!nz(x.loss_pct))lt.className=x.loss_pct>50?'hi':(x.loss_pct>10?'mid':'');r.appendChild(lt);
  r.appendChild(el('td',pct(x.loss_1k_pct)));
  var tt=el('td',undefined,'l w');var wr=ROWBY[x.mint];if(wr){var wres=trustFor(wr);var mi=tmMini(wres);tt.appendChild(mi);tt.appendChild(tmChips(wres,2));var en=estNote(wres,wr);if(en){mi.title=en;ESTN[x.mint]=en;}
   var wf=(x.flags||'').split(' | ').filter(function(f){return f&&/^(SUSPECT TOP POOL|CIRCULAR TVL|THIN POOL|UNUSUAL SYMBOL|CONCENTRATED)$/.test(f)&&('|'+(wr.flags||'').split(' | ').join('|')+'|').indexOf('|'+f+'|')<0;});
   if(wf.length)tt.appendChild(el('small','Status flags are from the wallet check ('+dubai(w.generated||'').split(',')[0]+'); the score uses the daily snapshot ('+dubai(meta.generated).split(',')[0]+').','note'));}
  else{tt.appendChild(tmMini({scored:false}));tt.appendChild(el('small','not in the daily snapshot','note'));}r.appendChild(tt);
  var st=el('td',undefined,'l w');st.appendChild(el('span',x.status,'note'));if(x.flags){st.appendChild(el('br'));flagsCell(st,x.flags);}r.appendChild(st);tb.appendChild(r);});
 t.appendChild(tb);tw.appendChild(t);labelize(t);box.appendChild(tw);Object.keys(ESTN).forEach(function(m){box.appendChild(el('p',ESTN[m],'note tmest'));});box.appendChild(tmLegend());
 if(w.not_priced_over_limit>0)box.appendChild(el('p','Only native SOL and the largest balances were checked ('+fmtN(w.not_priced_over_limit)+' smaller balances were not checked), so the totals can only be higher.','note'));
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
async function rpc(url,method,params,sig){var o={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:method,params:params})};if(sig&&sig.signal)o.signal=sig.signal;var r=await fetch(url,o);
 var j=await r.json().catch(function(){return {error:{message:'HTTP '+r.status}};});if(j.error)throw new Error('RPC '+method+' refused ('+j.error.message+'); this RPC may not accept browser requests');return j.result;}
var LIVERUN=0;
function fmtN(n){return Number(n||0).toLocaleString('en-US');}
/* One wording for the counts, shared with the Blink: "1,114 held; 300 checked (SOL and largest first), 26 have a CoinGecko price; 814 not checked." */
function countLine(held,checked,withPrice,notChecked){return fmtN(held)+' held; '+fmtN(checked)+' checked (SOL and largest first), '+fmtN(withPrice)+' have a CoinGecko price; '+fmtN(notChecked)+' not checked';}
function progress(done,total,text){var w=$('wprog');if(!w)return;w.hidden=false;var f=$('wprogfill');f.style.width=(total>0?Math.round(100*done/total):0)+'%';w.setAttribute('aria-valuenow',done);w.setAttribute('aria-valuemax',total);$('wprogtext').textContent=text;}
function buildWallet(addr,mints,priced,done,toks,amounts,nacc,nempty,partial){var WS='So11111111111111111111111111111111111111112';var hs=[];var paper=0,pocket=0;var checkedSet={};done.forEach(function(m){checkedSet[m]=1;});var pricedSet={};priced.forEach(function(m){pricedSet[m]=1;});
  mints.forEach(function(m){var a=toks[m];var h={mint:m,symbol:'',amount:null,paper_usd:null,reserve_usd:null,pocket_usd:null,loss_pct:null,loss_1k_pct:null,status:'',flags:''};
   if(!pricedSet[m]){h.status='not checked (only SOL and the largest balances are checked)';hs.push(h);return;}
   if(!checkedSet[m]){h.status='still checking…';hs.push(h);return;}
   if(!a){h.status='not indexed by CoinGecko onchain: counted as $0';hs.push(h);return;}h.symbol=a.symbol;
   var dec=a.decimals,price=parseFloat(a.price_usd);if(dec===null||dec===undefined||!(price>0)){h.status='no price on CoinGecko: counted as $0';hs.push(h);return;}
   h.amount=Number(amounts[m])/Math.pow(10,dec);h.paper_usd=h.amount*price;var R=parseFloat(a.total_reserve_in_usd)||0;
   var ld=a.launchpad_details;if(ld&&ld.completed===false&&R<10000){h.status='bonding curve: pool maths not applicable, counted as $0';h.pocket_usd=0;h.loss_pct=100;}
   else{h.reserve_usd=R;h.pocket_usd=R>=1?R*h.paper_usd/(R+h.paper_usd):0;h.status=R>=1?'estimated':'no usable liquidity: counted as $0';
    if(R>=1&&a._tok){var cap=a._quo*R/a._tok;if(h.pocket_usd>cap){h.pocket_usd=cap;h.status='estimated; capped at the cash on the other side of its pools';}}
    h.loss_pct=h.paper_usd>0?100*(h.paper_usd-h.pocket_usd)/h.paper_usd:null;h.loss_1k_pct=R>=1?100*1000/(R+1000):null;}
   paper+=h.paper_usd||0;pocket+=h.pocket_usd||0;hs.push(h);});
  hs.sort(function(a,b){return (b.paper_usd||0)-(a.paper_usd||0);});var np=hs.filter(function(h){return h.paper_usd;}).length;
  return {owner:addr,live:true,partial:!!partial,generated:new Date().toISOString().slice(0,16).replace('T',' '),mints_held:mints.length,checked_count:done.length,not_priced_over_limit:Math.max(0,mints.length-priced.length),priced:np,unpriced:mints.length-np,token_accounts:nacc,empty_accounts:nempty,
   paper_usd:paper,pocket_usd:pocket,lost_usd:paper-pocket,sol_paper_usd:(hs.filter(function(h){return h.mint===WS;})[0]||{}).paper_usd||0,sol_pocket_usd:(hs.filter(function(h){return h.mint===WS;})[0]||{}).pocket_usd||0,kept_pct:paper>0?100*pocket/paper:null,holdings:hs.slice(0,60),holdings_hidden:Math.max(0,hs.length-60)};}
async function liveCheck(){var addr=$('waddr').value.trim(),key=$('wkey').value.trim(),url=$('wrpc').value.trim(),max=parseInt($('wmax').value,10)||300,st=$('wstatus');
 var run=++LIVERUN;var ac=(typeof AbortController!=='undefined')?new AbortController():null;LIVECTL=ac;
 if(PROXY){url=PROXY+'/rpc';key='';max=Math.min(max,PMAX);}
 if(!MINT_RE.test(addr)){st.textContent='That does not look like a Solana address.';return;}if(Object.prototype.hasOwnProperty.call(BURN,addr)){st.textContent='This is '+BURN[addr]+', a burn address. Tokens sent here cannot be moved by anyone, so a paper or pocket value is not meaningful. Nothing was checked.';return;}if(!PROXY&&!/^https:\/\//.test(url)){st.textContent='Paste an RPC URL that starts with https:// and accepts browser requests (the public mainnet endpoint does not).';return;}
 if(!PROXY&&!key){st.textContent='Paste your own free CoinGecko Demo API key (CoinGecko requires a key for onchain token data).';return;}
 var sig=ac?{signal:ac.signal}:{};
 $('wgo').disabled=true;var cb=$('wcancel');if(cb)cb.disabled=false;
 try{st.textContent='Reading balances from Solana RPC…';progress(0,1,'Reading balances from Solana RPC…');
  var lam=(await rpc(url,'getBalance',[addr],sig)).value;var amounts={},nacc=0,nempty=0;
  var progs=['TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'];
  for(var p=0;p<progs.length;p++){var res=await rpc(url,'getTokenAccountsByOwner',[addr,{programId:progs[p]},{encoding:'base64'}],sig);
   res.value.forEach(function(a){var d=b64(a.account.data[0]);if(d.length<72)return;nacc++;var mint=b58(d.slice(0,32)),amt=u64(d,64);if(amt===0n){nempty++;return;}amounts[mint]=(amounts[mint]||0n)+amt;});}
  var WS='So11111111111111111111111111111111111111112';if(lam>0)amounts[WS]=(amounts[WS]||0n)+BigInt(lam);
  var rest=Object.keys(amounts).filter(function(m){return m!==WS;}).sort(function(a,b){return amounts[a]>amounts[b]?-1:(amounts[a]<amounts[b]?1:(a<b?-1:1));});
  var mints=(amounts[WS]?[WS]:[]).concat(rest);var priced=mints.slice(0,max);var toks={};var done=[];/* native SOL first, then the largest raw balances: account order is arbitrary and used to drop SOL and most of a big wallet's value */
  for(var i=0;i<priced.length;i+=30){var upto=Math.min(i+30,priced.length);
   progress(i,priced.length,'Pricing with CoinGecko: '+fmtN(i)+' of '+fmtN(priced.length)+' tokens checked (SOL and the largest balances first)');
   st.textContent='Pricing tokens with CoinGecko (SOL and the largest balances first)… '+fmtN(upto)+' of '+fmtN(priced.length);
   var cgPath='/onchain/networks/solana/tokens/multi/'+priced.slice(i,i+30).join(',')+'?include=top_pools&include_composition=true';
   var opts=PROXY?{headers:{'accept':'application/json'}}:{headers:{'x-cg-demo-api-key':key,'accept':'application/json'}};if(ac)opts.signal=ac.signal;
   var r=await fetch(PROXY?PROXY+'/cg'+cgPath:'https://api.coingecko.com/api/v3'+cgPath,opts);
   if(run!==LIVERUN)return;
   if(!r.ok)throw new Error('CoinGecko answered HTTP '+r.status+(r.status===401?' (check your Demo key)':''));var j=await r.json();var pl={};(j.included||[]).forEach(function(p){pl[p.id]=p;});
   (j.data||[]).forEach(function(t){var a=t.attributes;a._cap=null;try{var pid=t.relationships.top_pools.data[0].id,p=pl[pid];if(p){var isb=p.relationships.base_token.data.id==='solana_'+a.address;
    var tk=parseFloat(isb?p.attributes.base_token_liquidity_usd:p.attributes.quote_token_liquidity_usd),qu=parseFloat(isb?p.attributes.quote_token_liquidity_usd:p.attributes.base_token_liquidity_usd);
    if(tk>=1&&qu>=0)a._tok=tk,a._quo=qu;}}catch(e){}toks[a.address]=a;});
   done=done.concat(priced.slice(i,upto));
   progress(upto,priced.length,'Pricing with CoinGecko: '+fmtN(upto)+' of '+fmtN(priced.length)+' tokens checked');
   if(upto<priced.length){renderWallet(buildWallet(addr,mints,priced,done,toks,amounts,nacc,nempty,true),wout);await sleep(2200);}
   if(run!==LIVERUN)return;}
  key='';var w=buildWallet(addr,mints,priced,done,toks,amounts,nacc,nempty,false);
  Array.prototype.forEach.call(wtabs.children,function(b){b.className='';});renderWallet(w,wout);history.replaceState(null,'','#wallet='+addr);
  progress(priced.length,priced.length,'Done: '+countLine(w.mints_held,w.checked_count,w.priced,w.not_priced_over_limit)+'.');st.textContent='Done. Nothing was signed or stored.';
 }catch(e){if(run!==LIVERUN)return;
  if(e&&e.name==='AbortError'){st.textContent='Cancelled. Anything shown below is partial.';progress(0,1,'Cancelled.');}
  else st.textContent='Could not finish: '+e.message+'. Public RPCs sometimes rate-limit; try again or use another RPC URL.';
 }finally{if(run===LIVERUN){$('wgo').disabled=false;if(cb)cb.disabled=true;}}}
var LIVECTL=null;
$('wgo').addEventListener('click',liveCheck);
['waddr','wkey','wrpc','wmax'].forEach(function(id){var e=$(id);if(e)e.addEventListener('keydown',function(ev){if(ev.key==='Enter'){ev.preventDefault();if(!$('wgo').disabled)liveCheck();}});});
(function(){var c=$('wcancel');if(c)c.addEventListener('click',function(){LIVERUN++;if(LIVECTL)LIVECTL.abort();c.disabled=true;$('wgo').disabled=false;$('wstatus').textContent='Cancelled. Anything shown below is partial.';progress(0,1,'Cancelled.');});})();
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
/* best pair tab */
(function(){
 var tab=$('tabpairs');
 if(!PAIRS||!PAIRS.tokens||!PAIRS.tokens.length){tab.style.display='none';return;}
 var FRESH=(typeof pmFresh==='function')?pmFresh(PAIRS.generated,Date.now(),PAIRS.stale_hours||48,PAIRS.hide_days||7):'fresh';
 if(meta.mode!=='live')FRESH='fresh';   /* demo and test pages replay recorded data and say so in their banner */
 if(FRESH==='hidden'){tab.style.display='none';return;}
 if(FRESH==='stale')tab.firstChild.textContent='Best pair (old data)';
 var T=PAIRS.tokens,SZ=PAIRS.default_size||10000,PRESETS=[1000,10000,100000],FH=PAIRS.flag_help||{};
 var GROUPS=['USDC','USDT','SOL'];
 function money(v){return usd(v);}
 function sizeTxt(v){return v>=1e6?'$'+(v/1e6)+'M':v>=1000?'$'+(v/1000)+'k':'$'+v;}
 function bandOf(p){return p===null?{key:'na',label:'n/a'}:pmBand(p);}
 function sbar(pct){var b=bandOf(pct),d=el('div',undefined,'sbar b-'+b.key);d.setAttribute('role','img');d.setAttribute('aria-label',pct===null?'estimated loss unknown':'estimated loss '+pct.toFixed(2)+' percent, '+b.label);var f=el('i');f.style.width=(pct===null?0:Math.max(2,Math.min(pct,10)*10))+'%';d.appendChild(f);[10,30].forEach(function(x){var k=el('span',undefined,'tick');k.style.left=x+'%';d.appendChild(k);});return d;}
 function pc(v){return v===null||v===undefined?'n/a':(v<0.01?'<0.01':v<10?v.toFixed(2):v.toFixed(1))+'%';}
 function shareTxt(s){return s===null?'no 24h volume':s<0.01?'under 0.01%':s<10?s.toFixed(2)+'%':s.toFixed(0)+'%';}
 function feeLine(p){if(nz(p.fee_pct))return 'Pool fee unknown';var src=String(p.fee_src||'assumed');
  if(src.indexOf('from ')!==0)return 'Pool fee '+p.fee_pct+'% (assumed)';
  return 'Pool fee '+p.fee_pct+'% ('+(p.fee_kind==='adaptive'?'base fee, can be higher \u00b7 ':'')+'read '+src.replace(/^from /,'from ')+feeOlder(p)+')';}
 function feeOlder(p){if(!p.fee_older||!p.fee_at)return '';var d=new Date(String(p.fee_at)+'T00:00:00Z');if(isNaN(d))return '';
  return ' \u00b7 older reading: read on-chain on '+d.getUTCDate()+' '+MON[d.getUTCMonth()]+' '+d.getUTCFullYear();}
 function slipOf(p,size){return p.reliable===false?null:pmSlip(size,p.side,p.fee_pct);}
 function lossLine(pool,size){var box=el('div');if(pool.reliable===false){var ne=el('div',undefined,'sline');ne.appendChild(el('span','Loss not estimated','pill b-na'));ne.appendChild(document.createTextNode(' The other coin in this pool is priced by the pool itself.'));box.appendChild(ne);return box;}
  var s=slipOf(pool,size);if(s===null){box.appendChild(el('div','Not enough liquidity data to estimate.','sline'));return box;}
  var b=pmBand(s);var l=el('div',undefined,'sline b-'+b.key);l.appendChild(el('span','If sold into this one pool: ','klabel'));l.appendChild(document.createTextNode(sizeTxt(size)+' \u2192 about '+usd(size*s/100)+' lost ('));l.appendChild(el('span',pc(s),'spct'));l.appendChild(document.createTextNode(', '+pmFeeNote(pool).replace(/^[()]|\)$/g,'')+')'));l.appendChild(el('span',b.label,'sband'));box.appendChild(l);
  var unrel=(pool.flags||[]).indexOf('VOLUME FAR ABOVE POOL')>=0,turn=(pool.flags||[]).indexOf('HIGH TURNOVER')>=0;
  var sh=el('div',undefined,'sline');sh.appendChild(document.createTextNode(sizeTxt(size)+' = '+shareTxt(pmShare(size,pool.vol24))+' of this pool\u2019s 24h volume'));if(unrel){sh.appendChild(document.createTextNode(' '));sh.appendChild(el('span','volume looks unreliable','pill b-high'));}if(turn){sh.appendChild(document.createTextNode(' '));sh.appendChild(el('span','high turnover, typical of market-maker venues','pill b-na'));}box.appendChild(sh);return box;}
 function flagChip(f,host){var s=el('span',f,'pf'+(/SUSPECT|OUT OF LINE|FAR OFF|LOOKALIKE|UNKNOWN|VOLUME/.test(f)?' r':''));s.tabIndex=0;s.setAttribute('role','button');var h=FH[f]||'';s.title=h;
  function open(){var d=host.querySelector('.odetail');if(!d){d=el('div',undefined,'odetail');host.appendChild(d);}if(d.dataset.f===f&&d.style.display!=='none'){d.style.display='none';return;}d.dataset.f=f;d.textContent=h;d.style.display='block';}
  s.addEventListener('click',open);s.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();open();}});return s;}
 function poolRow(t,p,size,isBest){var d=el('div',undefined,'pool'+(isBest?' best':''));
  var c1=el('div');var nm=el('div',undefined,'nm');nm.appendChild(el('span',p.group==='Other'?p.partner:p.group,'qg '+p.group));nm.appendChild(vlink(gtPool(p.address),p.name||'pool'));nm.appendChild(el('small',(p.dex||'dex')+(p.concentrated?' \u00b7 concentrated liquidity':'')+(nz(p.age_days)?' \u00b7 '+(p.age_days<1?'under a day':Math.floor(p.age_days)+' d')+' old':'')));c1.appendChild(nm);d.appendChild(c1);
  var c2=el('div',undefined,'nums');c2.appendChild(el('span','Pool value '+money(p.tvl)));c2.appendChild(el('span','24h volume '+money(p.vol24)));
  c2.appendChild(el('span',p.reliable===false?'This token in the pool: not estimated (the other coin is priced by the pool itself)':'This token in the pool: '+(p.side===null?'unknown':money(p.side))+' ('+p.side_src+')'));
  c2.appendChild(el('span',feeLine(p)));
  c2.appendChild(el('span',nz(p.dev_pct)?'Price: not compared (small pool or no median)':'Price '+(p.dev_pct>=0?'+':'\u2212')+Math.abs(p.dev_pct).toFixed(2)+'% vs median'));d.appendChild(c2);
  var c3=el('div');c3.appendChild(sbar(slipOf(p,size)));c3.appendChild(lossLine(p,size));var fl=el('div',undefined,'pflags');if(isBest)fl.appendChild(el('span','\u2713 cheapest pool at '+sizeTxt(size),'pf bestchip'));if(!p.eligible)fl.appendChild(el('span','not counted for cheapest pool','pf'));(p.flags||[]).forEach(function(f){fl.appendChild(flagChip(f,c3));});if(fl.children.length)c3.appendChild(fl);d.appendChild(c3);return d;}
 function groupBest(pools,size){var out={};GROUPS.forEach(function(g){var ps=pools.filter(function(p){return p.group===g;});var b=pmBest(ps,size);if(b)out[g]={pool:b,pct:pmSlip(size,b.side,b.fee_pct)};});return out;}
 /* why the Best pair list is short, from what the run recorded: every candidate token is listed, skipped (no eligible pool, with its reason),
    not answered by CoinGecko, or not asked after the run stopped asking (call limit or repeated failures). Candidates are today's top tokens by
    24h volume without lookalikes, bonding curves, same-asset pools and repeated tickers (at most 20 + 12 backfill). */
 function shortListText(P){var T=P.target||20,tk=(P.tokens||[]).length,sk=(P.skipped||[]).length,nf=(P.not_fetched||[]).length,na=Math.min(nf,P.not_asked||0),fa=nf-na,parts=[];
  if(sk)parts.push(sk+' had no eligible pool ('+(P.skipped||[]).map(function(x){return (x.symbol||short(x.address))+': '+x.reason;}).join('; ')+')');
  if(fa)parts.push(fa+' got no answer from CoinGecko');
  if(na)parts.push(na+(na===1?' was':' were')+' not asked');
  var head=tk+' of '+T+' tokens this time. ',lst=parts.length?parts.length>1?parts.slice(0,-1).join(', ')+' and '+parts[parts.length-1]:parts[0]:'';
  if(P.stopped)return head+'The run stopped asking CoinGecko for pool lists ('+P.stopped+')'+(lst?': '+lst:'')+'.';
  var c=tk+sk+nf;return head+(c===tk?'Only '+c+' tokens qualified as candidates':'All '+c+' candidates were tried: '+[tk+' listed'].concat(parts).join(', ')+'; none were left to fill the list')+' (candidates are today\u2019s top tokens by 24h volume, without lookalikes, bonding curves, same-asset pools or repeated tickers).';}
 function reason(t,size,best,gb){if(!best)return 'No pool qualifies at this size: every pool is flagged or has no usable liquidity.';var o=Object.keys(gb).filter(function(g){return g!==best.group;}).sort(function(a,b){return gb[a].pct-gb[b].pct;});
  var s='The '+best.group+' pool on '+(best.dex||'its DEX')+' loses about '+pc(pmSlip(size,best.side,best.fee_pct))+'.';if(o.length){s+=' The cheapest '+o[0]+' pool loses about '+pc(gb[o[0]].pct)+'.';}return s;}
 /* fix 1 (11 Dec): like for like. Both figures are the price impact against a $100 sale, fees left out: the single pool from its own liquidity
    (pmImpact), the route from the Metis Swap API quote against the $100 quote from Jupiter's Metis Swap API (vs_small_pct). Negative values are shown as they are. */
 function spc(v){if(v===null||v===undefined)return 'n/a';var a=Math.abs(v);if(a<0.005)return '0.00%';return (v<0?'\u2212':'')+(a<10?a.toFixed(2):a.toFixed(1))+'%';}
 function routedLine(t,best,size){var l=el('div',undefined,'sline routed'),sp=pmImpact(size,best.side,PAIRS_REF),jx=t.jupiter,q=jx&&jx[String(size)];
  l.appendChild(document.createTextNode('Price impact vs a $'+PAIRS_REF+' sale, fees left out: best single pool '));l.appendChild(el('span',spc(sp),'spct b-'+pmBand(Math.max(0,sp||0)).key));l.appendChild(document.createTextNode(' \u00b7 Jupiter route '));
  if(jx&&jx.unusable)l.appendChild(document.createTextNode('no usable quote'));
  else if(q&&!nz(q.vs_small_pct)){l.appendChild(el('span',spc(q.vs_small_pct),'spct b-'+pmBand(Math.max(0,q.vs_small_pct)).key));
   var n=q.split_pools;if(typeof n==='number')l.appendChild(document.createTextNode(n>1?' (sold through '+n+' pools)':(q.route_pools>1?' (one pool, then a second hop)':' (one pool)')));
   if(pmRouted(sp,q.vs_small_pct,PAIRS.routed_gap_pct,PAIRS.routed_ratio,typeof n==='number'?n:0))l.appendChild(el('span','Jupiter splits the sale across pools, so the single-pool figure overstates what a trade through it pays.','why'));}
  else l.appendChild(document.createTextNode(size===1000||size===10000?'no quote':'not recorded at this size'));
  return l;}
 function tokenCard(t,size){var d=el('div',undefined,'ptok');var h=el('h3');h.appendChild(document.createTextNode(t.symbol||short(t.address)));h.appendChild(el('small',(t.name&&t.name!==t.symbol?t.name+' \u00b7 ':'')+short(t.address)+' \u00b7 24h volume '+money(t.volume_24h_usd)+(nz(t.price_usd)?' \u00b7 price '+(t.price_usd<0.01?t.price_usd.toPrecision(3):'$'+t.price_usd.toFixed(t.price_usd<10?4:2)).replace('$$','$'):'')));d.appendChild(h);
  if((t.same_ticker_hidden||[]).length){var tk=el('div',undefined,'ticknote');tk.appendChild(el('span','Same ticker, other mints: ','klabel'));tk.appendChild(document.createTextNode(t.same_ticker_hidden.length+(t.same_ticker_hidden.length>1?' others':' other')+' ('+t.same_ticker_hidden.map(function(x){return short(x.address);}).join(', ')+') not shown.'));tk.appendChild(document.createElement('br'));tk.appendChild(document.createTextNode('Shown: the one with the most money in its pool. Check the mint.'));d.appendChild(tk);}
  if(t.volume_warning){var vw=t.volume_warning,soft=vw.kind==='turnover';var wb=el('div',undefined,'warnbox'+(soft?' soft':''));var w1=el('div');w1.appendChild(el('span',soft?'High turnover':'\u26a0 Volume warning',soft?'pill b-na':'pill b-high'));w1.appendChild(document.createTextNode(' 24h volume '+money(vw.volume)+' on a '+money(vw.pool_value)+' pool ('));w1.appendChild(el('span',(vw.ratio>=1000?'over 1,000':Math.round(vw.ratio))+'\u00d7',soft?'hl':'hl b-high'));w1.appendChild(document.createTextNode(')'));wb.appendChild(w1);wb.appendChild(el('div',soft?'High turnover, typical of market-maker venues'+(vw.dex?' (this pool is on '+vw.dex+')':'')+'. Not by itself a sign of wash trading.':'Possible wash trading. Treat the volume figure as unreliable.'));d.appendChild(wb);}
  var best=pmBest(t.pools,size),gb=groupBest(t.pools,size);var pb=el('div',undefined,'pbest');
  if(best){var b=pmBand(pmSlip(size,best.side,best.fee_pct));var h1=el('div');h1.appendChild(el('b','If sold into this one pool at '+sizeTxt(size)+': '));h1.appendChild(document.createTextNode('cheapest is '+best.group+' on '+(best.dex||'?')));pb.appendChild(h1);var h2=el('div');h2.appendChild(document.createTextNode('About '));h2.appendChild(el('span',pc(pmSlip(size,best.side,best.fee_pct)),'spct b-'+b.key));h2.appendChild(document.createTextNode(' lost '+pmFeeNote(best)+' '));h2.appendChild(el('span',b.label,'sband b-'+b.key));pb.appendChild(h2);pb.appendChild(routedLine(t,best,size));}else pb.appendChild(el('b','No eligible pool at this size'));d.appendChild(pb);
  /* comparison line under the headline, one short line: the cheapest pool for each OTHER paired coin, or why no pool qualifies */
  var gr=el('div',undefined,'sline cmp');
  if(!best){gr.appendChild(document.createTextNode('No pool qualifies at this size: every pool is flagged or has no usable liquidity.'));d.appendChild(gr);}
  else{var oth=Object.keys(gb).filter(function(g){return g!==best.group;}).sort(function(a,b){return gb[a].pct-gb[b].pct;});
   if(oth.length){oth.forEach(function(g,i){if(i)gr.appendChild(document.createTextNode(' \u00b7 '));gr.appendChild(document.createTextNode('Cheapest '+g+' pool: about '));gr.appendChild(el('span',pc(gb[g].pct),'spct b-'+pmBand(gb[g].pct).key));});d.appendChild(gr);}}
  t.pools.forEach(function(p){d.appendChild(poolRow(t,p,size,p===best));});
  if(t.pools_hidden)d.appendChild(el('p','+'+t.pools_hidden+' smaller pools not shown.','note'));
  if(t.pools.length===1)d.appendChild(el('p','Only one pool was found for this token, so there is nothing to compare it with.','note'));
  /* Jupiter: its own box, apart from the pool estimates above. Three short lines: label, the comparison, the route. */
  var jx=t.jupiter;var jb=el('div',undefined,'jbox');var jt=el('b');jt.appendChild(document.createTextNode('Jupiter check \u00b7 Metis Swap API ('));jt.appendChild(link('https://jup.ag','Powered by Jupiter'));jt.appendChild(document.createTextNode(')'));jb.appendChild(jt);
  var q=jx&&jx[String(size)];
  if(jx&&jx.unusable){var u=el('div',undefined,'j1');u.appendChild(el('span','No usable quote','pill b-na'));u.appendChild(document.createTextNode(' The $'+PAIRS_REF+' test quote from Jupiter\u2019s Metis Swap API returned about $0.'));jb.appendChild(u);}
  else if(q&&!nz(q.vs_small_pct)){var dv=q.vs_small_pct;
   var l1=el('div',undefined,'j1');l1.appendChild(document.createTextNode('Sell '+sizeTxt(size)+' \u2192 about $'+Math.round(q.out_usd).toLocaleString('en-US')+' '+q.quote_asset+', '));
   l1.appendChild(el('b',pc(Math.abs(dv))+(dv>=0?' worse':' better')+' than a $'+PAIRS_REF+' trade'));jb.appendChild(l1);
   var route=(q.venues&&q.venues.length)?q.venues.join(', ')+(q.legs>q.venues.length?' and others':''):'not recorded';
   jb.appendChild(el('div','Route: '+route+' \u00b7 Metis Swap API \u00b7 '+dubaiShort(PAIRS.generated)+' \u00b7 nothing swapped','j2'));}
  else jb.appendChild(el('div',(size===1000||size===10000)?'No quote from Jupiter\u2019s Metis Swap API for this token and size.':'Quotes from Jupiter\u2019s Metis Swap API were recorded for $1k and $10k only.','j1'));
  d.appendChild(jb);
  return d;}
 var PAIRS_REF=PAIRS.jupiter_ref_usd||100;
 function sizebar(render){var sb=$('sizebar');sb.textContent='';sb.appendChild(el('b','Sell size'));var szl=el('span',sizeTxt(SZ),'sz');szl.setAttribute('aria-live','polite');sb.appendChild(szl);
  var btns=[];PRESETS.forEach(function(v){var b=el('button',sizeTxt(v));b.type='button';b.addEventListener('click',function(){set(v);});btns.push([v,b]);sb.appendChild(b);});
  var r=document.createElement('input');r.type='range';r.min='2';r.max='6';r.step='0.01';r.value=String(Math.log10(SZ));r.setAttribute('aria-label','Trade size in US dollars, $100 to $1M');r.addEventListener('input',function(){set(parseFloat(Math.pow(10,parseFloat(r.value)).toPrecision(2)),true);});sb.appendChild(r);
  function set(v,fromSlider){SZ=v;szl.textContent=sizeTxt(v);if(!fromSlider)r.value=String(Math.log10(v));btns.forEach(function(x){x[1].setAttribute('aria-pressed',x[0]===v?'true':'false');});render();history.replaceState(null,'','#pairs'+(v===10000?'':'-'+v));}
  sizeApply=function(v){SZ=v;szl.textContent=sizeTxt(v);r.value=String(Math.log10(v));btns.forEach(function(x){x[1].setAttribute('aria-pressed',x[0]===v?'true':'false');});render();};sizeApply(SZ);}
 var sizeApply=null;
 function renderAll(){var box=$('pairsbox');box.textContent='';var counts={},one=0;T.forEach(function(t){var b=pmBest(t.pools,SZ);if(b)counts[b.group]=(counts[b.group]||0)+1;if(t.pools.length===1)one++;box.appendChild(tokenCard(t,SZ));});
  $('pairsum').textContent='If sold into one pool at '+sizeTxt(SZ)+', the cheapest eligible pool is paired with: '+GROUPS.map(function(g){return g+' for '+(counts[g]||0);}).join(', ')+' of '+T.length+' tokens ('+one+' with only one pool). These are estimates.';}
 var sn=$('pairsnap');sn.appendChild(el('span','Snapshot: ','klabel'));sn.appendChild(document.createTextNode(dubai(PAIRS.generated)+' \u00b7 refreshed daily when the budget allows'));if(FRESH==='stale'){sn.appendChild(document.createElement('br'));sn.appendChild(el('span','\u23f1 Old data','pill b-moderate'));sn.appendChild(document.createTextNode(' Older than '+(PAIRS.stale_hours||48)+' hours; figures may no longer hold.'));}
 /* fix 2 (11 Dec): a run that came back with fewer tokens than it aims for says so */
 var PTARGET=PAIRS.target||20,PN=(PAIRS.tokens||[]).length;if(PN<PTARGET){sn.appendChild(document.createElement('br'));sn.appendChild(el('span','Short list: ','klabel'));sn.appendChild(document.createTextNode(shortListText(PAIRS)));}
 var kb=$('bandkey');kb.appendChild(el('b','Estimated loss selling the size above: '));[['low','Low: under 1%'],['moderate','Moderate: 1 to 3%'],['high','High: 3 to 10%'],['very-high','Very high: 10% or more']].forEach(function(b){var s=el('span');var i=el('i');s.className='b-'+b[0];s.appendChild(i);s.appendChild(document.createTextNode(b[1]));kb.appendChild(s);});
 var ool=[];T.forEach(function(t){(t.pools||[]).forEach(function(p){if((p.flags||[]).indexOf('OUT OF LINE')>=0)ool.push([t,p]);});});
 var ob=$('pairool');if(ool.length){var bx=el('div',undefined,'oolbox');bx.appendChild(el('b','Price out of line (more than '+PAIRS.out_of_line_pct+'% from the liquidity-weighted median of the token\u2019s pools)'));ool.forEach(function(x){var p=x[1];var l=el('div');var fl=(p.flags||[]).filter(function(f){return /SUSPECT|UNKNOWN|LOOKALIKE|NEW/.test(f);});l.appendChild(document.createTextNode(x[0].symbol+': '+(p.name||'pool')+' on '+(p.dex||'?')+' is priced '+Math.abs(p.dev_pct).toFixed(2)+'% '+(p.dev_pct<0?'below':'above')+' the median'+(fl.length?' ('+fl.join(', ').toLowerCase()+')':'')+'. '));l.appendChild(vlink(gtPool(p.address),'Check the pool'));bx.appendChild(l);});ob.appendChild(bx);}else ob.appendChild(el('p','No pool in this run is priced more than '+PAIRS.out_of_line_pct+'% from its token\u2019s median.','note'));
 var pm=$('pairmeth');pm.textContent='';var hd=el('details',undefined,'how');hd.appendChild(el('summary','How we worked this out'));
  var ul=el('ul');
  ['Each figure is the estimated loss if you sold the chosen size into that one pool: the price move your sale causes, plus the pool\u2019s fee.',
   'This token in the pool = half the pool\u2019s value, or the reported amount when the split was checked (the smaller is used).',
   'Pool fee = read on-chain from the pool\u2019s own account on Solana (Orca, Raydium and Meteora DLMM pools), else the fee shown in the pool\u2019s name, else assumed to be '+(PAIRS.default_fee_pct||0.25)+'%. \u201c(fee included)\u201d = read; \u201c(incl. an assumed '+(PAIRS.default_fee_pct||0.25)+'% fee)\u201d = assumed. \u201cBase fee, can be higher\u201d = the pool\u2019s fee moves with the market, so a trade can pay more.',
   'Network fees and MEV are ignored; concentrated-liquidity pools can differ.',
   'Jupiter check: a quote from Jupiter\u2019s Metis Swap API, compared with the $100 quote from the same API. Nothing is swapped. The line under each headline sets the best single pool next to the Metis Swap API route, both as price impact against a $100 sale with fees left out, so the two are like for like. A route that sells through several pools at once can be far below any single pool.',
   'High turnover, typical of market-maker venues (HumidiFi, SolFi, ZeroFi, Tessera V, GoonFi and similar): one market maker re-quotes its own inventory all day, so volume far above the pool is normal there. Other venues with the same pattern keep the wash-trading warning.',
   'Cheapest pool = lowest estimated loss among pools paired with USDC, USDT or SOL that have no blocking flag and are within 10% of the median price.',
   'A flag is a reason to look closer, not proof of anything. Estimates only. Educational, not investment advice.',
   (PAIRS.skipped&&PAIRS.skipped.length?PAIRS.skipped.length+' token'+(PAIRS.skipped.length>1?'s':'')+' by volume were left out because none of their pools qualify ('+PAIRS.skipped.map(function(x){return x.symbol;}).join(', ')+'); the next tokens by volume took their place.':'Every token shown has at least one pool that qualifies.'),
   'Data: CoinGecko / GeckoTerminal (pools), Orca, Raydium and Meteora DLMM pool accounts read on-chain via Solana RPC (pool fees), Jupiter (quotes, Powered by Jupiter), read '+dubai(PAIRS.generated)+'.'].forEach(function(x){ul.appendChild(el('li',x));});
  hd.appendChild(ul);pm.appendChild(hd);
 sizebar(renderAll);
 window.__pairsSize=function(v){if(sizeApply)sizeApply(v);};
})();
/* tabs */
(function(){var tm=$('tabmain'),tp=$('tabpairs');
 function setTab(t){document.body.classList.toggle('tabpairs',t==='pairs');tm.setAttribute('aria-selected',t==='main'?'true':'false');tp.setAttribute('aria-selected',t==='pairs'?'true':'false');}
 function fromHash(){var m=location.hash.replace(/^#/,'').match(/^pairs(?:-(\d+))?$/);if(m&&tp.style.display!=='none'){setTab('pairs');if(m[1]&&window.__pairsSize)window.__pairsSize(Math.min(1e6,Math.max(100,+m[1])));}else if(!/^pairs/.test(location.hash.replace(/^#/,'')))setTab('main');}
 tm.addEventListener('click',function(){history.replaceState(null,'',location.pathname+location.search);setTab('main');window.scrollTo(0,0);});
 tp.addEventListener('click',function(){history.replaceState(null,'',location.pathname+location.search+'#pairs');setTab('pairs');window.scrollTo(0,0);});
 window.addEventListener('hashchange',fromHash);fromHash();})();
window.addEventListener('hashchange',route);route();
})();
</script></body></html>"""
