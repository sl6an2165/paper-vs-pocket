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
/* Paper vs Pocket design system: see DESIGN.md. Dark only; one accent (violet); band colours mean concern level and nothing else. */
:root{color-scheme:dark;
--bg:#0a0b0f;--s1:#111319;--s2:#161922;--s3:#1d212b;--line:#232733;--line2:#323847;--data:#e3e6ee;--paper:#8f96a6;
--ink:#eceef3;--ink2:#b6bcc9;--mut:#8f96a6;
--acc:#a78bfa;--acc2:#c4b5fd;--accbg:rgba(167,139,250,.12);--accline:rgba(167,139,250,.38);--acc-ink:#0a0b0f;
--c-low:#4ade80;--c-mid:#facc15;--c-high:#fb923c;--c-vhigh:#f87171;--c-na:#cbd5e1;
--c-lowbg:rgba(74,222,128,.11);--c-midbg:rgba(250,204,21,.11);--c-highbg:rgba(251,146,60,.12);--c-vhighbg:rgba(248,113,113,.12);--c-nabg:rgba(203,213,225,.08);
--ink-r:#fca5a5;--t-low:#86efac;--t-mid:#fde047;--t-high:#fdba74;--t-vhigh:#fca5a5;--t-na:#e2e8f0;--ink-o:#fdba74;--ink-a:#fde047;--ink-g:#86efac;
--link:var(--acc);--bad:var(--c-vhigh);--warn:var(--c-high);
--sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"Segoe UI Variable Text","Segoe UI",Inter,Roboto,"Helvetica Neue",Arial,sans-serif;
--mono:ui-monospace,"SF Mono",SFMono-Regular,"JetBrains Mono","Cascadia Mono",Menlo,Consolas,monospace;
--r-sm:6px;--r:10px;--r-lg:14px;--r-xl:20px;
--hl:inset 0 1px 0 rgba(255,255,255,.04);--float:0 24px 48px -12px rgba(0,0,0,.65),0 0 0 1px var(--line2);
--ease:cubic-bezier(.2,.8,.2,1);--t1:160ms;--t2:200ms;--t3:240ms}
*{box-sizing:border-box}
html{background:var(--bg);scroll-behavior:smooth;scroll-padding-top:72px;-webkit-text-size-adjust:100%}
body{margin:0;font:15px/1.55 var(--sans);color:var(--ink);background:var(--bg);-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;text-rendering:optimizeLegibility;overflow-x:hidden}
body:before{content:"";position:absolute;inset:0 0 auto 0;height:720px;pointer-events:none;z-index:0;background:radial-gradient(900px 420px at 78% -120px,rgba(148,163,184,.10),transparent 70%),radial-gradient(700px 360px at 8% -160px,rgba(148,163,184,.06),transparent 70%)}
body>*{position:relative;z-index:1}
::selection{background:rgba(167,139,250,.35)}
a{color:var(--acc);text-decoration:none;transition:color var(--t1) var(--ease)}
a:hover{color:var(--acc2);text-decoration:underline;text-underline-offset:3px;text-decoration-thickness:1px}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px;border-radius:4px}
b,strong{font-weight:620}
code{font:12.5px var(--mono);background:var(--s2);border:1px solid var(--line);border-radius:5px;padding:1px 5px;overflow-wrap:anywhere;word-break:break-word}
.wrapw{max-width:1200px;margin:0 auto;padding:0 24px}
main.wrapw{padding-bottom:40px}
.mono,.case .mint{font:12px/1.5 var(--mono);color:var(--mut);word-break:break-all;letter-spacing:-.01em}
small{color:var(--mut)}
h1,h2,h3{color:var(--ink);text-wrap:balance}
/* numbers line up everywhere */
table,.pvp b,.stat b,.big,.tmscore b,.hg-num,.hstat b,.sizebar .sz,.spct,.kv,.gapline b,.nums,.tmini,.hl{font-variant-numeric:tabular-nums}

/* top bar */
header.nav{position:sticky;top:0;z-index:20;background:rgba(10,11,15,.78);backdrop-filter:saturate(1.4) blur(14px);-webkit-backdrop-filter:saturate(1.4) blur(14px);border-bottom:1px solid var(--line)}
.navin{display:flex;align-items:center;gap:16px;height:56px}
.brand{display:inline-flex;align-items:center;gap:9px;color:var(--ink);font-weight:650;font-size:15px;letter-spacing:-.01em;white-space:nowrap}
.brand:hover{color:var(--ink);text-decoration:none}
.brand svg{flex:0 0 auto}
nav.jump{display:flex;gap:2px;flex:1;min-width:0;overflow-x:auto;scrollbar-width:none}
nav.jump::-webkit-scrollbar{display:none}
nav.jump a{color:var(--ink2);font-size:13.5px;padding:6px 10px;border-radius:8px;white-space:nowrap;transition:color var(--t1) var(--ease),background var(--t1) var(--ease)}
nav.jump a:hover{color:var(--ink);background:var(--s2);text-decoration:none}
a.navcta{flex:0 0 auto;font-size:13px;font-weight:600;color:var(--ink);border:1px solid var(--line2);background:var(--s1);padding:6px 12px;border-radius:8px;white-space:nowrap}
a.navcta:hover{border-color:var(--accline);color:var(--ink);text-decoration:none;background:var(--s2)}
.tabs{display:inline-flex;gap:2px;padding:3px;background:var(--s1);border:1px solid var(--line);border-radius:10px;flex:0 0 auto}
.tabs button{font:inherit;font-size:13px;font-weight:600;color:var(--ink2);background:transparent;border:0;padding:5px 12px;border-radius:7px;cursor:pointer;min-height:0;transition:color var(--t1) var(--ease),background var(--t1) var(--ease);white-space:nowrap}
.tabs button:hover{color:var(--ink);background:var(--s2)}.tabs button[aria-selected=true]:hover{background:var(--s3)}
.tabs button[aria-selected=true]{background:var(--s3);color:var(--ink);box-shadow:var(--hl),0 0 0 1px var(--line2)}
.tabs .newb{font-size:11px;letter-spacing:.04em;font-weight:700;color:var(--acc);background:var(--accbg);border-radius:5px;padding:1px 5px;margin-left:6px;vertical-align:1px}

/* hero */
.hero{padding:56px 0 28px}
.heroin{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.08fr);gap:40px;align-items:center}
.eyebrow{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 14px;font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--mut)}
.eyebrow .dot{width:6px;height:6px;border-radius:50%;background:var(--data);box-shadow:0 0 0 4px rgba(227,230,238,.10)}
.hero h1{margin:0;font-size:clamp(34px,4.6vw,56px);line-height:1.02;letter-spacing:-.035em;font-weight:680}
.hero h1 .dim{color:var(--mut)}
.hero p.lead{margin:16px 0 22px;font-size:17px;line-height:1.55;color:var(--ink2);max-width:520px}
.meta{display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:12.5px;color:var(--mut)}
.badge{display:inline-flex;align-items:center;gap:7px;background:var(--s1);color:var(--ink);border:1px solid var(--line2);border-radius:999px;padding:4px 11px 4px 5px;font-size:12.5px;font-weight:600}
.badge:hover{text-decoration:none;color:var(--ink);border-color:var(--accline)}
.badge i{display:inline-block;width:16px;height:16px;border-radius:50%;background:#8dc63f;box-shadow:inset -4px -3px 0 #4f8a1e}
.updated,#snap{display:inline-flex;align-items:center;border:1px solid var(--line);border-radius:999px;padding:4px 10px;background:rgba(17,19,25,.6)}
#snap:empty,.updated:empty{display:none}
.herocta{display:flex;flex-wrap:wrap;gap:10px;margin:22px 0 0}
/* gap card */
.gapcard{position:relative;background:linear-gradient(180deg,rgba(29,33,43,.92),rgba(17,19,25,.92));border:1px solid var(--line2);border-radius:var(--r-xl);padding:24px;box-shadow:var(--hl),0 30px 60px -30px rgba(0,0,0,.8),0 0 0 1px rgba(255,255,255,.03)}
.gapcard:empty{min-height:340px}
.hg-top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;margin-bottom:18px}
.hg-k{font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);margin:0 0 4px}
.hg-name{font-size:15px;font-weight:620;color:var(--ink);margin:0}
.hg-name small{display:block;font:12px var(--mono);color:var(--mut);margin-top:2px;font-weight:400}
.hg-rows{display:grid;gap:14px}
.hg-row{display:grid;grid-template-columns:128px minmax(0,1fr);gap:4px 16px;align-items:end}
.hg-row .lbl{font-size:12.5px;color:var(--ink2);padding-bottom:6px}
.hg-row .lbl b{display:block;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);font-weight:600}
.hg-num{font-size:clamp(30px,3.6vw,44px);line-height:1;font-weight:650;letter-spacing:-.035em;color:var(--ink)}
.hg-num a{color:inherit}.hg-num a:hover{color:var(--acc2);text-decoration:none}
.hg-gap{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:20px 0 14px}
.hg-gap>div{border:1px solid var(--line);background:rgba(10,11,15,.45);border-radius:var(--r-lg);padding:12px 14px}
.hg-gap b{display:block;font-size:24px;line-height:1.1;letter-spacing:-.03em;font-weight:650}
.hg-gap span{font-size:12.5px;color:var(--ink2)}
.hg-gap .hl{color:var(--bct);font-size:inherit}.hg-gap .sband{font-size:12px;color:var(--bct)}
.hero h1 .w-paper{color:var(--ink2)}.hero h1 .w-pocket{color:var(--ink)}
.hg-scale{font-size:12px;color:var(--mut);margin:8px 0 0}
.hg-foot{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;justify-content:space-between;font-size:12.5px;color:var(--mut);border-top:1px solid var(--line);padding-top:14px}
.hstats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:28px 0 0}
.hstat{display:block;border:1px solid var(--line);background:var(--s1);border-radius:var(--r-lg);padding:14px 16px;color:var(--ink);box-shadow:var(--hl);transition:border-color var(--t1) var(--ease),background var(--t1) var(--ease)}
a.hstat:hover{border-color:var(--line2);background:var(--s2);text-decoration:none;color:var(--ink)}
.hstat b{display:block;font-size:22px;letter-spacing:-.025em;font-weight:650;line-height:1.2}
.hstat span{font-size:12.5px;color:var(--ink2)}
body.tabpairs .hero{display:none}

/* context strip: disclaimer, mode banner, colour key */
.ctx{display:grid;gap:8px;margin:8px 0 0}
.disc{background:var(--s1);border:1px solid var(--line);border-radius:var(--r);padding:9px 14px;font-size:13px;color:var(--ink2);margin:0}
.disc b{color:var(--ink)}
details.disc.discmore{padding:9px 14px}
.testb{display:flex;gap:10px;align-items:flex-start;background:var(--c-midbg);border:1px solid rgba(250,204,21,.28);color:var(--ink-a);border-radius:var(--r);padding:9px 14px;font-size:13px;font-weight:550}
.testb:before{content:"\25B2";font-size:11px;line-height:20px}
#modebanner:empty{display:none}
.clegend{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;font-size:12.5px;color:var(--ink2);margin:0;padding:8px 12px;background:var(--s1);border:1px solid var(--line);border-radius:var(--r)}
.clegend b{margin-right:4px;color:var(--ink);font-weight:600}
.clegend>span:last-child{color:var(--mut)}

/* sections */
section.blk{background:var(--s1);border:1px solid var(--line);border-radius:var(--r-xl);padding:28px;margin:20px 0;box-shadow:var(--hl)}
section.blk>.eyebrow{margin:0 0 8px}
section.blk h2{margin:0 0 8px;font-size:22px;line-height:1.25;letter-spacing:-.02em;font-weight:640}
section.blk h3{font-size:15.5px;margin:18px 0 8px;letter-spacing:-.01em;font-weight:620}
p.sub{margin:0 0 18px;color:var(--ink2);max-width:760px;font-size:14.5px}
p.sub b{color:var(--ink)}
.note{font-size:13px;color:var(--mut);overflow-wrap:anywhere}
.note b{color:var(--ink2)}
.attr{font-size:12.5px;color:var(--mut);margin:12px 0 0}
p{margin:10px 0}
ul{padding-left:20px}
li{margin:3px 0}
li::marker{color:var(--mut)}

/* buttons, inputs */
button{font:inherit;font-size:13.5px;font-weight:600;background:var(--acc);color:var(--acc-ink);border:1px solid transparent;border-radius:var(--r);padding:8px 15px;cursor:pointer;min-height:36px;transition:background var(--t1) var(--ease),border-color var(--t1) var(--ease),color var(--t1) var(--ease),transform var(--t2) var(--ease)}
button:hover{background:var(--acc2)}
button:active{transform:translateY(1px)}
button.ghost{background:var(--s2);color:var(--ink);border-color:var(--line2)}
button.ghost:hover{background:var(--s3);border-color:#3d4456}
button:disabled,button:disabled:hover{opacity:1;background:var(--s3);color:var(--ink2);border-color:var(--line2);cursor:progress;transform:none}
.cta{display:inline-flex;align-items:center;gap:6px;background:var(--acc);color:var(--acc-ink)!important;border:1px solid transparent;border-radius:var(--r);padding:9px 16px;font-size:14px;font-weight:620;margin:4px 8px 4px 0;transition:background var(--t1) var(--ease)}
.cta:hover{text-decoration:none;background:var(--acc2)}
.cta.alt{background:var(--s2);color:var(--ink)!important;border-color:var(--line2)}
.cta.alt:hover{background:var(--s3)}
input[type=text],input[type=number],input[type=password]{font:inherit;font-size:14px;color:var(--ink);background:var(--bg);border:1px solid #6b7385;border-radius:var(--r);padding:8px 12px;min-height:38px;min-width:0;transition:border-color var(--t1) var(--ease),box-shadow var(--t1) var(--ease)}
input::placeholder,textarea::placeholder{color:var(--mut);opacity:1}
input[type=text]:focus,input[type=number]:focus,input[type=password]:focus{outline:2px solid var(--acc);outline-offset:1px;border-color:var(--acc);box-shadow:0 0 0 4px var(--accbg)}
input[type=checkbox]{accent-color:var(--acc);width:16px;height:16px;vertical-align:-3px;margin:0 6px 0 0}
input[type=range]{accent-color:var(--acc)}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 14px}
.controls label.note{display:inline-flex;align-items:center;gap:8px;color:var(--ink2)}
.toggle{display:inline-flex;align-items:center;gap:2px;font-size:13.5px;color:var(--ink2);margin:6px 0 12px;cursor:pointer}
.share{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px}
.copied{color:var(--ink-g);font-size:12.5px;word-break:break-all}
.urlbox{display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:var(--bg);border:1px solid var(--line);border-radius:var(--r);padding:8px 8px 8px 14px;margin:10px 0}
.urlbox code{flex:1;min-width:0;background:none;border:0;padding:0;color:var(--ink2);overflow-wrap:anywhere}
@media (max-width:480px){.urlbox{display:grid;grid-template-columns:minmax(0,1fr) auto;padding:10px 10px 10px 12px;gap:6px 10px}.urlbox .note{grid-column:1 / -1;margin:0}.urlbox code{font-size:12.5px;align-self:center;word-break:break-all}}

/* details / summary */
details{border:1px solid var(--line);border-radius:var(--r);padding:10px 14px;margin:10px 0;background:var(--s2)}
summary{cursor:pointer;font-weight:600;color:var(--ink);list-style:none;display:flex;align-items:center;gap:8px}
summary::-webkit-details-marker{display:none}
summary:before{content:"";flex:0 0 auto;width:7px;height:7px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:rotate(-45deg);transition:transform var(--t2) var(--ease);opacity:.7;margin:0 2px}
details[open]>summary:before{transform:rotate(45deg)}
details>*:not(summary){animation:reveal var(--t2) var(--ease)}
@keyframes reveal{from{opacity:0;transform:translateY(-3px)}to{opacity:1;transform:none}}
#faq details{background:transparent;border-width:0 0 1px;border-radius:0;padding:14px 0;margin:0}
#faq details:first-of-type{border-top:1px solid var(--line)}
#faq details p{color:var(--ink2);max-width:780px}
details.discmore summary{display:block}
details.discmore summary:before{display:none}
details.discmore .morelink{color:var(--acc);font-weight:600;margin-left:4px}
details.discmore[open] .morelink{display:none}
details.discmore div{margin-top:6px;color:var(--mut)}

/* case file */
.cases{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(330px,100%),1fr));gap:16px}
.case{position:relative;border:1px solid var(--line);background:var(--s2);border-radius:var(--r-lg);padding:20px;box-shadow:var(--hl);transition:border-color var(--t2) var(--ease)}
.case:hover{border-color:var(--line2)}
.case:before{content:"";position:absolute;left:20px;right:20px;top:-1px;height:1px;background:linear-gradient(90deg,transparent,rgba(248,113,113,.55),transparent)}
.case h3{margin:0 0 4px;font-size:16.5px;letter-spacing:-.015em}
.case>.note{margin:6px 0}
.pvp{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:14px 0}
.pvp>div{border-radius:var(--r);padding:11px 13px;border:1px solid var(--line);background:var(--bg)}
.pvp .paper{background:var(--bg)}
.pvp .pocket{background:var(--s2);border-color:var(--line2)}
.pvp small{display:block;color:var(--mut);font-size:12px;letter-spacing:.02em;margin-bottom:2px}
.pvp b{font-size:24px;letter-spacing:-.03em;font-weight:650;line-height:1.15}
.pvp .pocket b{color:var(--ink)}
.pvp a.v{color:inherit}.pvp a.v:hover{text-decoration:none;color:var(--ink)}
.pvp a.v:after,.vf:after{content:" \2197";font-size:11px;color:var(--mut);font-weight:500;vertical-align:4px}
.vf{font-size:12px}
.gapline{margin:10px 0;font-size:14.5px;color:var(--ink2)}
.gapline b{color:var(--ink);font-size:17px;letter-spacing:-.02em}
.case ul{margin:8px 0 10px;padding-left:18px;font-size:13.5px;color:var(--ink2)}
.range{font-size:12.5px;color:var(--ink2);background:var(--bg);border:1px solid var(--line);border-radius:var(--r);padding:8px 10px;margin:8px 0}
details.cdet{border:0;background:none;padding:0;margin:10px 0 0}
details.cdet>summary{font-size:13px;color:var(--acc);font-weight:600}
details.how{margin:8px 0 0;font-size:12.5px;color:var(--ink2);border:0;background:none;padding:0}
details.how>summary{color:var(--acc);font-weight:600;font-size:12.5px}
details.how p,details.how ul{margin:4px 0}
details.others{margin-top:12px;border:0;border-top:1px dashed var(--line2);border-radius:0;padding:10px 0 0;background:none}
details.others summary{color:var(--acc);font-weight:600;font-size:13px}
.othercard{border:1px solid var(--line);border-radius:var(--r);padding:10px 12px;margin-top:8px;background:var(--bg)}
.othersum{font-size:13px;margin-top:2px;color:var(--ink2)}
.rf{margin:10px 0 4px;padding:10px 12px;background:var(--c-vhighbg);border:1px solid rgba(248,113,113,.25);border-radius:var(--r);font-size:13px;color:var(--ink2)}
.rf b{display:block;font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--ink-r);margin-bottom:4px}
.rf ul{margin:0;padding-left:18px}.rf .ok{color:var(--ink2)}
.onote{font-size:12.5px;color:var(--mut);margin:12px 0 6px}
.onote b{color:var(--ink2)}
#reportnote{border:1px dashed var(--line2);border-radius:var(--r);padding:10px 14px;margin:16px 0 8px}

/* tour + stats */
.tour{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;margin-top:4px}
.tour a{display:block;background:var(--s2);border:1px solid var(--line);border-radius:var(--r-lg);padding:16px;color:var(--ink);box-shadow:var(--hl);transition:border-color var(--t1) var(--ease),transform var(--t2) var(--ease),background var(--t1) var(--ease)}
.tour a:hover{border-color:var(--accline);text-decoration:none;color:var(--ink);transform:translateY(-1px);background:var(--s3)}
.tour b{display:block;font-size:14.5px;margin:6px 0 4px;letter-spacing:-.01em}.tour span{color:var(--ink2);font-size:13px}
.tour em{font-style:normal;color:var(--acc);font-weight:650;font-size:12px;letter-spacing:.1em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.stat{border:1px solid var(--line);border-radius:var(--r-lg);padding:16px;background:var(--s2);box-shadow:var(--hl)}
.stat b{display:block;font-size:26px;line-height:1.15;letter-spacing:-.03em;font-weight:650;margin-bottom:4px}
.stat span{color:var(--ink2);font-size:12.5px;line-height:1.45;display:block}

/* tables */
.tablew{overflow:auto;border:1px solid var(--line);border-radius:var(--r-lg);max-height:680px;background:var(--s1);scrollbar-color:var(--line2) transparent}
table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px}
th,td{padding:11px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap;vertical-align:top}
tbody tr:last-child td{border-bottom:0}
td.w,th.w{white-space:normal;min-width:140px}
th{position:sticky;top:0;z-index:2;background:var(--s2);cursor:pointer;user-select:none;font-weight:600;font-size:12px;color:var(--mut);letter-spacing:.01em;box-shadow:inset 0 -1px 0 var(--line);border-bottom:0;transition:color var(--t1) var(--ease)}
th:hover{color:var(--ink)}
td.l,th.l{text-align:left}
td{color:var(--ink2)}
td b{color:var(--ink)}
td small{display:block;color:var(--mut);font-size:12px;white-space:normal;margin-top:1px}
tr.clickable{cursor:pointer}
tr.clickable td{transition:background var(--t1) var(--ease)}
tr.clickable:hover td,tr.clickable:focus-within td{background:var(--s2)}
td.hi{background:var(--c-vhighbg);color:var(--ink-r);font-weight:600}
td.mid{background:var(--c-highbg);color:var(--ink-o);font-weight:600}
td a{color:var(--ink2)}td a:hover{color:var(--acc2)}
tr.emptyrow td{text-align:center;padding:40px 16px;white-space:normal}
.empty{display:grid;justify-items:center;gap:6px;color:var(--ink2);font-size:14px}
.empty b{color:var(--ink);font-size:15px}
.empty .eico{width:36px;height:36px;border-radius:50%;border:1px dashed var(--line2);display:grid;place-items:center;color:var(--mut);font-size:16px;margin-bottom:4px}
.flag{display:inline-block;background:var(--c-nabg);color:var(--ink2);border:1px solid var(--line2);border-radius:var(--r-sm);padding:1px 7px;margin:1px;font-size:12px;font-weight:600;letter-spacing:.02em;white-space:nowrap}
.flag.r{background:var(--c-vhighbg);color:var(--ink-r);border-color:rgba(248,113,113,.32)}
.flag.u{background:var(--c-highbg);color:var(--ink-o);border-color:rgba(251,146,60,.32)}
.flag[role=button]{cursor:help}
.flag[role=button]:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
.chiprow{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px;justify-content:flex-end}
details.rowflags{margin:6px 0 0;padding:0;border:0;background:none}
details.rowflags>summary{font-size:12px;color:var(--acc);font-weight:600;gap:6px}
details.rowflags>summary:before{width:5px;height:5px}
details.rowflags .fl{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
details.lkl{margin:3px 0 0;padding:0;border:0;background:none}
details.lkl>summary{font-size:12px;color:var(--acc);font-weight:600;gap:6px}
details.lkl>summary:before{width:5px;height:5px}
details.lkl .lkletters{font-size:12px;color:var(--ink2);margin-top:3px;max-width:260px;white-space:normal;overflow-wrap:anywhere}
.lklvl{color:var(--ink-r);font-size:12px}
#lktbl td,#lktbl th{padding-left:8px;padding-right:8px}
#tbl td,#tbl th{padding-left:9px;padding-right:9px}
#lktbl td.l.w{max-width:220px;white-space:normal}
#count{margin-left:auto;font-size:12.5px}
.flagtip{position:absolute;z-index:60;max-width:min(320px,calc(100vw - 16px));background:var(--s3);color:var(--ink);border:1px solid var(--line2);border-radius:var(--r);padding:10px 12px;font-size:13px;line-height:1.45;box-shadow:var(--float);animation:pop var(--t2) var(--ease)}
.flagtip b{color:var(--ink)}
@keyframes pop{from{opacity:0;transform:translateY(-4px) scale(.98)}to{opacity:1;transform:none}}

/* wallet */
#wtabs{margin:0 0 6px}
#wtabs button{background:transparent;color:var(--ink2)}
#wtabs button:hover{background:var(--s2);color:var(--ink)}
#wtabs button.on,#wtabs button.on:hover{background:var(--s3);color:var(--ink);box-shadow:var(--hl),0 0 0 1px var(--line2)}
.walletsum{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:12px 0}
.walletsum>div{border:1px solid var(--line);border-radius:var(--r-lg);padding:14px 16px;background:var(--s2);box-shadow:var(--hl)}
.walletsum>div:nth-child(2){border-color:var(--line2);background:var(--s2)}
.walletsum>div:nth-child(2) .big{color:var(--ink)}
.walletsum>div:nth-child(3) .big{color:var(--ink-r)}
.walletsum span,.walletsum small{color:var(--ink2);font-size:12.5px}
.big{font-size:28px;font-weight:650;letter-spacing:-.035em;line-height:1.15;display:block}
.kept{height:8px;border-radius:999px;background:repeating-linear-gradient(135deg,rgba(248,113,113,.22) 0 5px,rgba(248,113,113,.10) 5px 10px);overflow:hidden;margin:8px 0 14px}
.kept i{display:block;height:100%;background:var(--data);border-radius:999px}
#wout>div>.mono{color:var(--ink2)}
#wallet.busy #wout{display:none}
#wallet.st-error .wprog{display:none}
.wskel{display:none}
#wallet.busy .wskel{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:12px 0}
.wskel i,.wskel b{position:relative;overflow:hidden;display:block;height:76px;border-radius:var(--r-lg);background:var(--s2);border:1px solid var(--line)}
.wskel b{grid-column:1 / -1;height:220px}
.wskel i:after,.wskel b:after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.05),transparent);animation:shimmer 1.4s ease-in-out infinite}
#livebox{margin-top:20px;background:var(--bg);border-color:var(--line2);padding:14px 16px}
#livebox>summary{font-size:14.5px}
#livebox[open]>summary{margin-bottom:6px}
#livebox .controls{margin:12px 0 0}
#waddr{flex:2 1 260px!important;font-family:var(--mono);font-size:13px}
.wprog{display:flex;align-items:center;gap:12px;margin:12px 0 4px;flex-wrap:wrap}
.wprog[hidden]{display:none}
.wprogtrack{flex:1 1 200px;height:6px;background:var(--s3);border-radius:999px;overflow:hidden;position:relative}
.wprogfill{height:100%;width:0;background:var(--acc);border-radius:999px;transition:width var(--t3) var(--ease)}
#wallet.busy .wprogtrack:after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(196,181,253,.45),transparent);animation:shimmer 1.2s linear infinite}
.wprogtext{font-size:12.5px;color:var(--ink2)}
#wstatus:empty{display:none}
#wstatus{display:flex;gap:10px;align-items:flex-start;margin:12px 0 0;padding:10px 12px;border-radius:var(--r);border:1px solid var(--line);background:var(--s2);color:var(--ink2);font-size:13.5px}
#wstatus:before{flex:0 0 auto;width:18px;height:18px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:700;line-height:18px;text-align:center;content:"i";background:var(--c-nabg);color:var(--c-na)}
#wstatus[data-state=loading]:before{content:"";border:2px solid var(--line2);border-top-color:var(--acc);background:none;animation:spin .8s linear infinite;width:14px;height:14px;margin:2px}
#wstatus[data-state=error]{background:var(--c-vhighbg);border-color:rgba(248,113,113,.3);color:var(--ink-r)}
#wstatus[data-state=error]:before{content:"\2715";background:rgba(248,113,113,.2);color:var(--ink-r)}
#wstatus[data-state=warn]{background:var(--c-midbg);border-color:rgba(250,204,21,.28);color:var(--ink-a)}
#wstatus[data-state=warn]:before{content:"!";background:rgba(250,204,21,.2);color:var(--c-mid)}
#wstatus[data-state=ok]{background:var(--c-lowbg);border-color:rgba(74,222,128,.28);color:var(--ink-g)}
#wstatus[data-state=ok]:before{content:"\2713";background:rgba(74,222,128,.2);color:var(--c-low)}
#wstatus[data-state=burn]:before{content:"\25CB"}
.partialnote{background:var(--c-highbg);border:1px solid rgba(251,146,60,.3);color:var(--ink-o);border-radius:var(--r);padding:8px 12px;font-size:13px}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes shimmer{from{transform:translateX(-100%)}to{transform:translateX(100%)}}

/* blink */
#blink{background:radial-gradient(600px 220px at 100% 0,rgba(148,163,184,.07),transparent 70%),var(--s1)}

/* history charts */
.chart{width:100%;overflow:hidden;margin-top:8px}
.chart svg{display:block;background:var(--bg);border:1px solid var(--line);border-radius:var(--r-lg)}
.chart svg line{stroke:var(--line)}
.chart svg text{fill:var(--mut)}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12.5px;color:var(--ink2);margin:8px 0}
.legend i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
.honest{background:var(--s2);border:1px solid var(--line);border-left:3px solid var(--line2);border-radius:var(--r);padding:12px 14px;font-size:13.5px;margin:14px 0;color:var(--ink2)}
.honest b{color:var(--ink)}

/* drawer: side sheet */
#drawer{display:none;position:fixed;inset:0;z-index:40;background:rgba(5,6,9,.66);backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px);overflow:hidden;animation:fade var(--t2) var(--ease)}
#drawer .panel{position:absolute;top:0;right:0;bottom:0;width:min(680px,100%);overflow:auto;overscroll-behavior:contain;background:var(--s1);border-left:1px solid var(--line2);box-shadow:var(--float);padding:26px 28px 40px;animation:sheet var(--t3) var(--ease)}
#drawer .panel>button.ghost:first-child{position:sticky;top:0;z-index:3}
#drawer .panel h2{font-size:21px;letter-spacing:-.02em;margin:4px 0 4px;font-weight:640}
#drawer .panel h3{font-size:14px;margin:22px 0 8px;color:var(--ink2)}
#drawer svg{display:block;background:var(--bg);border:1px solid var(--line);border-radius:var(--r)}
#drawer svg path{stroke:var(--data)}
#drawer svg text{fill:var(--mut)}
@keyframes fade{from{opacity:0}to{opacity:1}}
@keyframes sheet{from{transform:translateX(24px);opacity:.4}to{transform:none;opacity:1}}
.kv{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:0;font-size:13.5px;border:1px solid var(--line);border-radius:var(--r);overflow:hidden;margin:14px 0}
.kv div{padding:8px 12px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.kv div:nth-child(odd){color:var(--mut);background:var(--s2)}
.kv div:nth-child(even){color:var(--ink);text-align:right}
.kv div:nth-last-child(-n+2){border-bottom:0}
.dmiss{display:grid;gap:10px;justify-items:start;padding:24px 0}
.dmiss .eico{width:40px;height:40px;border-radius:50%;display:grid;place-items:center;background:var(--c-nabg);color:var(--c-na);font-size:18px}

/* liquidity trust meter */
.tm{border:1px solid var(--line);border-radius:var(--r-lg);padding:14px;margin:12px 0;background:var(--bg)}
.tmhead{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px 12px}
.tmtitle{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);font-weight:650}
.tmscore{display:flex;align-items:baseline;gap:4px;flex-wrap:wrap}
.tmscore b{font-size:30px;line-height:1;letter-spacing:-.04em;font-weight:680;color:var(--bc,var(--ink))}
.tmscore small{color:var(--mut);font-size:12.5px;margin-right:6px}
.tmband{font-weight:650;font-size:12px;padding:2px 9px;border-radius:999px;color:var(--bc,var(--c-na));background:var(--bbg,var(--c-nabg));border:1px solid currentColor;letter-spacing:.01em;align-self:center}
.tm-red{--bc:var(--c-vhigh);--bbg:var(--c-vhighbg)}
.tm-amber{--bc:var(--c-mid);--bbg:var(--c-midbg)}
.tm-green{--bc:var(--c-low);--bbg:var(--c-lowbg)}
.tm-grey{--bc:var(--c-na);--bbg:var(--c-nabg)}
.tm.tm-red{border-color:rgba(248,113,113,.22)}.tm.tm-amber{border-color:rgba(250,204,21,.2)}.tm.tm-green{border-color:rgba(74,222,128,.2)}
.tmbar{position:relative;height:8px;border-radius:999px;margin:12px 0 5px;overflow:hidden;background:linear-gradient(90deg,rgba(248,113,113,.22) 0 25%,rgba(248,113,113,.12) 25% 50%,rgba(250,204,21,.14) 50% 80%,rgba(74,222,128,.14) 80% 100%)}
.tmbar i{display:block;height:100%;border-radius:999px;min-width:4px;background:var(--bc);transition:width var(--t3) var(--ease)}
.tm-red .tmbar i{background:repeating-linear-gradient(135deg,var(--bc) 0 5px,rgba(248,113,113,.7) 5px 10px)}
.tmbar b{position:absolute;top:0;bottom:0;width:2px;background:var(--bg)}
.tmscale{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);margin:0 0 8px;font-variant-numeric:tabular-nums}
.tchips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 2px}
.tchip{display:inline-block;border-radius:var(--r-sm);padding:3px 8px;font-size:12px;line-height:1.35;border:1px solid;cursor:help;font-weight:550}
.tchip.red{background:var(--c-vhighbg);color:var(--ink-r);border-color:rgba(248,113,113,.3)}
.tchip.amber{background:var(--c-highbg);color:var(--ink-o);border-color:rgba(251,146,60,.3)}
.tchip.green{background:var(--c-lowbg);color:var(--ink-g);border-color:rgba(74,222,128,.28)}
.tchip.grey{background:var(--c-nabg);color:var(--c-na);border-color:var(--line2)}
.tchip:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
.tmwrap{display:inline-flex;flex-wrap:wrap;gap:4px;align-items:center}
.tmini{display:inline-block;font-weight:620;font-size:12px;border-radius:var(--r-sm);padding:2px 8px;border:1px solid;white-space:nowrap;max-width:100%}
.tmini.red{color:var(--ink-r);background:var(--c-vhighbg);border-color:rgba(248,113,113,.32)}
.tmini.amber{color:var(--ink-a);background:var(--c-midbg);border-color:rgba(250,204,21,.3)}
.tmini.green{color:var(--ink-g);background:var(--c-lowbg);border-color:rgba(74,222,128,.3)}
.tmini.grey{color:var(--c-na);background:var(--c-nabg);border-color:var(--line2)}
.tmini.ns{background:transparent;border-style:dashed;border-color:#4a5163;color:var(--ink2);font-weight:550}
.tmini.unck{background:var(--c-nabg);border-color:var(--line2);color:var(--ink2);font-weight:550}
.tmdisc{font-size:12px;color:var(--mut);margin:8px 0 0;font-weight:500}
.tmmore{font-size:12px;color:var(--mut);margin:4px 0 0}
.tmleg{font-size:12px;color:var(--mut);margin:10px 0 0;line-height:1.9}.tmleg .tmini{font-size:12px;padding:1px 6px}
.tm details{border:0;background:none;padding:0;margin:8px 0 0}
.tm details summary{font-size:12.5px;color:var(--acc);font-weight:600}
table.tmtbl{width:100%;font-size:12.5px;margin-top:8px;border:1px solid var(--line);border-radius:var(--r);overflow:hidden;border-collapse:separate}
@media (max-width:480px){table.tmtbl{table-layout:fixed}table.tmtbl td{padding:7px 8px;overflow-wrap:anywhere}table.tmtbl td:last-child{width:4.6em;white-space:normal}.tm{padding:12px}.case{padding:14px}}
table.tmtbl td{padding:7px 10px;white-space:normal;text-align:left;vertical-align:top;color:var(--ink2);cursor:default}
table.tmtbl td:last-child{text-align:right;white-space:nowrap;font-weight:650;color:var(--ink)}
table.tmtbl tr.tot td{background:var(--s2);font-weight:700;color:var(--ink)}
table.tmtbl tr.tmgrey td{color:var(--mut);font-weight:400}
table.tmtbl small{display:block;color:var(--mut);font-size:12px}
.mdet{border:1px solid var(--line);border-radius:var(--r);padding:8px 12px;margin:8px 0;background:var(--s2)}.mdet>summary{color:var(--acc)}
details.legend{margin:12px 0 0;font-size:13px}
details.legend summary{color:var(--acc);font-weight:600}
details.legend dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:8px 14px;margin:10px 0 4px}
details.legend dt{margin:0}details.legend dd{margin:0;color:var(--ink2)}

/* outside lists */
.ochips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0 2px}
.olabel{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--mut);font-weight:650;cursor:help}
.ochip{display:inline-block;border-radius:var(--r-sm);padding:2px 8px;font-size:12px;line-height:1.35;border:1px solid var(--line2);background:var(--c-nabg);color:var(--ink2);cursor:pointer;font-weight:600}
.ochip.pos{background:var(--c-lowbg);border-color:rgba(74,222,128,.28);color:var(--ink-g)}
.ochip.note{border-style:dashed}.ochip.info{background:var(--c-nabg)}
.ochip.flag{background:var(--c-highbg);border-color:rgba(251,146,60,.3);color:var(--ink-o)}
.ochip:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
.odetail{font-size:12.5px;color:var(--ink2);margin:6px 0 4px;background:var(--bg);border:1px solid var(--line);border-radius:var(--r);padding:8px 10px}
details.odet{margin:8px 0 2px;padding:7px 10px;border:1px solid var(--line);background:var(--bg);border-radius:var(--r)}
details.odet>summary{font-size:12.5px;font-weight:600;color:var(--ink2);gap:6px;flex-wrap:wrap}
details.odet>summary:before{width:5px;height:5px}
details.odet>summary.hasflag{color:var(--ink-o)}
.warnbox{background:var(--c-highbg);border:1px solid rgba(251,146,60,.28);color:var(--ink-o);border-radius:var(--r);padding:9px 12px;margin:10px 0;font-size:13px}
.warnbox>div+div{color:var(--ink2);margin-top:2px}
.warnbox.soft{background:var(--s2);border-color:var(--line2);color:var(--ink2)}
.snapnote{font-size:12.5px;font-weight:550;color:var(--ink2);margin:6px 0 10px}.snapnote.stale{color:var(--ink-r)}
.ticknote{font-size:12.5px;color:var(--ink2);margin:6px 0;padding:8px 10px;border:1px dashed var(--line2);border-radius:var(--r)}
.klabel{font-weight:650;color:var(--ink)}
a.reportfake{display:inline-block;font-size:13px;font-weight:600}
.lkreport{font-size:12.5px;margin:8px 0 0}

/* colour system: green = lower concern, amber = mixed, orange = high, red = very high, grey = no data */
.b-low{--bc:var(--c-low);--bbg:var(--c-lowbg);--bct:var(--t-low)}.b-moderate{--bc:var(--c-mid);--bbg:var(--c-midbg);--bct:var(--t-mid)}.b-high{--bc:var(--c-high);--bbg:var(--c-highbg);--bct:var(--t-high)}.b-very-high{--bc:var(--c-vhigh);--bbg:var(--c-vhighbg);--bct:var(--t-vhigh)}.b-na{--bc:var(--c-na);--bbg:var(--c-nabg);--bct:var(--t-na)}
.hl{font-weight:700;color:var(--bct,inherit)}
.pill{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:650;border:1px solid var(--bc);color:var(--bct,var(--bc));background:var(--bbg,transparent);border-radius:999px;padding:1px 8px;line-height:1.5;white-space:nowrap}

/* best pair + slippage meter */
.sizebar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:12px 0;padding:10px 14px;background:rgba(22,25,34,.92);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border:1px solid var(--line2);border-radius:var(--r-lg);position:sticky;top:64px;z-index:5;box-shadow:0 10px 30px -18px rgba(0,0,0,.9)}
.sizebar b{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--mut);font-weight:650}
.sizebar .sz{font-size:22px;font-weight:680;min-width:84px;letter-spacing:-.03em;color:var(--ink)}
.sizebar button{font-size:13px;font-weight:620;color:var(--ink2);border:1px solid var(--line2);background:var(--bg);border-radius:8px;padding:4px 11px;min-height:32px}
.sizebar button:not([aria-pressed=true]):hover{color:var(--ink);background:var(--s3)}
.sizebar button[aria-pressed=true],.sizebar button[aria-pressed=true]:hover{background:var(--acc);color:var(--acc-ink)!important;border-color:var(--acc)}
.sizebar input[type=range]{flex:1 1 220px;min-width:160px}
.bandkey{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12.5px;color:var(--ink2);margin:6px 0 10px}
.bandkey b{color:var(--ink);font-weight:600}
.bandkey i{display:inline-block}
.bandkey i{width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px;background:var(--bc)}
#pairsum{margin:4px 0 10px}
.ptok{background:var(--s2);border:1px solid var(--line);border-radius:var(--r-lg);padding:18px 20px;margin:14px 0;box-shadow:var(--hl)}
.ptok h3{margin:0 0 4px;font-size:17px;display:flex;flex-wrap:wrap;gap:2px 10px;align-items:baseline;letter-spacing:-.015em}
.ptok h3 small{font-size:12.5px;color:var(--mut);font-weight:450;letter-spacing:0}
.ptok h3 small .nb{white-space:nowrap}   /* a short mint such as So11…1112 never breaks after the ellipsis */
.pbest{margin:10px 0 8px;font-size:14.5px;padding:12px 14px;border-radius:var(--r);background:var(--bg);border:1px solid var(--line)}
.pbest>div+div{margin-top:2px;color:var(--ink2)}
.sline{font-size:13px;color:var(--ink2);margin:4px 0 0}
/* best single pool next to Jupiter's routed figure: the second line of the answer box, set apart by a hairline */
.sline.routed{font-size:13.5px;margin:8px 0 0;padding-top:8px;border-top:1px dashed var(--line2)}.sline.routed .why{display:block;font-size:12.5px;margin-top:3px;color:var(--mut);line-height:1.45}
.spct{font-weight:700;color:var(--bct,var(--bc))}
.sband{display:inline-block;font-size:12px;font-weight:650;border:1px solid var(--bc);color:var(--bct,var(--bc));background:var(--bbg,transparent);border-radius:999px;padding:0 7px;margin-left:6px;vertical-align:1px}
.pool{display:grid;grid-template-columns:minmax(150px,1.2fr) minmax(0,.9fr) minmax(0,2fr);gap:6px 16px;padding:12px 0;border-top:1px solid var(--line);align-items:start}
.pool.best{background:var(--s2);margin:0 -10px;padding:12px 10px;border-radius:var(--r);border-top-color:transparent;box-shadow:inset 2px 0 0 var(--data)}
.pool .nm{font-weight:620;overflow-wrap:anywhere;color:var(--ink)}
.pool .nm a{color:var(--ink)}.pool .nm a:hover{color:var(--acc2)}
.pool .nm small{display:block;font-weight:400;color:var(--mut);font-size:12px;margin-top:2px}
.pool .nums{font-size:12.5px;color:var(--ink2)}.pool .nums span{display:block}
.pool .qg,.qg{display:inline-block;font-size:12px;font-weight:700;border-radius:5px;padding:0 6px;background:var(--s3);color:var(--ink);border:1px solid var(--line2);margin-right:6px;letter-spacing:.02em}
.pflags{display:flex;flex-wrap:wrap;gap:4px;margin-top:8px}
.pf{font-size:12px;font-weight:650;border-radius:var(--r-sm);padding:1px 7px;background:var(--c-nabg);color:var(--ink2);border:1px solid var(--line2);cursor:pointer;letter-spacing:.02em}
.pf.r{background:var(--c-highbg);color:var(--ink-o);border-color:rgba(251,146,60,.3)}
.pf.bestchip{background:var(--s3);color:var(--ink);border-color:var(--paper);cursor:default}
.jline{font-size:13px;margin:8px 0 0;padding:8px 12px;background:var(--bg);border:1px solid var(--line);border-radius:var(--r)}
.jbox{margin:14px 0 0;padding:12px 14px;background:var(--bg);border:1px solid var(--line);border-left:2px solid var(--paper);border-radius:var(--r);font-size:13px}
.jbox>b{display:block;margin-bottom:4px;font-size:12.5px;color:var(--ink)}
.jbox .j1{margin:2px 0 0;color:var(--ink)}.jbox .j2{margin:3px 0 0;color:var(--mut);font-size:12px}
.oolbox{background:var(--c-highbg);border:1px solid rgba(251,146,60,.28);border-radius:var(--r);padding:10px 14px;margin:10px 0;font-size:13px;color:var(--ink2)}
.oolbox>b{color:var(--ink-o)}
.pmeth{font-size:12.5px;color:var(--mut)}

/* charts */
figure{margin:0}
.hg-axis{position:relative;height:16px;margin:4px 6px 0;font-size:12px;color:var(--mut)}
.hg-axis span{position:absolute;top:0;transform:translateX(-50%);white-space:nowrap}
.hg-axis span:first-child{transform:none}.hg-axis span:last-child{transform:translateX(-100%)}
.lchart{margin:12px 0 6px;padding:14px 14px 10px;border:1px solid var(--line);border-radius:var(--r);background:var(--bg)}
.lchart figcaption,.mchart figcaption,.kfig figcaption{font-size:14px;color:var(--ink2);margin:0 0 10px;line-height:1.45}
.lchart figcaption b,.mchart figcaption b,.kfig figcaption b{color:var(--ink);font-weight:620}
.lchart figcaption .sband{margin-left:8px}
.lrows{display:grid;gap:7px}
.lrow{display:grid;grid-template-columns:52px minmax(0,1fr) 92px;gap:10px;align-items:center;font-size:13px}
.lrow.cur .lsz{color:var(--ink);font-weight:700}
.lrow.cur .ltrack{box-shadow:0 0 0 1px var(--paper)}
.lsz{color:var(--ink2);text-align:right;font-variant-numeric:tabular-nums}
.ltrack{position:relative;height:14px;border-radius:4px;background:var(--s3)}
.ltrack.bare{background:none;height:16px}
.lthr{position:absolute;top:0;transform:translateX(-50%);font-size:12px;color:var(--ink2);font-weight:600}
.lval{font-size:13px;color:var(--ink2);white-space:nowrap;font-variant-numeric:tabular-nums}
.lval .hl{font-size:13.5px}
.mnote{font-size:12px;color:var(--mut);margin:6px 0 0}
.hgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(320px,100%),1fr));gap:12px}
.hcard{border:1px solid var(--line);border-radius:var(--r-lg);background:var(--s2);padding:14px}
.hname{font:12px var(--mono);color:var(--mut);margin-bottom:6px}
.mchart svg{display:block;width:100%;height:auto;overflow:visible}
.mchart .grid{stroke:var(--line2);stroke-width:1;stroke-dasharray:2 4}
.mchart .ln{fill:none;stroke:var(--data);stroke-width:2.25;stroke-linejoin:round}
.mchart .pt{fill:var(--data);stroke:none}
.mchart .vl{fill:var(--ink);font-size:14px;font-weight:650;font-family:var(--sans)}
.mchart .ax{fill:var(--ink2);font-size:13px;font-family:var(--sans)}
#drawer .mchart svg{background:none;border:0;max-width:460px}
#drawer .mchart{border:1px solid var(--line);border-radius:var(--r);background:var(--bg);padding:12px}

.kfig{margin:6px 0 16px}
.kfig .kept{margin:0;height:12px}
.klabels{display:flex;justify-content:space-between;gap:12px;font-size:12.5px;color:var(--ink2);margin-top:6px;flex-wrap:wrap}
.klabels b{color:var(--ink)}.klabels span+span b{color:var(--ink-r)}
/* footer + long-form text */
footer{max-width:1200px;margin:12px auto 0;padding:28px 24px 56px;color:var(--mut);font-size:12.5px;line-height:1.85;border-top:1px solid var(--line)}
footer b{color:var(--ink2)}
footer{display:grid;gap:10px}footer>p{margin:0;max-width:80ch;line-height:1.7}footer>p:first-child{color:var(--ink2)}
footer>p.fkeys{border:1px solid var(--line);background:var(--s1);border-radius:var(--r);padding:12px 14px;color:var(--ink2)}
#method{font-size:14px;color:var(--ink2)}
#method>*:not(.eyebrow):not(h2){max-width:860px}
#method b,#method strong{color:var(--ink)}
#method li{margin:6px 0}
/* skeletons: shown until the script fills the box */
.gapcard:empty,#cases:empty,#cards:empty,#tour:empty,#lktbl tbody:empty,#wout:empty{position:relative;overflow:hidden;background:var(--s2);border-radius:var(--r-lg);min-height:120px}
#cases:empty{min-height:420px}#lktbl tbody:empty{display:table-row-group;height:180px}#wout:empty{min-height:220px}
.gapcard:empty:after,#cases:empty:after,#cards:empty:after,#tour:empty:after,#wout:empty:after{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,rgba(255,255,255,.045),transparent);animation:shimmer 1.4s ease-in-out infinite}
noscript .disc{display:block;margin:12px 0}

/* mobile */
@media (max-width:900px){.heroin{grid-template-columns:1fr;gap:28px}.hero{padding:36px 0 20px}.hero p.lead{max-width:none}nav.jump{display:none}.navin{justify-content:space-between}}
@media (max-width:700px){
 .wrapw{padding:0 14px}
 footer{padding:24px 14px 44px}
 .navin{height:52px;gap:10px}
 .brand span,.nlong{display:none}
 body.notabs .brand span{display:inline}   /* phones hide the brand text while the tab bar shows it; with no tab bar the brand keeps the name in the header */
 .hg-top{flex-direction:column;gap:8px}
 a.navcta{padding:5px 10px;font-size:12.5px}
 .tabs button{padding:6px 10px;font-size:12.5px;min-height:34px}
 .hero{padding:26px 0 14px}
 .hero h1{font-size:34px}
 .hero p.lead{font-size:15.5px;margin:12px 0 16px}
 .gapcard{padding:18px;border-radius:var(--r-lg)}
 .hg-row{grid-template-columns:1fr;gap:2px}
 .hg-axis{margin-left:6px}
 .lrow{grid-template-columns:44px minmax(0,1fr) 70px;gap:8px}.lval{font-size:12.5px}
 .hg-row .lbl{padding:0}
 .hg-num{font-size:34px}
 .hg-gap b{font-size:21px}
 .hstats{grid-template-columns:1fr;gap:8px;margin-top:16px}
 .hstat{display:flex;align-items:baseline;gap:10px;padding:12px 14px}
 .hstat b{font-size:18px;flex:0 0 auto}
 section.blk{padding:20px 16px;margin:12px 0;border-radius:var(--r-lg)}
 section.blk h2{font-size:19px}
 p.sub{font-size:14px}
 .longsub{display:none}
 #tourbox{display:none}
 .case{padding:16px}
 .pvp b{font-size:20px}
 .big{font-size:23px}
 .kv{grid-template-columns:1fr}.kv div:nth-child(even){text-align:left;padding-top:0;background:var(--s1)}.kv div:nth-child(odd){border-bottom:0;padding-bottom:2px;background:none;font-size:12px}
 #drawer .panel{width:100%;padding:18px 16px 32px;border-left:0}
 @keyframes sheet{from{transform:translateY(16px);opacity:.4}to{transform:none;opacity:1}}
 input[type=text],input[type=number],input[type=password],select{font-size:16px;min-height:44px}
 button{min-height:44px}
 input[type=checkbox]{width:20px;height:20px}
 .controls>input,.controls>button{flex:1 1 100%}
 #wallet.busy .wskel{grid-template-columns:1fr 1fr}
 #count{margin-left:0}
 details.legend dl{grid-template-columns:1fr;gap:2px 0}details.legend dd{margin:0 0 8px}
 .tchip{padding:5px 9px;font-size:12.5px}
 .tmscore b{font-size:26px}
 .pool{grid-template-columns:minmax(0,1fr)}.pool>*{min-width:0;overflow-wrap:anywhere}.pool.best{margin:0 -8px;padding:12px 8px}
 .sizebar{padding:8px 10px;top:58px}.sizebar .sz{font-size:19px}.sizebar button{min-height:38px}
 .ptok{padding:14px}
 .chiprow{justify-content:flex-start}
 .tablew{max-height:none;border:0;background:none;overflow:visible}
 .rt thead{display:none}
 .rt,.rt tbody,.rt tr,.rt td{display:block;width:100%}
 .rt tr{border:1px solid var(--line);border-radius:var(--r-lg);margin:0 0 10px;padding:10px 12px;background:var(--s2);box-shadow:var(--hl)}
 .rt td{border:0;padding:5px 0;text-align:left;white-space:normal;display:grid;grid-template-columns:38% minmax(0,1fr);column-gap:10px;overflow-wrap:anywhere;background:none}
 .rt td:before{content:attr(data-label);color:var(--mut);font-size:12px;font-family:var(--sans);letter-spacing:0;grid-column:1;grid-row:1 / span 20}
 .rt td>*{grid-column:2;min-width:0}
 .rt td[data-label="Token"],.rt td[data-label="Ticker shown"]{display:block;font-size:15px;padding:2px 0 4px}.rt td[data-label="Token"]:before,.rt td[data-label="Ticker shown"]:before{content:none}
 .rt .flag{white-space:normal}
 .rt td.hi,.rt td.mid{border-radius:var(--r-sm);padding:5px 6px;margin:2px 0}
 .rt tr.emptyrow td{display:block;text-align:center;padding:24px 8px}.rt tr.emptyrow td:before{content:none}
 tr.clickable:hover td{background:none}
}
.msum{display:none}
.rt td.mtoggle{display:none}
@media (max-width:700px){.rt td.msum{display:block;font-weight:600;color:var(--ink);padding:2px 0 6px;font-size:13.5px}.rt td.msum:before{content:none}
 .rt tr.mopen td.msum{border-bottom:1px dashed var(--line2);margin-bottom:6px}
 .rt td.mtoggle{display:block;color:var(--acc);font-weight:600;font-size:13px;cursor:pointer;padding:6px 0 2px}.rt td.mtoggle:before{content:none}
 .rt tr:not(.mopen) td.mx{display:none}}
body.tabpairs section.blk:not(#pairs){display:none!important}body.tabpairs nav.jump{visibility:hidden}body:not(.tabpairs) #pairs{display:none}

/* log-scale meters: a dot on a track shaded into the four loss bands (bullet-graph qualitative ranges; lower is better, so the zones step lighter to the right).
   Dots, not bars: a log scale has no zero, so bar length would mislead. Zone edges at 1% / 3% / 10% = 50% / 61.93% / 75% of the 0.01%-100% scale. */
:root{--rng:linear-gradient(90deg,#171a23 0 50%,var(--bg) 50% calc(50% + 1px),#1e222c calc(50% + 1px) 61.93%,var(--bg) 61.93% calc(61.93% + 1px),#262b37 calc(61.93% + 1px) 75%,var(--bg) 75% calc(75% + 1px),#303644 calc(75% + 1px) 100%)}
.sbar{position:relative;height:8px;border-radius:3px;background:var(--rng);min-width:80px;margin:4px 0 7px}
.sbar i{position:absolute;top:50%;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;background:var(--bc);box-shadow:0 0 0 2px var(--bg)}
.ltrack{position:relative;height:14px;border-radius:4px;background:var(--rng)}
.ltrack.bare{background:none;height:16px}
.ltrack i{position:absolute;top:50%;width:14px;height:14px;margin:-7px 0 0 -7px;border-radius:50%;background:var(--bc);box-shadow:0 0 0 2px var(--bg)}
.lthr.first{transform:none}.lthr.last{transform:translateX(-100%)}.lthr.minor,.lthr.first,.lthr.last{font-weight:500}
/* hero dumbbell: paper is a hollow ring (not money you can get), the pools a solid dot; the dashed line between them is the gap */
.dumb{margin:16px 0 0}
.db-track{position:relative;height:46px;margin:0 6px}
.db-track::before{content:"";position:absolute;left:0;right:0;top:31px;height:1px;background:var(--line2)}
.db-seg{position:absolute;top:30px;height:3px;background:repeating-linear-gradient(90deg,var(--ink2) 0 6px,transparent 6px 10px)}
.db-dot{position:absolute;top:31.5px;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;box-sizing:border-box}
.db-dot.pocket{background:var(--data);box-shadow:0 0 0 3px var(--s1)}
.db-dot.paper{background:var(--s1);border:3px solid var(--paper)}
.db-lab{position:absolute;top:2px;transform:translateX(-50%);font-size:12.5px;font-weight:620;color:var(--ink2);white-space:nowrap}
.db-lab.l{transform:translateX(-8px)}.db-lab.r{transform:translateX(calc(-100% + 8px))}
.db-gap{margin:0 0 4px;font-size:13px;color:var(--ink2);line-height:1.4}.db-gap b{color:var(--ink);font-weight:650}
.dbkey{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:0;box-sizing:border-box}
.dbkey.pocket{background:var(--data)}.dbkey.paper{border:2px solid var(--paper)}
@media (max-width:480px){.walletsum{grid-template-columns:1fr 1fr;gap:8px}.walletsum>div{padding:12px}.walletsum .big{font-size:22px}}
@media (max-width:700px){.lthr.minor,.lthr.mid,.lthr.last{display:none}}
.sbar.none{display:none}
/* phone jump menu: the section links live here below 900px (the inline list is hidden there), plus "Report a fake" below 600px */
details.jumpm{display:none;position:relative;flex:0 0 auto;margin:0;padding:0;border:0;background:none}
details.jumpm>summary{display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 10px;border:1px solid var(--line2);border-radius:8px;background:var(--s1);color:var(--ink);font-size:13px;font-weight:600;white-space:nowrap;transition:background var(--t1) var(--ease)}
details.jumpm>summary:before{display:none}
details.jumpm>summary:hover,details.jumpm[open]>summary{background:var(--s2)}
details.jumpm>nav{position:absolute;right:0;top:calc(100% + 8px);min-width:210px;display:flex;flex-direction:column;padding:6px;background:var(--s1);border:1px solid var(--line2);border-radius:var(--r-lg);box-shadow:0 24px 48px -12px rgba(0,0,0,.6);z-index:60}
details.jumpm>nav a{color:var(--ink2);font-size:14px;padding:9px 12px;border-radius:8px;white-space:nowrap}
details.jumpm>nav a:hover{color:var(--ink);background:var(--s2);text-decoration:none}
details.jumpm>nav a.rep{color:var(--ink);margin-top:4px;box-shadow:0 -1px 0 var(--line)}
body.tabpairs details.jumpm a.sec{display:none}body.tabpairs details.jumpm a.rep{margin-top:0;box-shadow:none}
@media (max-width:900px){details.jumpm{display:block}.navin .tabs{margin-right:auto}}
@media (max-width:600px){a.navcta{display:none}}
@media (max-width:480px){details.jumpm .jl{display:none}details.jumpm>summary{padding:0 9px}}
@media (max-width:400px){.tabs .newb{display:none}}
/* keyboard: clickable rows and sort headers take focus */
tr.clickable:focus-visible{outline:2px solid var(--acc);outline-offset:-2px;border-radius:0}
#tbl thead th:focus-visible{outline:2px solid var(--acc);outline-offset:-3px;border-radius:4px}
#tbl thead th[aria-sort]{color:var(--ink)}
/* hero: an unstable headline says so next to the number, with the latest reading */
.hg-unst{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin:10px 0 0;font-size:13px;color:var(--ink2);line-height:1.45}
.hg-unst .flag{margin:0}
/* phone cards: trust chips wrap inside the card; Loss $10k comes right after the summary and stays visible when the card is collapsed */
@media (max-width:700px){
 .rt .tmini{white-space:normal}
 .rt .tmwrap{display:flex;max-width:100%}
 #tbl tbody tr:not(.emptyrow){display:flex;flex-direction:column}
 #tbl tbody tr>td{order:3}
 #tbl tbody tr>td[data-label="Token"]{order:0}#tbl tbody tr>td.msum{order:1}#tbl tbody tr>td[data-label="Loss $10k"]{order:2}#tbl tbody tr>td.mtoggle{order:4}
 #tbl tbody tr:not(.mopen)>td.mx[data-label="Loss $10k"]{display:grid}
 tr.clickable:focus-visible{outline-offset:2px;border-radius:var(--r-lg)}
}
@media (max-width:480px){.sline .pill{white-space:normal;text-align:left;border-radius:var(--r);max-width:100%}.controls label.note{flex-wrap:wrap;max-width:100%}#wrpc{min-width:0!important;flex:1 1 180px;max-width:100%}}
/* lookalike and official-mint marks: red badge with an icon and a word for a lookalike (the quoted ticker is de-emphasised), green check and "Official mint" for the genuine SOL, USDC, USDT.
   Never colour alone: every mark carries a glyph and a word, and a screen-reader sentence. */
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);clip-path:inset(50%);white-space:nowrap}
.symw{display:inline}
.symw.lkid{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px 8px;vertical-align:baseline}
.lksym{font-weight:500;color:var(--ink2);quotes:"\201C" "\201D";font-style:normal}
.lkb,.offb{display:inline-flex;align-items:center;gap:4px;font-size:12px;font-weight:700;letter-spacing:.05em;line-height:1.35;border:1px solid;border-radius:var(--r-sm);padding:2px 7px;cursor:help;font-family:var(--sans);text-transform:uppercase;vertical-align:middle}
.lkb{color:var(--ink-r);background:var(--c-vhighbg);border-color:rgba(248,113,113,.5)}
.offb{color:var(--ink-g);background:var(--c-lowbg);border-color:rgba(74,222,128,.4);margin-left:8px}
.lkb .ic,.offb .ic{font-size:12px;line-height:1;letter-spacing:0}
.lkof{font-weight:600;letter-spacing:.03em;text-transform:none}
.lkreal{flex-basis:100%;font-family:var(--sans);font-size:13px;font-weight:500;color:var(--ink2);letter-spacing:0}
details.lkhow{border:0;background:none;padding:0;margin:4px 0 0}
details.lkhow>summary{font-size:12px;color:var(--acc);font-weight:600;gap:6px}
details.lkhow>summary:before{width:5px;height:5px}
details.lkhow p{margin:4px 0 0;font-size:12.5px;color:var(--ink2);line-height:1.5;font-weight:400;max-width:60ch}
.hg-name .symw.lkid{display:flex}
.hname .symw.lkid{display:inline-flex}
h3 .symw.lkid,h2 .symw.lkid{font-size:inherit}
.feeln b{font-weight:650;color:var(--ink);font-variant-numeric:tabular-nums}.feeln .fsrc{color:var(--ink2)}.feeln .fbase{color:var(--ink-a);font-weight:600}.feeln .fold{color:var(--ink-a);font-weight:600}
/* watchlist cards, empty state and short-list note (11 Dec) */
.wl-head{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;margin:26px 0 4px}.wl-head h3{margin:0}
.wl-tag{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--ink2);border:1px dashed var(--line2);border-radius:var(--r-sm);padding:2px 8px}
.wlist{display:grid;gap:12px;margin-top:14px}
.wl{border:1px solid var(--line);border-left:3px solid rgba(248,113,113,.55);background:var(--s1);border-radius:var(--r-lg);padding:16px 18px;min-width:0}
.wl-top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:8px 14px}
.wl-top b{font-size:16px;font-weight:620;min-width:0}
.wl-st{font-size:12.5px;color:var(--ink2)}.wl-st.on{color:var(--ink-a)}
.wl-mint{margin:8px 0 0;font-size:13px;color:var(--ink2);overflow-wrap:anywhere}.wl-mint .k{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.06em;font-weight:600;margin-right:6px}
.wl .lkhow{margin-top:6px}.wl details.lkl{margin:6px 0 0}
.wl-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;margin-top:14px;border-top:1px solid var(--line);padding-top:14px}
@media (min-width:900px){.wl-grid{grid-template-columns:minmax(0,.9fr) minmax(0,1.25fr) minmax(0,1.35fr)}}
.wl-c{min-width:0}.wl-c h4{margin:0 0 6px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);font-weight:600}
.wl-c p{margin:0 0 4px;font-size:13.5px;color:var(--ink2);line-height:1.5}
.wl-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:0 0 10px}
.wl-stats div{background:var(--s2);border:1px solid var(--line);border-radius:var(--r);padding:8px 10px;min-width:0}
.wl-stats small{display:block;font-size:12px;color:var(--mut)}.wl-stats b{display:block;font-size:15px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
@media (max-width:480px){.wl-stats{grid-template-columns:repeat(2,minmax(0,1fr))}.wl{padding:14px}}
.wl-trust{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center}.wl-rf{font-size:12.5px;color:var(--ink2)}
.wl-c p.wl-asof{font-size:12.5px;color:var(--mut)}
.lkcover{display:block;margin:14px 0 0;padding:9px 14px;border:1px dashed var(--line2);border-radius:var(--r);color:var(--ink2);font-size:13px;line-height:1.55;max-width:none}.lkcover .ic{margin-right:8px;color:var(--ink2)}
.lkempty{display:block;line-height:1.5;margin:12px 0;padding:10px 14px;border:1px solid var(--line);background:var(--s1);border-radius:var(--r);color:var(--ink);font-size:14px}.lkempty[hidden]{display:none}
.lkempty .ic{color:var(--ink2);font-size:12px;margin-right:8px}
.shortnote{display:block;line-height:1.5;margin:8px 0 0;padding:7px 12px;border:1px solid rgba(250,204,21,.3);background:var(--c-midbg);color:var(--ink-a);border-radius:var(--r);font-size:13px}
.shortnote .ic{font-size:11px;margin-right:7px}
@media (prefers-reduced-motion:reduce){*,*:before,*:after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important;scroll-behavior:auto!important}}
@media print{body:before,header.nav{display:none}body{background:#fff;color:#000}}

/* responsive columns (f11): on wide screens every table fits its box (1092px at 1280 and wider), lookalike days included. When a table is tight,
   the token cell wraps inside itself (a mark badge moves under its ticker), headers take two lines, and in Top gaps a range breaks at "to" and
   "as little as" goes above its amount. Single numbers, chips, badges, trust chips and short mints never break. Nothing is hidden. */
@media (min-width:701px){
 .tablew th{white-space:normal;vertical-align:bottom;text-wrap:balance}
 .tablew td.l,#tbl td.mx{white-space:normal}
 .tablew td .symw{display:inline-flex;flex-wrap:wrap;align-items:center;gap:4px 8px;vertical-align:baseline}
 .tablew td .offb{margin-left:0}
 .tablew td .lkb,.tablew td .offb,.tablew td .tmini,.tablew td .pill,.tablew td .flag,.tablew td .mono,.tablew td.mono,.tablew td .lksym{white-space:nowrap}
 .tablew td details.lkhow p{max-width:32ch}
}
/* phones: the Top gaps cards have no headers, so the "click a header to sort" hint is not shown there */
@media (max-width:700px){.sorthint{display:none}}
/* phones: the Best pair "Sell size" bar stays sticky but takes two short rows (label and value stacked, the three presets beside them, the slider below) */
@media (max-width:480px){
 .sizebar{display:grid;grid-template-columns:minmax(0,1fr) auto auto auto;column-gap:6px;row-gap:0;padding:6px 10px 4px;align-items:center}
 .sizebar>b{grid-column:1;grid-row:1;font-size:10.5px;line-height:1.25}
 .sizebar>.sz{grid-column:1;grid-row:2;font-size:17px;line-height:1.2;min-width:0}
 .sizebar>button{grid-row:1 / span 2;min-height:36px;padding:3px 9px;font-size:12.5px}
 .sizebar>input[type=range]{grid-column:1 / -1;grid-row:3;min-width:0;width:100%;margin:6px 0 2px}
}
/* the trust chip's band name never breaks (the chip itself may wrap after the score on phone cards) */
.tmini .tmbn,.rt .tmini.ns,.rt .tmini.unck{white-space:nowrap}
</style></head><body>
<header class="nav"><div class="wrapw navin">
<a class="brand" href="#top" aria-label="Paper vs Pocket, top of page"><svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true"><rect x="1" y="1" width="20" height="20" rx="6" fill="none" stroke="#6b7385"/><rect x="5" y="6" width="12" height="3" rx="1.5" fill="#c9cede"/><rect x="5" y="13" width="3" height="3" rx="1.5" fill="#a78bfa"/></svg><span>Paper vs Pocket</span></a>
<nav class="jump" aria-label="Sections"><a href="#case">Case file</a><a href="#lookalike">Lookalikes</a><a href="#wallet">Wallet</a><a href="#blink">Blink</a><a href="#gaps">Top gaps</a><a href="#history">History</a><a href="#method">Method</a><a href="#faq">FAQ</a></nav>
<div class="tabs" id="tabs" role="tablist"><button type="button" role="tab" id="tabmain" aria-selected="true">Paper vs Pocket</button><button type="button" role="tab" id="tabpairs" aria-selected="false">Best pair<span class="newb">NEW</span></button></div>
<a class="navcta" href="__REPORT__" target="_blank" rel="noopener" aria-label="Report a fake token (opens GitHub)">Report<span class="nlong"> a fake</span> ↗</a>
<details class="jumpm"><summary aria-label="Jump to a section"><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12M2 8h12M2 12h12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg><span class="jl">Jump to</span></summary><nav aria-label="Sections (menu)"><a class="sec" href="#top">Top</a><a class="sec" href="#case">Case file</a><a class="sec" href="#lookalike">Lookalikes</a><a class="sec" href="#wallet">Wallet</a><a class="sec" href="#blink">Blink</a><a class="sec" href="#gaps">Top gaps</a><a class="sec" href="#history">History</a><a class="sec" href="#method">Method</a><a class="sec" href="#faq">FAQ</a><a class="rep" href="__REPORT__" target="_blank" rel="noopener">Report a fake ↗</a></nav></details>
</div></header>
<section class="hero" id="top"><div class="wrapw"><div class="heroin">
<div class="herocopy">
<p class="eyebrow"><span class="dot"></span>Solana liquidity check</p>
<h1><span class="w-paper">Paper</span> <span class="dim">vs</span> <span class="w-pocket">Pocket</span></h1>
<p class="lead">What Solana tokens are worth on paper, and what you could actually get out of the pools today.</p>
<div class="meta"><a class="badge" href="__ATTR__" target="_blank" rel="noopener"><i></i>Data provided by CoinGecko</a><span class="updated" id="updated"></span><span id="snap"></span></div>
<div class="herocta"><a class="cta" href="#wallet">Check a wallet</a><a class="cta alt" href="#gaps">See every token</a></div>
</div>
<div class="gapcard" id="herogap" aria-live="off"></div>
</div>
<div class="hstats" id="hstats"></div>
</div></section>
<main class="wrapw">
<noscript><p class="disc">This page draws its tables with JavaScript. The same data is in results.csv in the repository.</p></noscript>
<div class="ctx">
<details class="disc discmore"><summary><b>Educational, not investment advice.</b> A red flag is a reason to look closer, not proof of wrongdoing. <span class="morelink">More</span></summary><div>__DISCLAIMER__</div></details>
<div id="modebanner"></div>
<div class="clegend" id="clegend" aria-label="Colour key"><b>Colour key:</b><span class="pill b-low">&#9679; Green: lower concern</span><span class="pill b-moderate">&#9679; Amber: mixed</span><span class="pill b-high">&#9679; Orange: high</span><span class="pill b-very-high">&#9679; Red: very high</span><span class="pill b-na">&#9679; Grey: no data</span><span>Loss bands, warnings and flags use these colours. Liquidity trust uses its own bands: Lower concern is green and Mixed is amber, but High concern and Very high concern are both red.</span></div>
</div>
<section class="blk" id="case"><p class="eyebrow">Case file</p><h2>Case file: when the paper number is not real money</h2>
<p class="sub">The biggest gaps between headline valuation and the money in a token's pools, ranked by gaps that held across daily runs (one odd day is not enough).<span class="longsub"> Every number links to GeckoTerminal so you can check it. A gap is a reason to look closer, not proof of wrongdoing.</span></p>
<div class="cases" id="cases"></div><p class="onote" id="reportnote"><b>Spotted a fake?</b> <a href="__REPORT__" target="_blank" rel="noopener">Report the token</a> · <a href="__DISPUTE__" target="_blank" rel="noopener">Dispute a label</a><br>Tokens, not people. Reviewed by hand; outside-list chips never change a score.</p><p class="note tmcov"></p><div class="legendbox"></div></section>


<section class="blk" id="tourbox"><p class="eyebrow">Quick tour</p><h2>30-second tour</h2><p class="sub">Three links that show what this does. Every one is a shareable URL.</p><div class="tour" id="tour"></div></section>

<section class="blk" id="stats"><p class="eyebrow">Snapshot</p><h2>This snapshot at a glance</h2><div class="grid" id="cards"></div></section>

<section class="blk" id="lookalike"><p class="eyebrow">Impostor tickers</p><h2>Lookalike alert</h2>
<p class="sub">Tokens whose ticker reads like a major asset (USDT, USDC, SOL, JUP and others) once lookalike letters are folded to Latin, but whose mint is not the one CoinGecko lists for that asset. Each one gets on-chain red-flag checks: mint and freeze authority, top-holder share, and Pyth. Always compare the mint, not the ticker.</p>
<p class="lkempty" id="lkempty" hidden></p>
<div class="tablew" id="lktblw"><table id="lktbl" class="rt"><thead></thead><tbody></tbody></table></div>
<div id="lkwatch" hidden></div>
<p class="note" id="lknote"></p></section>

<section class="blk" id="wallet"><p class="eyebrow">Wallet check</p><h2>Check a wallet: paper value vs pocket value</h2>
<p class="sub">Read-only. Holdings come from Solana RPC (both token programs); prices and pool depth from CoinGecko. Nothing is signed and no wallet connection is needed. The saved checks below are from the time written on each one. A live check here or in the Blink reads CoinGecko at that moment, so the totals can differ: CoinGecko can start or stop pricing a token, and a price with almost nothing in the pools still counts on paper but gives about $0 in the pocket.</p>
<div class="tabs" id="wtabs"></div>
<label class="toggle"><input type="checkbox" id="nosol" aria-label="Exclude native SOL"> Exclude native SOL (see only the long tail)</label>
<div class="wskel" aria-hidden="true"><i></i><i></i><i></i><i></i><b></b></div><div id="wout"></div>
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

<section class="blk" id="blink" style="display:none"><p class="eyebrow">Solana Action</p><h2>Use it anywhere: the Blink</h2>
<p class="sub">The same check as a Solana Action (a "Blink"). Open it in any Blink-aware place, such as dial.to, a Blink-enabled wallet or an X post, and get the answer in one click. Two buttons: <b>Check token</b> (paste a mint) and <b>Check my wallet</b> (paper value vs what the pools could pay).</p>
<p><a class="cta" id="blinkgo" href="#" target="_blank" rel="noopener">Open the Blink on dial.to</a><a class="cta alt" id="blinkjson" href="#" target="_blank" rel="noopener">Action metadata (JSON)</a></p>
<div class="urlbox"><span class="note">Actions URL</span><code id="blinkurl"></code><button id="blinkcopy" type="button">Copy</button></div>
<p class="note"><b>Read-only. It never asks you to sign.</b> It returns an inline result, never a transaction, so there is nothing to approve and no wallet connection is needed beyond the address your Blink client already sends. Token answers come from the latest published snapshot on this page (refreshed after every daily run, no redeploy); wallet answers use live CoinGecko prices and Solana balances through the same small proxy. Estimates only; educational, not investment advice. Data provided by CoinGecko. Details: <a href="https://github.com/sl6an2165/paper-vs-pocket/blob/main/BLINK.md" target="_blank" rel="noopener">BLINK.md</a>.</p></section>

<section class="blk" id="gaps"><p class="eyebrow">All tokens</p><h2>Top gaps: valuation vs sellable liquidity</h2>
<p class="sub">Solana tokens from CoinGecko's top pools by 24h volume. Click a row for details, on-chain red flags and a shareable link.<span class="sorthint"> Click a header to sort.</span></p>
<div class="legendbox"></div>
<p class="note tmcov"></p>
<div class="controls"><input type="text" id="q" aria-label="Search symbol, name or mint" placeholder="Search symbol, name or mint">
<label class="note">Min main-pool TVL $ <input type="number" id="minTvl" aria-label="Minimum main-pool TVL in dollars" value="0" min="0" step="1000" style="width:110px"></label>
<label class="note"><input type="checkbox" id="onlyFlag" aria-label="Show tokens with red flags only"> Red flags only</label><span id="count" class="note"></span></div>
<div class="tablew"><table id="tbl" class="rt"><thead></thead><tbody></tbody></table></div>
<p class="attr">On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a> via the <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko API</a>.</p></section>

<section class="blk" id="history"><p class="eyebrow">Daily history</p><h2>History: how gaps move day to day</h2>
<p class="sub">Every daily run saves a dated CSV in <code>history/</code>. Liquidity that drains while the valuation stays put is the pattern to watch, and numbers that jump wildly are labelled unstable.</p>
<div id="hist"></div></section>

<section class="blk" id="pairs"><p class="eyebrow">Best pair</p><h2>Best pair: where is it cheapest to sell, and is the price real?</h2>
<p class="sub"><b>Top tokens by 24h volume:</b> pools grouped by paired coin (USDC, USDT, SOL, other), and the estimated loss at a size you choose.<br>Information only; it does not change any score.</p>
<div class="snapnote" id="pairsnap"></div><div class="sizebar" id="sizebar"></div><div class="bandkey" id="bandkey"></div><div id="pairsum" class="note"></div><div id="pairool"></div><div id="pairsbox"></div><p class="pmeth" id="pairmeth"></p></section>

<section class="blk" id="method"><p class="eyebrow">Method</p><h2>Methodology and assumptions</h2>__METHOD__</section>

<section class="blk" id="faq"><p class="eyebrow">FAQ</p><h2>FAQ</h2>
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
 return (o&&o.looks_like?'a lookalike of '+o.looks_like+' ':'a lookalike token ')+'('+short(r.main_pool_other_mint)+')';}
function unstSub(r){return unst(r)?'Lowest of '+r.days_seen+' daily readings; the latest is '+usd(r.token_side_reserve_all_pools_usd)+'.':'';}
function usd(v){if(nz(v))return '–';var a=Math.abs(v);
 if(a>=1e12)return '$'+(v/1e12).toFixed(2)+'T';if(a>=1e9)return '$'+(v/1e9).toFixed(2)+'B';if(a>=1e6)return '$'+(v/1e6).toFixed(2)+'M';
 if(a>=1e3)return '$'+(v/1e3).toFixed(1)+'k';if(a>=1)return '$'+v.toFixed(2);if(a===0)return '$0';return '$'+v.toPrecision(3);}
function pct(v){return nz(v)?'–':(v<0.01&&v>0?v.toPrecision(2):v.toFixed(2))+'%';}
function xx(v){if(nz(v))return '–';return v>=1e9?(v/1e9).toFixed(2)+'B×':v>=1e6?(v/1e6).toFixed(2)+'M×':v>=1e4?Math.round(v).toLocaleString('en-US')+'×':v.toFixed(1)+'×';}
function short(m){return m?m.slice(0,4)+'…'+m.slice(-4):'';}
/* lookalike marks: a lookalike's ticker is never shown on its own (quoted, de-emphasised, with a LOOKALIKE badge and the real asset's name);
   the genuine SOL, USDC and USDT carry a checkmark and "Official mint". Driven by LK (the existing detection, capped at 24) and the canonical mints only. */
var OFFICIAL={"SOL": "So11111111111111111111111111111111111111112", "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDT": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"},ISSUER={"SOL": "Solana", "USDC": "Circle", "USDT": "Tether"};
var LKROW={};LK.forEach(function(x){LKROW[x.address]=x;});CASES.forEach(function(c){if(c.lookalike&&!LKROW[c.address]){var q={};for(var k in c.lookalike)q[k]=c.lookalike[k];q.address=c.address;LKROW[c.address]=q;}});
var OFFM={};Object.keys(OFFICIAL).forEach(function(k){OFFM[OFFICIAL[k]]=k;});
/* lkmark:begin */
function lkMark(addr){var l=LKROW[addr];if(l)return {kind:'lookalike',of:l.looks_like,row:l,copy:!(l.letters&&l.letters.length)};var s=OFFM[addr];if(s)return {kind:'official',of:s};return null;}
function offName(s){return ISSUER[s]?ISSUER[s]+' ('+s+')':s;}
function symTxt(addr,sym){var m=lkMark(addr);return m&&m.kind==='lookalike'?'\u201c'+sym+'\u201d ('+(m.copy?'same-name copy':'lookalike')+' of '+m.of+')':sym;}
/* a watchlist entry is not in the day's list, so its mark is built from the entry's own reason (same fields the detection wrote) */
function wlMark(x){var R=x.reason||{};return {kind:'lookalike',of:R.looks_like,row:{address:x.address,letters:R.letters||[],canonical_mint:R.canonical_mint},copy:!(R.letters&&R.letters.length)};}
/* lkmark:end */
function lkHowText(m,addr){if(m.kind==='official')return 'This is the mint CoinGecko lists for '+m.of+' ('+short(addr)+').';var l=m.row,n=(l.letters||[]).length;
 if(m.copy)return 'Its ticker is '+m.of+' in plain letters (no lookalike letters), but its mint is not the one CoinGecko lists for '+m.of+(l.canonical_mint?' ('+short(l.canonical_mint)+')':'')+'. A name is easy to copy, so compare the mint, not the ticker. That is a reason to check the mint, not a verdict on whoever made it.';
 return 'Its ticker reads as '+m.of+', using '+n+' non-Latin lookalike letter'+(n>1?'s':'')+', but its mint is not the one CoinGecko lists for '+m.of+(l.canonical_mint?' ('+short(l.canonical_mint)+')':'')+'. That is a reason to check the mint, not a verdict on whoever made it.';}
/* symbol with its mark: lookalike = quoted ticker + red LOOKALIKE badge (+ "not the official Tether (USDT) token" when o.real); official = ticker + green "Official mint" */
function symEl(addr,sym,o){o=o||{};var m=o.mark||lkMark(addr),w=el('span',undefined,'symw');if(!m){w.appendChild(document.createTextNode(sym));return w;}
 if(m.kind==='official'){w.appendChild(el('span',sym,'symok'));var b=el('span',undefined,'offb');b.title=lkHowText(m,addr);b.appendChild(el('span','\u2713','ic')).setAttribute('aria-hidden','true');b.appendChild(document.createTextNode(' Official mint'));w.appendChild(b);var s0=el('span',' (the official '+offName(m.of)+' mint)','sr');w.appendChild(s0);return w;}
 w.className+=' lkid';var s1=el('span',m.copy?'Same-name copy, not the official '+offName(m.of)+' token. Its ticker is '+m.of+', in plain letters. ':'Lookalike, not the official '+offName(m.of)+' token. Its ticker reads '+m.of+'. ','sr');w.appendChild(s1);
 var q=el('q',sym,'lksym');q.setAttribute('aria-hidden','true');w.appendChild(q);
 var b2=el('span',undefined,'lkb');b2.title=(m.copy?'Same-name copy of ':'Lookalike of ')+m.of+': '+lkHowText(m,addr);var ic=el('span','\u26a0','ic');ic.setAttribute('aria-hidden','true');b2.appendChild(ic);b2.appendChild(document.createTextNode(m.copy?' SAME-NAME COPY':' LOOKALIKE'));b2.appendChild(el('span',' of '+m.of,'lkof')).setAttribute('aria-hidden','true');w.appendChild(b2);
 if(o.real){var r=el('span','not the official '+offName(m.of)+' token','lkreal');r.setAttribute('aria-hidden','true');w.appendChild(r);}return w;}
/* "How we know": a native details, so it opens with Enter/Space or a tap and needs no hover */
function lkHow(addr,only,m0){var m=m0||lkMark(addr);if(!m||(only&&m.kind!==only))return null;var d=el('details',undefined,'lkhow');d.appendChild(el('summary','How we know'));d.appendChild(el('p',lkHowText(m,addr)));return d;}
function titleEl(tag,c,cls){var h=el(tag,undefined,cls);h.appendChild(symEl(c.address,c.symbol||short(c.address),{real:1}));if(c.name&&c.name!==c.symbol){var m=lkMark(c.address),n=el('span',undefined,'tname');n.appendChild(document.createTextNode(' \u00b7 '));if(m&&m.kind==='lookalike')n.appendChild(el('q',c.name,'lksym'));else n.appendChild(document.createTextNode(c.name));h.appendChild(n);}return h;}
/* footer: the template separates its notes with <br>; give each its own paragraph and set the keys-and-plans note apart (content unchanged) */
(function(){var f=document.querySelector('footer');if(!f)return;var parts=f.innerHTML.split(/<br\s*\/?>/i);if(parts.length<2)return;f.textContent='';parts.forEach(function(h){var p=document.createElement('p');p.innerHTML=h;if(/^\s*<b>Keys and plans/.test(h))p.className='fkeys';f.appendChild(p);});})();
/* a click or key inside "How we know" must not also open the row's drawer */
document.addEventListener('click',function(e){if(e.target.closest&&e.target.closest('.lkhow'))e.stopPropagation();},true);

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
function labelize(t){t.setAttribute('role','table');Array.prototype.forEach.call(t.querySelectorAll('thead,tbody'),function(g){g.setAttribute('role','rowgroup');});Array.prototype.forEach.call(t.querySelectorAll('tr'),function(r){r.setAttribute('role','row');});Array.prototype.forEach.call(t.querySelectorAll('th'),function(h){h.setAttribute('role','columnheader');});Array.prototype.forEach.call(t.querySelectorAll('td'),function(d){d.setAttribute('role','cell');});var hs=Array.prototype.map.call(t.querySelectorAll('thead th'),function(h){return h.textContent;});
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
 var c=CASES[0];if(c)item(1,'#token='+c.address,symTxt(c.address,c.symbol)+': '+usd(c.valuation_usd)+' on paper, '+poolsTxt(c)+' in its pools'+(unst(c)?' (UNSTABLE)':''),'Open the token card: numbers, red flags, history, share link.');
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
function tmMini(res){var w=el('span',undefined,'tmwrap');var s=res.scored?el('span',TMGLYPH[res.level]+' '+res.score+'/100 \u00b7 ','tmini '+res.level):el('span','Not scored','tmini ns');if(res.scored)s.appendChild(el('span',res.band,'tmbn'));
 s.title=res.scored?BANDNOTE:'Not scored: this token is not in the daily snapshot, or has too little data.';s.setAttribute('aria-label',res.scored?'Liquidity trust '+res.score+' out of 100, '+res.band+(res.unchecked?', unchecked on-chain':''):'Liquidity trust not scored');w.appendChild(s);
 if(res.unchecked){var u=el('span','\u25CB unchecked','tmini unck');u.title='Unchecked: the score exists, but the on-chain checks were not run, so it cannot exceed '+UNCHECKED_CAP+'.';w.appendChild(u);}return w;}
function tmLegend(){var p=el('p',undefined,'tmleg');var a=el('span','\u25CB unchecked','tmini unck');var b=el('span','Not scored','tmini ns');
 p.appendChild(a);p.appendChild(document.createTextNode(' = the token has a score, but the on-chain checks (mint and freeze authority, top holders) were not run, so it is capped at '+UNCHECKED_CAP+'. '));p.appendChild(b);
 p.appendChild(document.createTextNode(' = the token is not in the daily snapshot (or has too little data), so there is no score.'));return p;}
function poolSrcTxt(s){return {coingecko_top:'CoinGecko\u2019s top pool',real_liquidity:'Replaced CoinGecko\u2019s top pool (it looked fake) with the pool holding the most real SOL, USDC or USDT liquidity',lookup_failed:'CoinGecko\u2019s top pool (the check for a better one failed, so it was kept)',fragmented_kept:'CoinGecko\u2019s top pool (real liquidity is split over many pools, so no pool was swapped in)'}[s]||'\u2013';}
function estNote(res,r){if(!res||!res.scored||!ESTABLISHED[r.address])return '';var neg=res.items.filter(function(i){return i.points<0;});if(!neg.length)return '';
 var sym=symTxt(r.address,r.symbol||short(r.address));var s=sym+' scores '+res.score+', not 100: '+neg.map(function(i){return i.label.toLowerCase()+' \u2212'+(-i.points);}).join(', ')+'. These describe its main pool in this snapshot, not '+sym+' itself.';
 var clean=Object.keys(ESTABLISHED).map(function(m){return ROWBY[m];}).filter(function(o){if(!o||o.address===r.address)return false;var q=trustFor(o);return q.scored&&!q.items.some(function(i){return i.points<0;});});
 if(clean.length)s+=' '+clean.map(function(o){return symTxt(o.address,o.symbol)+' scores '+trustFor(o).score;}).join(' and ')+', because '+(clean.length>1?'their main pools have':'its main pool has')+' none of these deductions.';return s;}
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
 groups.forEach(function(g){var c=g.main;var d=el('div',undefined,'case');d.appendChild(titleEl('h3',c));d.appendChild(el('div',c.address,'mint'));
  if((c.symbol||'').toUpperCase()==='MONERO')d.appendChild(el('div','An unrelated Solana token that shares the name \u201cMONERO\u201d; not Monero (XMR) itself.','note'));
  if(c.lookalike){var L=c.lookalike;d.appendChild(el('div',(L.letters&&L.letters.length?'How we know: ticker reads as '+L.looks_like+' but uses '+L.letters.length+' non-Latin lookalike letters':'How we know: same ticker as '+L.looks_like+', but a different mint')+'. Canonical '+L.looks_like+' mint on CoinGecko: '+short(L.canonical_mint)+'.','note'));}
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

/* hero: the headline case and three snapshot facts, read from the payload (nothing hard-coded) */
(function(){var box=$('herogap'),hs=$('hstats');if(!box)return;
 if(meta.mode==='test'||meta.mode==='demo'){var mp=el('span',meta.mode==='test'?'\u25B2 Test mode: synthetic data':'\u25B2 Demo: recorded data, not live','pill b-moderate');mp.style.marginLeft='0';var mt=document.querySelector('.hero .meta');if(mt)mt.appendChild(mp);}
 function stat(v,l,href){var a=el(href?'a':'div',undefined,'hstat');if(href)a.href=href;a.appendChild(el('b',v));a.appendChild(el('span',l));hs.appendChild(a);}
 stat((sum.gap_over||0)+' of '+(sum.tokens||0),'tokens valued at more than '+meta.gap_flag+'\u00d7 the token in their pools','#gaps');
 stat((sum.loss10k_over||0)+' of '+(sum.with_loss||0),'lose more than '+meta.loss_flag+'% selling $10k','#gaps');
 var w0=WAL[0];if(w0&&!nz(w0.paper_usd)&&!nz(w0.pocket_usd))stat(usd(w0.paper_usd)+' \u2192 '+usd(w0.pocket_usd),(w0.label||short(w0.owner))+': paper value vs what its pools could pay','#wallet');
 else stat(nz(sum.median_loss_10k)?'\u2013':pct(sum.median_loss_10k),'median estimated loss on a $10k sale','#gaps');
 var c=CASES[0];
 if(!c||nz(c.valuation_usd)){var e=el('div',undefined,'empty');e.appendChild(el('span','\u25CB','eico'));e.appendChild(el('b','No headline case in this snapshot'));e.appendChild(el('span','No token crossed the case-file bar (valuation of $1M or more and a gap above 1,000\u00d7). The table below still ranks every token.'));box.appendChild(e);return;}
 var paper=c.valuation_usd,pocket=unst(c)?c.reserve_min:c.token_side_reserve_all_pools_usd;
 var top=el('div',undefined,'hg-top');var nm=el('div');nm.appendChild(el('p','Headline case','hg-k'));var t=titleEl('p',c,'hg-name');t.appendChild(el('small',short(c.address)));nm.appendChild(t);var hw=lkHow(c.address);if(hw)nm.appendChild(hw);top.appendChild(nm);top.appendChild(tmMini(trustFor(c)));box.appendChild(top);
 var rws=el('div',undefined,'hg-rows');
 function row(k,sub,val,cls){var r=el('div',undefined,'hg-row');var l=el('div',undefined,'lbl');var kb=el('b');kb.appendChild(el('i',undefined,'dbkey '+cls));kb.appendChild(document.createTextNode(k));l.appendChild(kb);l.appendChild(document.createTextNode(sub));r.appendChild(l);var n=el('div',undefined,'hg-num');n.appendChild(vlink(gtToken(c.address),val));r.appendChild(n);rws.appendChild(r);}
 row('On paper',c.valuation_basis==='fdv'?'FDV':'market cap',usd(paper),'paper');
 var share=(pocket>0&&paper>0)?100*pocket/paper:0;
 row('In its pools',unst(c)?'lowest daily reading':'token held, all pools',poolsTxt(c),'pocket');
 box.appendChild(rws);
 if(unst(c)){var un=el('div',undefined,'hg-unst');un.appendChild(flagChip('UNSTABLE'));un.appendChild(el('span',unstSub(c)+' Daily readings ranged '+usd(c.reserve_min)+' to '+usd(c.reserve_max)+'.'));box.appendChild(un);}
 /* dumbbell on a log axis: two dots joined by the gap. Dots, not bars, because a log scale has no zero, so a bar's length would mean nothing */
 var E=Math.max(3,Math.ceil(Math.log10(Math.max(paper,10))/3-0.01)*3);function lq(v){return Math.max(0,Math.min(100,100*Math.log10(Math.max(v,1))/E));}
 var fig=el('figure',undefined,'dumb');fig.setAttribute('role','img');fig.setAttribute('aria-label','Log scale: in its pools '+poolsTxt(c)+', on paper '+usd(paper)+', '+gapTxt(c)+' apart');
 var gl=el('p',undefined,'db-gap');gl.appendChild(el('b',gapTxt(c)));gl.appendChild(document.createTextNode(unst(c)?' apart, depending on the daily reading':' apart'));fig.appendChild(gl);
 var tr=el('div',undefined,'db-track');var xa=lq(pocket),xb=lq(paper);
 var seg=el('span',undefined,'db-seg');seg.style.left=xa+'%';seg.style.width=Math.max(0,xb-xa)+'%';tr.appendChild(seg);
 [['pocket',xa,'pools'],['paper',xb,'paper']].forEach(function(d){var dot=el('span',undefined,'db-dot '+d[0]);dot.style.left=d[1]+'%';tr.appendChild(dot);var lab=el('span',d[2],'db-lab '+d[0]+(d[1]<8?' l':d[1]>92?' r':''));lab.style.left=d[1]+'%';tr.appendChild(lab);});
 fig.appendChild(tr);
 var axis=el('div',undefined,'hg-axis');for(var e=0;e<=E;e+=3){var tk=el('span',['$1','$1k','$1M','$1B','$1T','$1Q'][e/3]);tk.style.left=(100*e/E)+'%';axis.appendChild(tk);}fig.appendChild(axis);box.appendChild(fig);
 box.appendChild(el('p','Log scale: each mark is 1,000\u00d7 the last. On a straight scale the pool dot would sit '+(share<0.01?'under 0.01%':share.toFixed(2)+'%')+' of the way to the paper dot, too close to zero to see.','hg-scale'));
 var g=el('div',undefined,'hg-gap');var g1=el('div');g1.appendChild(el('b',gapTxt(c)));g1.appendChild(el('span','paper valuation vs the token in its pools'));g.appendChild(g1);
 var g2=el('div');var L=c.sell_10k_loss_pct_main;if(nz(L)){g2.appendChild(el('b','\u2013'));g2.appendChild(el('span','loss on a $10k sale: not estimated'));}
 else{var bd=pmBand(L);var lb=el('b',undefined,'b-'+bd.key);lb.appendChild(el('span',pct(L),'hl'));g2.appendChild(lb);var sp=el('span','estimated loss selling $10k ');sp.appendChild(el('span',bd.label,'sband b-'+bd.key));g2.appendChild(sp);}
 g.appendChild(g2);box.appendChild(g);
 var f=el('div',undefined,'hg-foot');f.appendChild(el('span','Snapshot '+dubai(meta.generated).split(',')[0]+' \u00b7 every number links to GeckoTerminal'));var ob=el('button','Open the case \u2192','ghost');ob.type='button';ob.addEventListener('click',function(){openToken(c.address);});f.appendChild(ob);box.appendChild(f);})();
/* stats */
(function(){var g=$('cards');function card(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v));c.appendChild(el('span',l));g.appendChild(c);}
 card(String(sum.tokens||0),'Solana tokens analysed');card(String(sum.gap_over||0),'valued at more than '+meta.gap_flag+'× their token-side liquidity');
 card(String(sum.loss10k_over||0)+' of '+(sum.with_loss||0),'where a $10k sale is estimated to lose more than '+meta.loss_flag+'%');
 card(nz(sum.median_loss_10k)?'–':pct(sum.median_loss_10k),'median estimated loss on a $10k sale');card(String(LK.length),'lookalike or same-ticker tokens detected');card(NCHK+' of '+rows.length,'tokens got on-chain checks (mint/freeze, holders) this run');})();
/* lookalike table */
(function(){var th=document.querySelector('#lktbl thead'),tb=document.querySelector('#lktbl tbody');var tr=el('tr');
 [['Ticker shown','l'],['Mint','l'],['Valuation',''],['Token in pools',''],['Gap',''],['Liquidity trust','l w'],['On-chain red flags','l w']].forEach(function(h){tr.appendChild(el('th',h[0],h[1]));});th.appendChild(tr);
 var list=LK.slice().sort(function(a,b){return (b.severity-a.severity)||((b.valuation_usd||0)-(a.valuation_usd||0));});
 if(!list.length){$('lktblw').hidden=true;$('lkempty').hidden=false;var lke=$('lkempty');lke.textContent='';var lki=el('span','\u25cb','ic');lki.setAttribute('aria-hidden','true');lke.appendChild(lki);lke.appendChild(el('b','No lookalikes this run: '));lke.appendChild(document.createTextNode('none among today\u2019s top '+rows.length+' by volume.'));}  /* 11 Dec: no empty table headers */
 list.forEach(function(x){var r=el('tr',undefined,'clickable');r.tabIndex=0;r.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(x.address);});
  var c0=el('td',undefined,'l');var cb=el('b');cb.appendChild(symEl(x.address,x.symbol,{real:1}));c0.appendChild(cb);c0.appendChild(el('small','reads as '+x.looks_like+' · '+x.level,'lklvl'));var hw=lkHow(x.address);if(hw)c0.appendChild(hw);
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
   display only (never in LKSET, never scored). Loaded from lookalike_watchlist.json by page.render. Marked like every other lookalike
   (a quoted ticker, a badge, "not the official X token", the short mint, "How we know"); a plain-letter copy says SAME-NAME COPY.
   Wording is what happened ("detected", "seen", "in the top 60"), never "flagged". No run total ("of T"): it would go stale on quiet days. */
function wlRuns(n,days){var t=n+' published run'+(n===1?'':'s'),d=(days||[]).length;if(d>1)t+=' over '+d+' days ('+dshort(days[0])+' \u2013 '+dshort(days[d-1])+')';else if(d===1&&n>1)t+=' on '+dshort(days[0]);return t;}
(function(){var W=P.watchlist||[];if(!W.length)return;var box=$('lkwatch');box.hidden=false;
 var hd=el('div',undefined,'wl-head');hd.appendChild(el('h3','Watchlist: detected as lookalikes on earlier runs'));hd.appendChild(el('span','Archived figures','wl-tag'));box.appendChild(hd);
 box.appendChild(el('p','Lookalikes detected on earlier published runs, kept here with when and why so they stay visible after they drop out of the top 60. The figures are from the last published page that detected them, not today; they are not refreshed and do not count toward any score.','sub'));
 var list=el('div',undefined,'wlist');box.appendChild(list);
 W.forEach(function(x){var R=x.reason||{},C=x.case||{},m=wlMark(x),card=el('article',undefined,'wl');
  var top=el('div',undefined,'wl-top');var sw=symEl(x.address,R.symbol||'?',{mark:m,real:1});var tb=el('b');tb.appendChild(sw);top.appendChild(tb);
  var again=!!LKSET[x.address];top.appendChild(el('span',(again?'\u25cf Detected as a lookalike again in this run':'\u25cb Not detected as a lookalike in this run'),'wl-st'+(again?' on':'')));card.appendChild(top);
  var mr=el('div',undefined,'wl-mint');mr.appendChild(el('span','Mint ','k'));var ml=vlink(gtToken(x.address),short(x.address));ml.className+=' mono';ml.title='Full mint '+x.address+' (verify on GeckoTerminal)';mr.appendChild(ml);card.appendChild(mr);
  var hw=lkHow(x.address,'lookalike',m);if(hw)card.appendChild(hw);
  if(R.letters&&R.letters.length){var ld=el('details',undefined,'lkl');ld.appendChild(el('summary','Which letters?'));ld.appendChild(el('div',R.letters.join(' \u00b7 '),'lkletters'));card.appendChild(ld);}
  var g=el('div',undefined,'wl-grid');
  var c2=el('div',undefined,'wl-c'),n=x.published_runs_flagged||0,inTop=(x.in_top_runs===undefined?n:x.in_top_runs),out=(x.outside_top_runs||[]);c2.appendChild(el('h4','Seen'));
  if(out.length){if(inTop>0)c2.appendChild(el('p','Detected as a lookalike in the top 60 on '+wlRuns(inTop,null)));
   out.forEach(function(q){var d=new Date(String(q).replace(' ','T')+':00Z');c2.appendChild(el('p','Detected as a lookalike on '+d.getUTCDate()+' '+MON[d.getUTCMonth()]+' through the extra USDT/USDC pool search, outside that run\u2019s top 60'));});}
  else c2.appendChild(el('p','In the top 60 on '+wlRuns(n,x.flagged_on)+', detected as a lookalike each time'));
  c2.appendChild(el('p','First seen: '+dubai(x.first_flagged_utc)));c2.appendChild(el('p','Last seen: '+dubai(x.last_flagged_utc)));g.appendChild(c2);
  var c3=el('div',undefined,'wl-c');c3.appendChild(el('h4','Why'));var wp=el('p'),wy=x.why||'',wk='The ticker '+(R.symbol||'');
  if(R.symbol&&wy.indexOf(wk)===0){wp.appendChild(document.createTextNode('The ticker '));var wq=el('q',R.symbol,'lksym');wq.setAttribute('aria-hidden','true');wp.appendChild(wq);wp.appendChild(el('span',' (the ticker shown)','sr'));wp.appendChild(document.createTextNode(wy.slice(wk.length)));}else wp.appendChild(document.createTextNode(wy));
  c3.appendChild(wp);g.appendChild(c3);
  var c4=el('div',undefined,'wl-c');c4.appendChild(el('h4','Last figures'));var st=el('div',undefined,'wl-stats');
  [['Valuation',usd(C.valuation_usd)],['Token in pools',usd(C.token_side_reserve_all_pools_usd)],['Gap',xx(C.gap_ratio)]].forEach(function(q){var d=el('div');d.appendChild(el('small',q[0]));d.appendChild(el('b',q[1]));st.appendChild(d);});c4.appendChild(st);
  var lv=/^Lower/.test(C.trust_band||'')?'green':/^Mixed/.test(C.trust_band||'')?'amber':'red';var tm=el('p',undefined,'wl-trust');tm.appendChild(el('span',TMGLYPH[lv]+' '+C.trust_score+'/100 \u00b7 '+C.trust_band,'tmini '+lv));
  if((C.red_flags||[]).length)tm.appendChild(el('span',C.red_flags.length+' red flag'+(C.red_flags.length>1?'s':''),'wl-rf'));c4.appendChild(tm);
  c4.appendChild(el('p','As of '+dubai(C.as_of_utc),'wl-asof'));g.appendChild(c4);card.appendChild(g);list.appendChild(card);});
 var sizes=(W[0]&&W[0].top_sizes)||[60],small=sizes.filter(function(z){return z<60;});
 var cv=el('p',undefined,'lkcover');var ci=el('span','\u24d8','ic');ci.setAttribute('aria-hidden','true');cv.appendChild(ci);
 cv.appendChild(document.createTextNode('We only check the top 60 tokens by 24h volume each run, plus a pool search for USDT and USDC, so lookalikes outside both are not covered.'+(small.length?' ('+small.join(' or ')+' tokens were on the list on some of the earlier runs.)':'')));box.appendChild(cv);})();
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
 list.forEach(function(r){var tr=el('tr',undefined,'clickable');tr.tabIndex=0;tr.addEventListener('click',function(e){if(e.target.tagName!=='A')openToken(r.address);});
  COLS.forEach(function(c){var v=r[c[0]],td=el('td',undefined,c[2]);if(c[0]==='_tm'){td.appendChild(tmMini(r._tmres));var tt=TRUST[r.address];var nrf=(tt&&tt.red_flags||[]).length;
    if(r.flags||nrf){var fd=el('details',undefined,'rowflags');fd.appendChild(el('summary','Flags ('+((r.flags?r.flags.split(' | ').length:0)+(nrf?1:0))+')'));var fl=el('div',undefined,'fl');flagsCell(fl,r.flags);if(nrf)fl.appendChild(el('span',nrf+' on-chain red flag'+(nrf>1?'s':''),'flag r'));fd.appendChild(fl);fd.addEventListener('click',function(e){e.stopPropagation();});td.appendChild(fd);}}
   else if(c[0]==='symbol'){var sb=el('b');sb.appendChild(symEl(r.address,r.symbol,{real:1}));td.appendChild(sb);td.appendChild(el('small',(r.name&&r.name!==r.symbol?r.name:short(r.address))));var hw=lkHow(r.address,'lookalike');if(hw)td.appendChild(hw);}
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
 if(!document.querySelector('#gaps .tmleg'))document.querySelector('#gaps .tablew').appendChild(tmLegend());labelize(document.getElementById('tbl'));Array.prototype.forEach.call(document.querySelectorAll('#tbl thead th'),function(h,i){h.tabIndex=0;if(COLS[i]&&COLS[i][0]===sortKey)h.setAttribute('aria-sort',sortDir<0?'descending':'ascending');else h.removeAttribute('aria-sort');});$('count').textContent=list.length+' of '+rows.length+' shown';
 if(!list.length){var er=el('tr',undefined,'emptyrow');var etd=el('td');etd.colSpan=COLS.length;var ed=el('div',undefined,'empty');ed.appendChild(el('span','\u2205','eico'));ed.appendChild(el('b','No tokens match these filters'));ed.appendChild(el('span',rows.length?'Try a shorter search, a lower minimum TVL, or untick \u201cRed flags only\u201d.':'This snapshot has no tokens.'));var eb=el('button','Clear filters','ghost');eb.type='button';eb.addEventListener('click',function(){$('q').value='';$('minTvl').value='0';$('onlyFlag').checked=false;render();});ed.appendChild(eb);etd.appendChild(ed);er.appendChild(etd);tb.appendChild(er);}}
['q','minTvl','onlyFlag'].forEach(function(id){$(id).addEventListener('input',render);});render();
/* sparkline */
/* one small log-scale line per question: direct labels on the first and last points, two labelled gridlines, no legend */
function miniLine(series,key,fmt,label){var pts=(series||[]).filter(function(p){return !nz(p[key])&&p[key]>0;}).slice().sort(function(a,b){return a.date<b.date?-1:1;});
 var fig=el('figure',undefined,'mchart');var cap=el('figcaption');fig.appendChild(cap);
 if(!pts.length){cap.appendChild(el('b',label+': no readings yet'));fig.appendChild(el('p','A point is added after each daily run.','note'));return fig;}
 var a=pts[0],z=pts[pts.length-1],A=a[key],Z=z[key];
 if(pts.length<2){cap.appendChild(el('b',label+': '+fmt(Z)));cap.appendChild(el('span',' \u00b7 one reading so far ('+dshort(z.date)+'). A point is added each day.'));}
 else{var vs=pts.map(function(p){return p[key];});var hi=Math.max.apply(null,vs),lo=Math.min.apply(null,vs);var r=Z/A;
  var t=hi/lo>=10&&Math.max(r,1/r)<hi/lo/3?'swung '+xx(hi/lo)+' between runs':(r<0.8?((1-r)>=0.995?'fell more than 99%':'fell '+Math.round(100*(1-r))+'%'):(r>1.25?(r>=10?'rose '+xx(r):'rose '+Math.round(100*(r-1))+'%'):'held steady'));
  cap.appendChild(el('b',label+' '+t));cap.appendChild(el('span',' \u00b7 '+fmt(A)+' on '+dshort(a.date)+' \u2192 '+fmt(Z)+' on '+dshort(z.date)+(t.indexOf('swung')===0?' (range '+fmt(lo)+' to '+fmt(hi)+')':'')));}
 var W=288,H=134,L=8,R=8,T=22,B=34;var NS='http://www.w3.org/2000/svg';var svg=document.createElementNS(NS,'svg');svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('width','100%');svg.setAttribute('role','img');
 svg.setAttribute('aria-label',cap.textContent);
 function S(tg,at,tx){var e=document.createElementNS(NS,tg);for(var k in at)e.setAttribute(k,at[k]);if(tx!==undefined)e.textContent=tx;svg.appendChild(e);return e;}
 var lv=pts.map(function(p){return Math.log10(p[key]);});var mn=Math.min.apply(null,lv),mx=Math.max.apply(null,lv);var padded=false;if(mx-mn<0.3){var mid=(mx+mn)/2;mn=mid-0.5;mx=mid+0.5;padded=true;}
 var X0=L+62,X1=W-R-62;function X(i){return pts.length<2?W/2:X0+i*(X1-X0)/(pts.length-1);}function Y(v){return T+(H-T-B)*(1-(Math.log10(v)-mn)/(mx-mn));}
 /* two dotted guides at the lowest and highest reading; the values themselves are written on the points */
 (pts.length<2||padded?[]:[mn,mx]).forEach(function(e){var y=T+(H-T-B)*(1-(e-mn)/(mx-mn));S('line',{x1:X0-6,x2:X1+6,y1:y,y2:y,'class':'grid'});});
 if(pts.length>1)S('path',{d:pts.map(function(p,i){return (i?'L':'M')+X(i).toFixed(1)+' '+Y(p[key]).toFixed(1);}).join(' '),'class':'ln'});
 pts.forEach(function(p,i){S('circle',{cx:X(i),cy:Y(p[key]),r:(i===0||i===pts.length-1)?4:3,'class':'pt'});});
 /* direct labels: first point on its left, last on its right (the line never runs through them); the lowest and highest
    readings in between above a peak or below a valley */
 if(pts.length<2)S('text',{x:X(0),y:Y(A)-10,'text-anchor':'middle','class':'vl'},fmt(A));
 else{S('text',{x:X(0)-9,y:Y(A)+4,'text-anchor':'end','class':'vl'},fmt(A));S('text',{x:X(pts.length-1)+9,y:Y(Z)+4,'text-anchor':'start','class':'vl'},fmt(Z));
  var iH=lv.indexOf(Math.max.apply(null,lv)),iL=lv.indexOf(Math.min.apply(null,lv));
  [iH,iL].forEach(function(i,k){if(i<=0||i>=pts.length-1||(k===1&&i===iH))return;var v=pts[i][key];if(fmt(v)===fmt(A)&&fmt(v)===fmt(Z))return;S('text',{x:X(i),y:k===0?Y(v)-10:Y(v)+17,'text-anchor':'middle','class':'vl'},fmt(v));});}
 S('text',{x:X(0),y:H-3,'text-anchor':'middle','class':'ax'},dshort(a.date));if(pts.length>1)S('text',{x:X(pts.length-1),y:H-3,'text-anchor':'middle','class':'ax'},dshort(z.date));
 fig.appendChild(svg);if(pts.length>1&&!padded)fig.appendChild(el('p','Log scale (equal steps are equal multiples). Dotted lines: lowest and highest reading.','mnote'));return fig;}
function spark(series,key){return miniLine(series,key==='gap'?'gap':'reserve',key==='gap'?xx:usd,key==='gap'?'Gap':'Token in pools');}
/* history section */
(function(){var box=$('hist');var ds=DAYS.slice();if(!ds.length){Object.keys(HIST).forEach(function(m){HIST[m].forEach(function(p){if(ds.indexOf(p.date)<0)ds.push(p.date);});});ds.sort();}
 box.appendChild(el('p','Daily runs recorded: '+(ds.length?ds.length+' ('+ds.map(dshort).join(', ')+')':'none yet')+'.','note'));
 var pick=[],seen={};CASES.concat(LK).forEach(function(c){if(!seen[c.address]&&HIST[c.address]&&pick.length<6){seen[c.address]=1;pick.push({label:c.symbol+' '+short(c.address),pts:HIST[c.address]});}});
 /* a line needs two points: chart only tokens with 2 or more daily readings, and say how many are still waiting for a second */
 function nr(h){return (h||[]).filter(function(p){return !nz(p.reserve)&&p.reserve>0;}).length;}
 var one=0,seen2={};pick=[];CASES.concat(LK).forEach(function(c){var h=HIST[c.address];if(seen2[c.address]||!h)return;seen2[c.address]=1;if(nr(h)<2){one++;return;}if(pick.length<6)pick.push({label:c.symbol+' '+short(c.address),addr:c.address,sym:c.symbol,pts:h});});
 if(ds.length&&!pick.length)box.appendChild(el('p','No case-file or lookalike token has two daily readings yet, so there is no line to draw. Charts appear after the next run.','note'));
 if(pick.length&&ds.length){var hg=el('div',undefined,'hgrid');box.appendChild(el('h3','Is the money in their pools draining? One chart per case-file and lookalike token with two or more daily readings'));pick.forEach(function(s){var c=el('div',undefined,'hcard');var hn=el('div',undefined,'hname');hn.appendChild(symEl(s.addr,s.sym));hn.appendChild(document.createTextNode(' '+short(s.addr)));c.appendChild(hn);c.appendChild(miniLine(s.pts,'reserve',usd,'Token in pools'));
  var v=s.pts.filter(function(p){return !nz(p.valuation);}).sort(function(a,b){return a.date<b.date?-1:1;});if(v.length)c.appendChild(el('p','Headline valuation '+(v.length>1?usd(v[0].valuation)+' \u2192 '+usd(v[v.length-1].valuation):usd(v[0].valuation))+'.','note'));hg.appendChild(c);});box.appendChild(hg);if(one)box.appendChild(el('p',one+' more case-file or lookalike token'+(one>1?'s have':' has')+' only one daily reading so far; '+(one>1?'their charts appear':'its chart appears')+' after the next run.','note'));}
 var unst=rows.concat(LK).filter(function(r){return r.unstable;});var useen={};unst=unst.filter(function(r){if(useen[r.address])return false;useen[r.address]=1;return true;});
 if(unst.length){var h=el('div',undefined,'honest');h.appendChild(el('b','Honest note on unstable numbers. '));
  h.appendChild(document.createTextNode('CoinGecko reports pool liquidity in dollars, and for thin or self-paired pools that dollar value comes from the token\u2019s own price. When a token\u2019s pools are priced against another lookalike token, one day\u2019s reading can jump by a factor of a million and drop back the next day. We do not hide those days. We label the number UNSTABLE or CIRCULAR TVL, show the full range, and rank the case file by gaps that held on two or more days. Unstable this run: '));
  unst.slice(0,6).forEach(function(r,i){if(i)h.appendChild(document.createTextNode(' · '));h.appendChild(symEl(r.address,r.symbol));h.appendChild(document.createTextNode(' '+short(r.address)+' ('+(r.unstable_reasons||[]).join('; ')+')'));});
  h.appendChild(document.createTextNode('.'));box.appendChild(h);}
 /* the gap's own change since the previous day, from the same two daily runs the liquidity change compares (the last two recorded days):
    the token's gap in this day's history file vs its gap in the previous day's. Shown only when both readings exist and the previous gap is above 0. */
 function gapChgTxt(r){if(DAYS.length<2)return '';var hs=HIST[r.address]||[],pd=DAYS[DAYS.length-2],cd=DAYS[DAYS.length-1],pg=null,cg=null;
  hs.forEach(function(q){if(q.date===pd)pg=q.gap;if(q.date===cd)cg=q.gap;});
  if(nz(pg)||!(pg>0)||nz(cg))return '';var c=100*(cg-pg)/pg;if(pct(Math.abs(c))==='0.00%')return '\u00a0(unchanged since the previous\u00a0run)';
  return '\u00a0('+(c>0?'up\u00a0':'down\u00a0')+pct(Math.abs(c))+' since the previous\u00a0run)';}
 /* non-breaking spaces keep the bracket with the gap, "up"/"down" with its percentage, and "previous run" together;
    the other spaces may wrap on narrow phones. */
 /* a gap under 0.05 would print as "0.0×", which reads as no gap at all; say "<0.1×" instead (this list only) */
 function gapNowTxt(v){return !nz(v)&&v>=0&&v<0.05?'<0.1×':xx(v);}
 /* the heading says "drops", so only tokens whose token-side liquidity fell are listed (on a quiet day the 8 biggest changes can include rises) */
 var movers=rows.filter(function(r){return !nz(r.liq_change_pct_vs_prev_snapshot)&&r.liq_change_pct_vs_prev_snapshot<0;}).sort(function(a,b){return a.liq_change_pct_vs_prev_snapshot-b.liq_change_pct_vs_prev_snapshot;}).slice(0,8);
 if(movers.length){box.appendChild(el('h3','Biggest liquidity drops since the previous day'));var ul=el('ul');movers.forEach(function(r){var li=el('li');li.appendChild(symEl(r.address,r.symbol));li.appendChild(document.createTextNode(': token-side liquidity '+pct(r.liq_change_pct_vs_prev_snapshot)+', gap now '+gapNowTxt(r.gap_ratio)+gapChgTxt(r)+(r.unstable?' (unstable)':'')));ul.appendChild(li);});box.appendChild(ul);}
 else if(rows.some(function(r){return !nz(r.liq_change_pct_vs_prev_snapshot);})){box.appendChild(el('p','No token\u2019s token-side liquidity fell since the previous day.','note'));}
 else{box.appendChild(el('p','Day-over-day changes appear once two daily runs exist. Click any token to see its gap and liquidity trend.','note'));}})();
/* token drawer */
function openToken(m){var r=null,i;for(i=0;i<rows.length;i++)if(rows[i].address===m)r=rows[i];var lk=null;for(i=0;i<LK.length;i++)if(LK[i].address===m)lk=LK[i];
 if(!r&&lk)r=lk;if(!r){var q=$('dpanel');q.textContent='';var qc=el('button','Close','ghost');qc.addEventListener('click',closeDrawer);q.appendChild(qc);var qd=el('div',undefined,'dmiss');qd.appendChild(el('span','\u25CB','eico'));qd.appendChild(el('h2','Not in this snapshot'));qd.appendChild(el('div',m,'mono'));qd.appendChild(el('p','This mint is not among the '+rows.length+' tokens or '+LK.length+' lookalikes in this snapshot, so there is nothing to show. That says nothing good or bad about it.','note'));var ql=el('p',undefined,'note');ql.appendChild(link(gtToken(m),'Open it on GeckoTerminal'));qd.appendChild(ql);q.appendChild(qd);$('drawer').style.display='block';return;}var p=$('dpanel');p.textContent='';var close=el('button','Close','ghost');close.style.float='right';close.addEventListener('click',closeDrawer);p.appendChild(close);
 p.appendChild(titleEl('h2',r));p.appendChild(el('div',r.address,'mono'));{var ho=lkHow(r.address,'official');if(ho)p.appendChild(ho);}p.appendChild(tmMeter(trustFor(r),{chips:4}));var oc2=outChips(r.address);if(oc2)p.appendChild(oc2);
 var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper'));var ab=el('b');ab.appendChild(vlink(gtToken(m),usd(r.valuation_usd)));a.appendChild(ab);
 var b=el('div',undefined,'pocket');b.appendChild(el('small',unst(r)?'Token in all pools (lowest daily reading)':'Token in all pools'));var bb=el('b');bb.appendChild(vlink(gtToken(m),poolsTxt(r)));b.appendChild(bb);if(unst(r))b.appendChild(el('small',unstSub(r),'rng'));pv.appendChild(a);pv.appendChild(b);p.appendChild(pv);rangeNote(r,p);redFlags(m,p);
 var kv=el('div',undefined,'kv');function k(n,v){kv.appendChild(el('div',n));kv.appendChild(el('div',v));}
 k('Gap (valuation ÷ token in pools)',gapTxt(r));k('Est. loss selling $1k',pct(r.sell_1k_loss_pct_main));k('Est. loss selling $10k',pct(r.sell_10k_loss_pct_main));
 k('Valuation basis',r.valuation_basis||'–');k('Price',usd(r.price_usd));function kl(n,href,v){kv.appendChild(el('div',n));var d=el('div');if(href&&v!=='–')d.appendChild(vlink(href,v));else d.textContent=v;kv.appendChild(d);}
 kl('Main pool TVL',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_tvl_usd));var olk2=otherLk(r);kl(olk2?'Main pool other side: '+olk2.replace(/^a /,'')+', no real value':'Main pool other side',r.main_pool&&gtPool(r.main_pool),usd(r.main_pool_quote_side_usd));
 kl('24h volume',r.main_pool&&gtPool(r.main_pool),usd(r.volume_24h_usd));k('Main DEX',r.main_dex||'–');if(r.main_pool_source)k('How we picked the pool',poolSrcTxt(r.main_pool_source));k('Pool age (days)',nz(r.pool_age_days)?'–':String(r.pool_age_days));k('Model',r.model_note||'–');p.appendChild(kv);if(ESTABLISHED[r.address])p.appendChild(el('p','The gap is not meaningful for reference assets (SOL, USDC, USDT).','note gapref'));
 if(r.flags){var f=el('p');flagsCell(f,r.flags);p.appendChild(f);}
 if(lk){p.appendChild(el('p','How we know: it reads as '+lk.looks_like+' ('+lk.level+'). Canonical mint per CoinGecko: '+lk.canonical_mint+'.'+(lk.letters&&lk.letters.length?' Letters: '+lk.letters.join(', '):''),'note'));}
 var hs=HIST[m]||[];var hr=hs.filter(function(q){return !nz(q.reserve)&&q.reserve>0;});if(hr.length>=2){p.appendChild(el('h3','Gap over time'));p.appendChild(spark(hs,'gap'));p.appendChild(el('h3','Token-side liquidity over time'));p.appendChild(spark(hs,'reserve'));}else{p.appendChild(el('h3','Over time'));p.appendChild(el('p',hr.length?'One daily reading so far ('+dshort(hr[0].date)+'). Trend charts appear once there are two.':'No daily readings for this token yet.','note'));}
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
 if(!nz(KP)){var kf=el('figure',undefined,'kfig');var kc=el('figcaption');kc.appendChild(el('b','Of '+usd(PA)+' on paper, about '+usd(PO)+' could come out'));kc.appendChild(el('span',' \u00b7 linear scale'));kf.appendChild(kc);var bar=el('div',undefined,'kept');bar.setAttribute('role','img');bar.setAttribute('aria-label',pct(KP)+' of the paper value could come out');var i=el('i');i.style.width=Math.max(0,Math.min(100,KP))+'%';bar.appendChild(i);kf.appendChild(bar);var kl=el('div',undefined,'klabels');var k1=el('span');k1.appendChild(el('b',pct(KP)));k1.appendChild(document.createTextNode(' pocket'));kl.appendChild(k1);var k2=el('span');k2.appendChild(el('b',usd(PA-PO)));k2.appendChild(document.createTextNode(' lost to thin liquidity'));kl.appendChild(k2);kf.appendChild(kl);box.appendChild(kf);}
 var tw=el('div',undefined,'tablew');var t=el('table');t.className='rt';var th=el('thead');var tr=el('tr');
 ['Token','Amount','Paper value','Token in pools','Est. you get','Lost','Loss $1k','Liquidity trust','Status'].forEach(function(x,j){tr.appendChild(el('th',x,j===0?'l':(j>=7?'l w':'')));});th.appendChild(tr);t.appendChild(th);
 var ESTN={};var tb=el('tbody');(w.holdings||[]).forEach(function(x){if(nos&&x.mint==='So11111111111111111111111111111111111111112')return;var r=el('tr');var c0=el('td',undefined,'l');var wb=el('b');if(x.symbol)wb.appendChild(symEl(x.mint,x.symbol));else wb.appendChild(document.createTextNode(short(x.mint)));c0.appendChild(wb);c0.appendChild(el('div',short(x.mint),'note mono'));r.appendChild(c0);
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

/* wallet status look: loading / error / warn / ok / burn, read from the status text the check already writes */
(function(){var st=$('wstatus'),sec=$('wallet');if(!st||typeof MutationObserver==='undefined')return;
 function kind(t){if(!t)return '';if(/^Could not finish|refused|answered HTTP/.test(t))return 'error';if(/burn address/.test(t))return 'burn';if(/^Done/.test(t))return 'ok';
  if(/^(Reading|Pricing)/.test(t))return 'loading';if(/^(That does not look|Paste|Cancelled)/.test(t))return 'warn';return 'info';}
 function upd(){var k=kind(st.textContent);st.setAttribute('data-state',k);sec.classList.toggle('busy',/^Reading/.test(st.textContent));sec.classList.toggle('st-error',k==='error');}
 new MutationObserver(upd).observe(st,{childList:true,characterData:true,subtree:true});upd();})();

/* keyboard access for the clickable rows and the sort headers (the click handlers are unchanged; keys just trigger them) */
(function(){function onKey(e){if(e.key!=='Enter'&&e.key!==' '&&e.key!=='Spacebar')return;var t=e.target;if(!t||!t.matches)return;
  if(t.matches('tr.clickable')||t.matches('#tbl thead th')){e.preventDefault();t.click();if(t.matches('#tbl thead th')){var i=Array.prototype.indexOf.call(t.parentNode.children,t);setTimeout(function(){var h=document.querySelectorAll('#tbl thead th')[i];if(h)h.focus();},0);}}}
 document.addEventListener('keydown',onKey);
 var jm=document.querySelector('details.jumpm');if(jm){jm.addEventListener('click',function(e){if(e.target.closest&&e.target.closest('a'))jm.open=false;});
  document.addEventListener('click',function(e){if(jm.open&&!jm.contains(e.target))jm.open=false;});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&jm.open){jm.open=false;jm.querySelector('summary').focus();}});}})();

/* drawer focus (f11): focus moves into the drawer when it opens and goes back when it closes; the open and close code is unchanged */
(function(){var d=$('drawer');if(!d||!window.MutationObserver)return;var back=null,open=false;
 new MutationObserver(function(){var now=d.style.display==='block';if(now&&!open){open=true;back=document.activeElement;var c=d.querySelector('.panel button');if(c)c.focus({preventScroll:true});}
  else if(!now&&open){open=false;if(back&&back.focus&&document.contains(back))back.focus({preventScroll:true});back=null;}}).observe(d,{attributes:true,attributeFilter:['style']});})();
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
 if(!PAIRS||!PAIRS.tokens||!PAIRS.tokens.length){tab.style.display='none';$('tabs').style.display='none';document.body.classList.add('notabs');return;}   /* one tab only: no tab bar */
 var FRESH=(typeof pmFresh==='function')?pmFresh(PAIRS.generated,Date.now(),PAIRS.stale_hours||48,PAIRS.hide_days||7):'fresh';
 if(meta.mode!=='live')FRESH='fresh';   /* demo and test pages replay recorded data and say so in their banner */
 if(FRESH==='hidden'){tab.style.display='none';$('tabs').style.display='none';document.body.classList.add('notabs');return;}   /* pairs older than hide_days: one tab only */
 if(FRESH==='stale')tab.firstChild.textContent='Best pair (old data)';
 var T=PAIRS.tokens,SZ=PAIRS.default_size||10000,PRESETS=[1000,10000,100000],FH=PAIRS.flag_help||{};
 var GROUPS=['USDC','USDT','SOL'];
 function money(v){return usd(v);}
 function sizeTxt(v){return v>=1e6?'$'+(v/1e6)+'M':v>=1000?'$'+(v/1000)+'k':'$'+v;}
 function bandOf(p){return p===null?{key:'na',label:'n/a'}:pmBand(p);}
 function lpos(p){return Math.max(0,Math.min(100,(Math.log10(Math.max(0.01,Math.min(p,100)))+2)*25));}
 function sbar(pct){var b=bandOf(pct),d=el('div',undefined,'sbar lg b-'+b.key+(pct===null?' none':''));d.setAttribute('role','img');d.setAttribute('aria-label',pct===null?'estimated loss unknown':'estimated loss '+pct.toFixed(2)+' percent, '+b.label+', on a log scale');if(pct!==null){var f=el('i');f.style.left=lpos(pct)+'%';d.appendChild(f);}return d;}
 /* loss by sale size: a dot plot (not bars: a log scale has no zero, so bar length would mislead), one dot per size in the cheapest eligible pool at that size;
    the track is shaded into the four loss bands with the 1% / 3% / 10% boundaries labelled */
 function lossChart(t,size){var SZS=[1000,10000,100000,1000000];var cb=pmBest(t.pools,size),cp=cb?pmSlip(size,cb.side,cb.fee_pct):null;
  /* the answer for the chosen size is already in the box above; this caption only says what the chart compares */
  var fig=el('figure',undefined,'lchart');var cap=el('figcaption');cap.appendChild(el('b','Estimated loss by sale size'));cap.appendChild(el('span',' \u00b7 cheapest eligible pool at each size'));fig.appendChild(cap);var grid=el('div',undefined,'lrows');
  var ax=el('div',undefined,'lrow lax');ax.appendChild(el('span','','lsz'));var at=el('div',undefined,'ltrack bare');[[0.01,'0.01%'],[0.1,'0.1%'],[1,'1%'],[3,'3%'],[10,'10%'],[100,'100%']].forEach(function(x){var s=el('span',x[1],'lthr'+(x[0]===0.01?' first':x[0]===100?' last':x[0]===0.1?' minor':x[0]===3?' mid':''));s.style.left=lpos(x[0])+'%';at.appendChild(s);});ax.appendChild(at);ax.appendChild(el('span','','lval'));grid.appendChild(ax);
  SZS.concat(SZS.indexOf(size)<0?[size]:[]).sort(function(a,b){return a-b;}).forEach(function(s){var b=pmBest(t.pools,s),p=b?pmSlip(s,b.side,b.fee_pct):null;var k=p===null?'na':pmBand(p).key;
   var r=el('div',undefined,'lrow b-'+k+(s===size?' cur':''));r.appendChild(el('span',sizeTxt(s),'lsz'));var tr=el('div',undefined,'ltrack lg');
   if(p!==null){var f=el('i');f.style.left=lpos(p)+'%';tr.appendChild(f);}r.appendChild(tr);
   var v=el('span',undefined,'lval');if(p===null)v.textContent='no pool';else{v.appendChild(el('b',pc(p),'hl'));if(cb&&b!==cb)v.appendChild(document.createTextNode(' \u00b7 '+b.group));}r.appendChild(v);
   r.setAttribute('aria-label','Selling '+sizeTxt(s)+': '+(p===null?'no pool qualifies':'about '+pc(p)+' lost, '+pmBand(p).label));r.setAttribute('role','img');grid.appendChild(r);});
  fig.appendChild(grid);fig.appendChild(el('p','Log scale: each step from 0.01% to 100% is 10\u00d7 the last. Shaded zones are the loss bands (under 1%, 1\u20133%, 3\u201310%, over 10%). Estimates from the pools\u2019 recorded depth; the pool meters below use the same scale.','mnote'));return fig;}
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
 function feeEl(p){var t=feeLine(p),m=/^(Pool fee )(\S+)( \()(.*)\)$/.exec(t),w=el('span',undefined,'feeln');if(!m){w.textContent=t;return w;}
  w.appendChild(document.createTextNode(m[1]));w.appendChild(el('b',m[2]));var sr=el('span',undefined,'fsrc');sr.appendChild(document.createTextNode(m[3]));var q=m[4],ol='',oi=q.indexOf(' \u00b7 older reading');if(oi>=0){ol=q.slice(oi);q=q.slice(0,oi);}var b=/^(base fee, can be higher)( \u00b7 )?(.*)$/.exec(q);if(b){sr.appendChild(el('span',b[1],'fbase'));sr.appendChild(document.createTextNode((b[2]||'')+b[3]));}else sr.appendChild(document.createTextNode(q));if(ol){sr.appendChild(document.createTextNode(' \u00b7 '));sr.appendChild(el('span',ol.replace(/^ \u00b7 /,'')+')','fold'));}else sr.appendChild(document.createTextNode(')'));w.appendChild(sr);return w;}
 function poolRow(t,p,size,isBest){var d=el('div',undefined,'pool'+(isBest?' best':''));
  var c1=el('div');var nm=el('div',undefined,'nm');nm.appendChild(el('span',p.group==='Other'?p.partner:p.group,'qg '+p.group));nm.appendChild(vlink(gtPool(p.address),p.name||'pool'));nm.appendChild(el('small',(p.dex||'dex')+(p.concentrated?' \u00b7 concentrated liquidity':'')+(nz(p.age_days)?' \u00b7 '+(p.age_days<1?'under a day':Math.floor(p.age_days)+' d')+' old':'')));c1.appendChild(nm);d.appendChild(c1);
  var c2=el('div',undefined,'nums');c2.appendChild(el('span','Pool value '+money(p.tvl)));c2.appendChild(el('span','24h volume '+money(p.vol24)));
  c2.appendChild(el('span',p.reliable===false?'This token in the pool: not estimated (the other coin is priced by the pool itself)':'This token in the pool: '+(p.side===null?'unknown':money(p.side))+' ('+p.side_src+')'));
  c2.appendChild(feeEl(p));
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
 function tokenCard(t,size){var d=el('div',undefined,'ptok');var h=el('h3');if(t.symbol)h.appendChild(symEl(t.address,t.symbol,{real:1}));else h.appendChild(document.createTextNode(short(t.address)));var sm=el('small');if(t.name&&t.name!==t.symbol)sm.appendChild(document.createTextNode(t.name+' \u00b7 '));sm.appendChild(el('span',short(t.address),'nb'));sm.appendChild(document.createTextNode(' \u00b7 24h volume '+money(t.volume_24h_usd)+(nz(t.price_usd)?' \u00b7 price '+(t.price_usd<0.01?t.price_usd.toPrecision(3):'$'+t.price_usd.toFixed(t.price_usd<10?4:2)).replace('$$','$'):'')));h.appendChild(sm);d.appendChild(h);{var hw=lkHow(t.address,'lookalike');if(hw)d.appendChild(hw);}
  if((t.same_ticker_hidden||[]).length){var tk=el('div',undefined,'ticknote');tk.appendChild(el('span','Same ticker, other mints: ','klabel'));tk.appendChild(document.createTextNode(t.same_ticker_hidden.length+(t.same_ticker_hidden.length>1?' others':' other')+' ('+t.same_ticker_hidden.map(function(x){return short(x.address);}).join(', ')+') not shown.'));tk.appendChild(document.createElement('br'));tk.appendChild(document.createTextNode('Shown: the one with the most money in its pool. Check the mint.'));d.appendChild(tk);}
  if(t.volume_warning){var vw=t.volume_warning,soft=vw.kind==='turnover';var wb=el('div',undefined,'warnbox'+(soft?' soft':''));var w1=el('div');w1.appendChild(el('span',soft?'High turnover':'\u26a0 Volume warning',soft?'pill b-na':'pill b-high'));w1.appendChild(document.createTextNode(' 24h volume '+money(vw.volume)+' on a '+money(vw.pool_value)+' pool ('));w1.appendChild(el('span',(vw.ratio>=1000?'over 1,000':Math.round(vw.ratio))+'\u00d7',soft?'hl':'hl b-high'));w1.appendChild(document.createTextNode(')'));wb.appendChild(w1);wb.appendChild(el('div',soft?'High turnover, typical of market-maker venues'+(vw.dex?' (this pool is on '+vw.dex+')':'')+'. Not by itself a sign of wash trading.':'Possible wash trading. Treat the volume figure as unreliable.'));d.appendChild(wb);}
  var best=pmBest(t.pools,size),gb=groupBest(t.pools,size);var pb=el('div',undefined,'pbest');
  if(best){var b=pmBand(pmSlip(size,best.side,best.fee_pct));var h1=el('div');h1.appendChild(el('b','If sold into this one pool at '+sizeTxt(size)+': '));h1.appendChild(document.createTextNode('cheapest is '+best.group+' on '+(best.dex||'?')));pb.appendChild(h1);var h2=el('div');h2.appendChild(document.createTextNode('About '));h2.appendChild(el('span',pc(pmSlip(size,best.side,best.fee_pct)),'spct b-'+b.key));h2.appendChild(document.createTextNode(' lost '+pmFeeNote(best)+' '));h2.appendChild(el('span',b.label,'sband b-'+b.key));pb.appendChild(h2);pb.appendChild(routedLine(t,best,size));}else pb.appendChild(el('b','No eligible pool at this size'));d.appendChild(pb);
  /* comparison line under the headline, one short line: the cheapest pool for each OTHER paired coin, or why no pool qualifies */
  var gr=el('div',undefined,'sline cmp');
  if(!best){gr.appendChild(document.createTextNode('No pool qualifies at this size: every pool is flagged or has no usable liquidity.'));d.appendChild(gr);}
  else{var oth=Object.keys(gb).filter(function(g){return g!==best.group;}).sort(function(a,b){return gb[a].pct-gb[b].pct;});
   if(oth.length){oth.forEach(function(g,i){if(i)gr.appendChild(document.createTextNode(' \u00b7 '));gr.appendChild(document.createTextNode('Cheapest '+g+' pool: about '));gr.appendChild(el('span',pc(gb[g].pct),'spct b-'+pmBand(gb[g].pct).key));});d.appendChild(gr);}}
  d.appendChild(lossChart(t,size));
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
 var PTARGET=PAIRS.target||20,PN=(PAIRS.tokens||[]).length;if(PN<PTARGET){var sh=el('div',undefined,'shortnote');sh.setAttribute('role','note');var shi=el('span','\u25b2','ic');shi.setAttribute('aria-hidden','true');sh.appendChild(shi);sh.appendChild(el('b','Short list: '));sh.appendChild(document.createTextNode(shortListText(PAIRS)));sn.appendChild(sh);}
 var kb=$('bandkey');kb.appendChild(el('b','Estimated loss selling the size above: '));[['low','Low: under 1%'],['moderate','Moderate: 1 to 3%'],['high','High: 3 to 10%'],['very-high','Very high: 10% or more']].forEach(function(b){var s=el('span');var i=el('i');s.className='b-'+b[0];s.appendChild(i);s.appendChild(document.createTextNode(b[1]));kb.appendChild(s);});
 var ool=[];T.forEach(function(t){(t.pools||[]).forEach(function(p){if((p.flags||[]).indexOf('OUT OF LINE')>=0)ool.push([t,p]);});});
 var ob=$('pairool');if(ool.length){var bx=el('div',undefined,'oolbox');bx.appendChild(el('b','Price out of line (more than '+PAIRS.out_of_line_pct+'% from the liquidity-weighted median of the token\u2019s pools)'));ool.forEach(function(x){var p=x[1];var l=el('div');var fl=(p.flags||[]).filter(function(f){return /SUSPECT|UNKNOWN|LOOKALIKE|NEW/.test(f);});l.appendChild(document.createTextNode(symTxt(x[0].address,x[0].symbol)+': '+(p.name||'pool')+' on '+(p.dex||'?')+' is priced '+Math.abs(p.dev_pct).toFixed(2)+'% '+(p.dev_pct<0?'below':'above')+' the median'+(fl.length?' ('+fl.join(', ').toLowerCase()+')':'')+'. '));l.appendChild(vlink(gtPool(p.address),'Check the pool'));bx.appendChild(l);});ob.appendChild(bx);}else ob.appendChild(el('p','No pool in this run is priced more than '+PAIRS.out_of_line_pct+'% from its token\u2019s median.','note'));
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
