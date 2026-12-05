"""Public page for Paper vs Pocket (self-contained HTML: no external scripts, fonts or images)."""
import html
import json
from datetime import datetime, timezone

ATTRIBUTION_URL = "https://www.coingecko.com/en/api?utm_source=paper-vs-pocket&utm_medium=referral"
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
    """The most extreme 'paper vs pocket' examples in this snapshot (needs a real valuation)."""
    look = {x["address"]: x for x in lookalikes}
    cands = [r for r in rows if r.get("gap_ratio") and (r.get("valuation_usd") or 0) >= 1e6
             and r["gap_ratio"] >= 1000]
    cands.sort(key=lambda r: -r["gap_ratio"])
    cases, seen_pools = [], set()
    for r in cands:
        if r.get("main_pool") and r["main_pool"] in seen_pools:
            continue        # two lookalikes paired in one pool tell the same story once
        seen_pools.add(r.get("main_pool"))
        c = {k: _clean(r.get(k)) for k in (
            "symbol", "name", "address", "valuation_usd", "valuation_basis", "token_side_reserve_all_pools_usd",
            "gap_ratio", "main_pool", "main_dex", "main_pool_tvl_usd", "main_pool_token_side_usd",
            "main_pool_quote_side_usd", "volume_24h_usd", "buys_24h", "sells_24h", "sell_10k_loss_pct_main",
            "sell_1k_loss_pct_main", "pool_age_days", "flags", "price_usd")}
        if r["address"] in look:
            c["lookalike"] = look[r["address"]]
        cases.append(c)
        if len(cases) >= n:
            break
    return cases


def write_page(path, rows, summary, meta, method_html, disclaimer, lookalikes=(), wallets=(), history=None):
    generated = meta.get("generated") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    lookalikes = list(lookalikes)
    payload = {
        "rows": clean_rows(rows), "summary": summary, "meta": meta,
        "lookalikes": clean_rows(lookalikes), "cases": pick_cases(rows + [x for x in lookalikes if x.get("_extra")], lookalikes),
        "wallets": [_trim_wallet(w) for w in wallets], "history": history or {},
    }
    for x in payload["lookalikes"]:
        x.pop("_extra", None)
    out = (TEMPLATE.replace("__DISCLAIMER__", html.escape(disclaimer))
           .replace("__ATTR__", ATTRIBUTION_URL).replace("__GT__", GT_URL).replace("__METHOD__", method_html)
           .replace("__GENERATED__", html.escape(generated)).replace("__PAYLOAD__", json_for_html(payload)))
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)


def _trim_wallet(w, top=40):
    w = dict(w)
    hs = w.get("holdings") or []
    w["holdings"] = [{k: _clean(v) for k, v in h.items()} for h in hs[:top]]
    w["holdings_hidden"] = max(0, len(hs) - top)
    return {k: _clean(v) if not isinstance(v, list) else v for k, v in w.items()}


TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper vs Pocket: what Solana tokens are worth on paper vs what you could get out</title>
<meta name="description" content="Paper vs Pocket compares headline valuations of Solana tokens with the liquidity you could actually sell into. Lookalike-token alerts, wallet check, daily history. Data provided by CoinGecko.">
<style>
:root{--ink:#14181f;--mut:#5b6472;--line:#e3e6eb;--bg:#f5f6f8;--card:#fff;--brand:#0f2a44;--acc:#16a34a;--warn:#b45309;--bad:#b91c1c;--badbg:#fdecec;--warnbg:#fff4e0;--okbg:#e9f7ee}
*{box-sizing:border-box}
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;margin:0;background:var(--bg);color:var(--ink)}
a{color:#0b5cad}
header.top{background:var(--brand);color:#fff;padding:22px 20px 18px}
.wrapw{max-width:1180px;margin:0 auto}
header.top h1{margin:0;font-size:28px;letter-spacing:-.3px}
header.top p.lead{margin:6px 0 12px;font-size:17px;opacity:.92;max-width:760px}
nav.jump{display:flex;flex-wrap:wrap;gap:6px}
nav.jump a{color:#fff;text-decoration:none;background:rgba(255,255,255,.12);padding:4px 10px;border-radius:14px;font-size:13px}
.badge{display:inline-flex;align-items:center;gap:6px;background:#fff;color:var(--ink);border-radius:16px;padding:4px 10px 4px 6px;font-size:13px;text-decoration:none;font-weight:600}
.badge i{display:inline-block;width:16px;height:16px;border-radius:50%;background:#8dc63f;box-shadow:inset -4px -3px 0 #4f8a1e}
.meta{font-size:13px;opacity:.85;margin-top:10px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
main{padding:14px 20px 30px}
section.blk{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:14px 0}
section.blk h2{margin:0 0 4px;font-size:21px}
p.sub{margin:0 0 12px;color:var(--mut)}
.disc{background:var(--badbg);border:1px solid #f1b5b5;border-radius:10px;padding:9px 13px;font-size:14px}
.testb{background:#fff3cd;border:1px solid #e0c36b;border-radius:10px;padding:9px 13px;margin-top:10px;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}
.stat{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:#fbfcfd}
.stat b{display:block;font-size:24px;line-height:1.2}
.stat span{color:var(--mut);font-size:13px}
.cases{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:12px}
.case{border:2px solid #f3c2c2;background:linear-gradient(180deg,#fff,#fff8f8);border-radius:12px;padding:14px}
.case h3{margin:0 0 2px;font-size:18px}
.case .mint{font:12px ui-monospace,Menlo,Consolas,monospace;color:var(--mut);word-break:break-all}
.pvp{display:flex;gap:10px;margin:10px 0}
.pvp div{flex:1;border-radius:10px;padding:8px 10px}
.pvp .paper{background:#eef2f7}.pvp .pocket{background:var(--badbg)}
.pvp small{display:block;color:var(--mut);font-size:12px}
.pvp b{font-size:22px}
.case ul{margin:6px 0 8px;padding-left:18px;font-size:14px}
.tablew{overflow:auto;border:1px solid var(--line);border-radius:10px;max-height:640px}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff}
th,td{padding:7px 9px;border-bottom:1px solid #eef0f3;text-align:right;white-space:nowrap}
th{position:sticky;top:0;background:#eef1f6;cursor:pointer;user-select:none;z-index:1}
td.l,th.l{text-align:left}
tr.clickable{cursor:pointer}tr.clickable:hover td{background:#f4f8ff}
.hi{background:var(--badbg)}.mid{background:var(--warnbg)}
.flag{display:inline-block;background:#eef0f3;border-radius:10px;padding:1px 7px;margin:1px;font-size:11px}
.flag.r{background:var(--badbg);color:var(--bad)}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 10px}
input[type=text],input[type=number],input[type=password]{padding:8px 10px;border:1px solid #c5cad3;border-radius:8px;font-size:14px;min-width:0}
button{background:var(--brand);color:#fff;border:0;border-radius:8px;padding:8px 14px;font-size:14px;cursor:pointer}
button.ghost{background:#eef1f6;color:var(--ink)}
button:disabled{opacity:.5;cursor:default}
.tabs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.tabs button{background:#eef1f6;color:var(--ink)}.tabs button.on{background:var(--brand);color:#fff}
.walletsum{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:8px 0 12px}
.big{font-size:30px;font-weight:700}
.kept{height:12px;border-radius:6px;background:var(--badbg);overflow:hidden;margin:6px 0}
.kept i{display:block;height:100%;background:var(--acc)}
.note{font-size:13px;color:var(--mut)}
.mono{font:12px ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
details{border:1px solid var(--line);border-radius:10px;padding:8px 12px;margin:8px 0;background:#fbfcfd}
summary{cursor:pointer;font-weight:600}
#drawer{display:none;position:fixed;inset:0;background:rgba(10,15,25,.45);z-index:10;padding:16px;overflow:auto}
#drawer .panel{background:#fff;max-width:720px;margin:20px auto;border-radius:14px;padding:18px}
.kv{display:grid;grid-template-columns:1fr 1fr;gap:4px 14px;font-size:14px}
.kv div:nth-child(odd){color:var(--mut)}
.share{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}
.copied{color:var(--acc);font-size:13px}
footer{max-width:1180px;margin:0 auto;padding:6px 20px 40px;color:var(--mut);font-size:13px}
.attr{font-size:13px;color:var(--mut);margin:8px 0 0}
@media (max-width:640px){header.top h1{font-size:23px}header.top p.lead{font-size:15px}.pvp b{font-size:18px}.big{font-size:24px}main{padding:8px 10px}section.blk{padding:13px 12px}.kv{grid-template-columns:1fr}}
</style></head><body>
<header class="top"><div class="wrapw">
<h1>Paper vs Pocket</h1>
<p class="lead">What Solana tokens are worth on paper, and what you could actually get out of the pools today.</p>
<nav class="jump"><a href="#case">Case file</a><a href="#lookalike">Lookalike alert</a><a href="#wallet">Check a wallet</a><a href="#gaps">Top gaps</a><a href="#history">History</a><a href="#method">Methodology</a><a href="#faq">FAQ</a></nav>
<div class="meta"><a class="badge" href="__ATTR__" target="_blank" rel="noopener"><i></i>Data provided by CoinGecko</a><span id="snap"></span></div>
</div></header>
<main class="wrapw">
<div class="disc"><b>Educational, not investment advice.</b> __DISCLAIMER__</div>
<div id="modebanner"></div>

<section class="blk" id="case"><h2>Case file: when the paper number is not real money</h2>
<p class="sub">The most extreme gaps in this snapshot between headline valuation and the money sitting in the token's pools. Numbers are CoinGecko onchain data at snapshot time; follow the links to check them yourself. A gap is a reason to look closer, not proof of wrongdoing.</p>
<div class="cases" id="cases"></div></section>

<section class="blk" id="stats"><h2>This snapshot at a glance</h2><div class="grid" id="cards"></div></section>

<section class="blk" id="lookalike"><h2>Lookalike alert</h2>
<p class="sub">Tokens whose ticker reads like a major asset (USDT, USDC, SOL, JUP and others) once lookalike letters are folded to Latin, but whose mint is not the one CoinGecko lists for that asset. Always compare the mint, not the ticker.</p>
<div class="tablew"><table id="lktbl"><thead></thead><tbody></tbody></table></div>
<p class="note" id="lknote"></p></section>

<section class="blk" id="wallet"><h2>Check a wallet: paper value vs pocket value</h2>
<p class="sub">Read-only. Paste any Solana address. Holdings come from Solana RPC (both token programs); prices and pool depth from CoinGecko. Nothing is signed and no wallet connection is needed.</p>
<div class="tabs" id="wtabs"></div>
<div id="wout"></div>
<details id="livebox"><summary>Check any address live in your browser</summary>
<p class="note">Your browser calls a Solana RPC and CoinGecko directly; there is no server. Two things you bring: (1) your own free CoinGecko Demo key, because CoinGecko's onchain token endpoint needs one; it stays in this tab's memory, is sent only to api.coingecko.com, and is never saved. (2) An RPC URL that accepts browser requests: the public api.mainnet-beta endpoint refuses token-account lookups from browsers, so use your own provider URL (free tiers work). No key or RPC? Run <code>python3 pvp.py --live --wallet ADDRESS</code>, or use the read-only Blink.</p>
<div class="controls"><input type="text" id="waddr" placeholder="Solana wallet address" style="flex:2;min-width:240px">
<input type="password" id="wkey" placeholder="Your CoinGecko Demo API key" autocomplete="off" style="flex:1;min-width:200px">
<button id="wgo">Check wallet</button></div>
<div class="controls"><label class="note">RPC <input type="text" id="wrpc" value="" placeholder="https://your-rpc-provider/…" style="min-width:280px"></label>
<label class="note">Max tokens to price <input type="number" id="wmax" value="150" min="1" max="1500" style="width:90px"></label></div>
<div id="wstatus" class="note"></div></details>
</section>

<section class="blk" id="gaps"><h2>Top gaps: valuation vs sellable liquidity</h2>
<p class="sub">Solana tokens from CoinGecko's top pools by 24h volume. Click a row for details and a shareable link. Click a header to sort.</p>
<div class="controls"><input type="text" id="q" placeholder="Search symbol, name or mint">
<label class="note">Min main-pool TVL $ <input type="number" id="minTvl" value="0" min="0" step="1000" style="width:110px"></label>
<label class="note"><input type="checkbox" id="onlyFlag"> Flagged only</label><span id="count" class="note"></span></div>
<div class="tablew"><table id="tbl"><thead></thead><tbody></tbody></table></div>
<p class="attr">On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a> via the <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko API</a>.</p></section>

<section class="blk" id="history"><h2>History: how gaps move day to day</h2>
<p class="sub">Every live run saves a dated CSV in <code>history/</code>. Liquidity that drains while the valuation stays put is the pattern to watch.</p>
<div id="hist"></div></section>

<section class="blk" id="method"><h2>Methodology and assumptions</h2>__METHOD__</section>

<section class="blk" id="faq"><h2>FAQ</h2>
<details><summary>Why not just use DexScreener, Birdeye or RugCheck?</summary><p>Those are excellent for one token or one pair at a time. A DexScreener pair page shows that pair's FDV and liquidity; RugCheck lists risks such as low liquidity or unlocked LP for one mint. Paper vs Pocket answers a different question across the whole market at once: ranked by how far the headline valuation outruns the token-side liquidity in all of its pools, with an estimated cost of exiting $1k and $10k, lookalike tickers checked against CoinGecko's own canonical mints, a per-wallet "what could I actually get out" total, and a dated history so you can see liquidity drain over time. It is open source and runs from a static page.</p></details>
<details><summary>Is this telling me to buy or sell anything?</summary><p>No. It describes public data. It never recommends buying, selling or holding any token.</p></details>
<details><summary>How accurate are the exit estimates?</summary><p>They are rough. Constant-product maths at a consistent mid price, ignoring fees, MEV and routing. Concentrated-liquidity pools can be deeper or shallower near the price than TVL suggests. Treat the numbers as an order of magnitude.</p></details>
<details><summary>Does the wallet check need my keys or a wallet connection?</summary><p>Never. It reads public balances from Solana RPC with your address only. No signing, no seed phrase, no private key, ever.</p></details>
<details><summary>Can I run it myself?</summary><p>Yes. <code>make demo</code> rebuilds this page from recorded real CoinGecko responses with no key in about 30 seconds. <code>make live</code> uses your own free Demo key from an environment variable.</p></details>
</section>
</main>
<div id="drawer"><div class="panel" id="dpanel"></div></div>
<footer>__DISCLAIMER__<br>Data provided by <a href="__ATTR__" target="_blank" rel="noopener">CoinGecko</a>. On-chain data provided by <a href="__GT__" target="_blank" rel="noopener">GeckoTerminal</a>. Wallet balances from Solana RPC. Not affiliated with or endorsed by CoinGecko. Generated __GENERATED__ UTC.</footer>
<script id="payload" type="application/json">__PAYLOAD__</script>
<script>
(function(){
'use strict';
var P=JSON.parse(document.getElementById('payload').textContent);
var rows=P.rows||[],meta=P.meta||{},sum=P.summary||{},LK=P.lookalikes||[],CASES=P.cases||[],WAL=P.wallets||[],HIST=P.history||{};
var MINT_RE=/^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
function $(id){return document.getElementById(id);}
function el(t,txt,cls){var e=document.createElement(t);if(txt!==undefined&&txt!==null)e.textContent=txt;if(cls)e.className=cls;return e;}
function nz(v){return v===null||v===undefined||v==='';}
function usd(v){if(nz(v))return '–';var a=Math.abs(v);
 if(a>=1e12)return '$'+(v/1e12).toFixed(2)+'T';if(a>=1e9)return '$'+(v/1e9).toFixed(2)+'B';if(a>=1e6)return '$'+(v/1e6).toFixed(2)+'M';
 if(a>=1e3)return '$'+(v/1e3).toFixed(1)+'k';if(a>=1)return '$'+v.toFixed(2);if(a===0)return '$0';return '$'+v.toPrecision(3);}
function pct(v){return nz(v)?'–':(v<0.01&&v>0?v.toPrecision(2):v.toFixed(2))+'%';}
function xx(v){if(nz(v))return '–';return v>=1e6?(v/1e6).toFixed(2)+'M×':v>=1e4?Math.round(v).toLocaleString('en-US')+'×':v.toFixed(1)+'×';}
function short(m){return m?m.slice(0,4)+'…'+m.slice(-4):'';}
function link(href,txt){var a=el('a',txt);a.href=href;a.target='_blank';a.rel='noopener';return a;}
function gtToken(m){return 'https://www.geckoterminal.com/solana/tokens/'+encodeURIComponent(m)+'?utm_source=paper-vs-pocket&utm_medium=referral';}
function gtPool(p){return 'https://www.geckoterminal.com/solana/pools/'+encodeURIComponent(p)+'?utm_source=paper-vs-pocket&utm_medium=referral';}
function baseUrl(){return location.href.split('#')[0];}
function shareRow(parent,hash,label){var d=el('div',undefined,'share');var b=el('button',label||'Copy shareable link','ghost');var s=el('span','','copied');
 var url=baseUrl()+'#'+hash;b.addEventListener('click',function(){var done=function(){s.textContent='Copied: '+url;};
 if(navigator.clipboard){navigator.clipboard.writeText(url).then(done,function(){s.textContent=url;});}else{s.textContent=url;}});
 d.appendChild(b);d.appendChild(s);parent.appendChild(d);}
/* header + banner */
$('snap').textContent=[(meta.mode==='test'?'Synthetic sample':'Snapshot')+' '+meta.generated+' UTC',(sum.tokens||0)+' tokens',meta.calls_note].filter(Boolean).join(' · ');
if(meta.mode==='test'){$('modebanner').appendChild(el('div','TEST MODE: SYNTHETIC sample data, not real market data. Do not quote these numbers.','testb'));}
if(meta.mode==='demo'){$('modebanner').appendChild(el('div','DEMO MODE: rebuilt offline from recorded real CoinGecko responses (snapshot '+meta.source_snapshot+' UTC). Values are not live.','testb'));}
/* case file */
(function(){var box=$('cases');if(!CASES.length){box.appendChild(el('p','No token in this snapshot crossed the case-file bar (valuation of $1M or more and a gap above 1,000×).','note'));return;}
 CASES.forEach(function(c){var d=el('div',undefined,'case');d.appendChild(el('h3',c.symbol+' · '+c.name));d.appendChild(el('div',c.address,'mint'));
  var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper ('+(c.valuation_basis==='fdv'?'FDV':'market cap')+')'));a.appendChild(el('b',usd(c.valuation_usd)));
  var b=el('div',undefined,'pocket');b.appendChild(el('small','Token held in all its pools'));b.appendChild(el('b',usd(c.token_side_reserve_all_pools_usd)));pv.appendChild(a);pv.appendChild(b);d.appendChild(pv);
  var ul=el('ul');function li(t){ul.appendChild(el('li',t));}
  li('Headline valuation is '+xx(c.gap_ratio)+' the token-side liquidity across all pools.');
  if(!nz(c.main_pool_tvl_usd))li('Its main pool reports '+usd(c.main_pool_tvl_usd)+' TVL, of which '+usd(c.main_pool_quote_side_usd)+' is the other side of the pair (what a seller would actually receive).');
  if(!nz(c.volume_24h_usd))li('Reported 24h volume: '+usd(c.volume_24h_usd)+(nz(c.buys_24h)?'':' from '+c.buys_24h+' buys and '+c.sells_24h+' sells in the main pool')+'.');
  if(!nz(c.sell_10k_loss_pct_main))li('Estimated loss on a $10k sale, even on the generous model: '+pct(c.sell_10k_loss_pct_main)+'.');
  if(c.lookalike){var L=c.lookalike;li((L.letters&&L.letters.length?'Ticker reads as '+L.looks_like+' but uses '+L.letters.length+' non-Latin lookalike letters':'Same ticker as '+L.looks_like+', but a different mint')+'; the canonical '+L.looks_like+' mint on CoinGecko is '+short(L.canonical_mint)+'.');}
  if(!nz(c.pool_age_days))li('Main pool age: '+c.pool_age_days+' days.');
  d.appendChild(ul);var p=el('p',undefined,'note');p.appendChild(document.createTextNode('Check it: '));p.appendChild(link(gtToken(c.address),'token on GeckoTerminal'));
  if(c.main_pool){p.appendChild(document.createTextNode(' · '));p.appendChild(link(gtPool(c.main_pool),'main pool'));}d.appendChild(p);
  shareRow(d,'token='+c.address);box.appendChild(d);});})();
/* stats */
(function(){var g=$('cards');function card(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v));c.appendChild(el('span',l));g.appendChild(c);}
 card(String(sum.tokens||0),'Solana tokens analysed');card(String(sum.gap_over||0),'valued at more than '+meta.gap_flag+'× their token-side liquidity');
 card(String(sum.loss10k_over||0)+' of '+(sum.with_loss||0),'where a $10k sale is estimated to lose more than '+meta.loss_flag+'%');
 card(nz(sum.median_loss_10k)?'–':pct(sum.median_loss_10k),'median estimated loss on a $10k sale');card(String(LK.length),'lookalike or same-ticker tokens flagged');})();
/* lookalike table */
(function(){var th=document.querySelector('#lktbl thead'),tb=document.querySelector('#lktbl tbody');var tr=el('tr');
 ['Ticker shown','Reads as','Why flagged','Mint','Valuation','Token-side liquidity','Gap','Lookalike letters'].forEach(function(h,i){tr.appendChild(el('th',h,i<4||i===7?'l':''));});th.appendChild(tr);
 var list=LK.slice().sort(function(a,b){return (b.severity-a.severity)||((b.valuation_usd||0)-(a.valuation_usd||0));});
 if(!list.length){var r=el('tr');var td=el('td','No lookalikes found in this snapshot.','l');td.colSpan=8;r.appendChild(td);tb.appendChild(r);}
 list.forEach(function(x){var r=el('tr',undefined,'clickable');r.addEventListener('click',function(){openToken(x.address);});
  r.appendChild(el('td',x.symbol,'l'));r.appendChild(el('td',x.looks_like,'l'));var w=el('td',undefined,'l');w.appendChild(el('span',x.level,'flag'+(x.severity>=3?' r':'')));r.appendChild(w);
  r.appendChild(el('td',short(x.address),'l mono'));r.appendChild(el('td',usd(x.valuation_usd)));r.appendChild(el('td',usd(x.token_side_reserve_all_pools_usd)));r.appendChild(el('td',xx(x.gap_ratio)));
  r.appendChild(el('td',(x.letters||[]).join(' · '),'l'));tb.appendChild(r);});
 $('lknote').textContent='Canonical mints come from CoinGecko /coins/list (include_platform=true): '+Object.keys(meta.canonical||{}).map(function(k){return k+' '+short(meta.canonical[k]);}).join(', ')+'.';})();
/* gap table */
var COLS=[['symbol','Symbol','l',null],['name','Name','l',null],['valuation_usd','Valuation',null,usd],['token_side_reserve_all_pools_usd','Token in pools',null,usd],
['gap_ratio','Gap',null,xx],['sell_1k_loss_pct_main','Loss on $1k',null,pct],['sell_10k_loss_pct_main','Loss on $10k',null,pct],['main_pool_tvl_usd','Main pool TVL',null,usd],
['volume_24h_usd','24h volume',null,usd],['liq_change_pct_vs_prev_snapshot','Liquidity vs prev.',null,pct],['flags','Flags','l',null]];
var sortKey='gap_ratio',sortDir=-1;
(function(){var tr=el('tr');COLS.forEach(function(c){var th=el('th',c[1],c[2]);th.addEventListener('click',function(){if(sortKey===c[0])sortDir=-sortDir;else{sortKey=c[0];sortDir=-1;}render();});tr.appendChild(th);});document.querySelector('#tbl thead').appendChild(tr);})();
function flagsCell(td,v){(v?v.split(' | '):[]).forEach(function(f){td.appendChild(el('span',f,'flag'+(/GAP|EXIT|NO USABLE|SUSPECT|UNUSUAL|LIQ DOWN/.test(f)?' r':'')));});}
function render(){var q=$('q').value.toLowerCase(),minT=parseFloat($('minTvl').value)||0,only=$('onlyFlag').checked;
 var list=rows.filter(function(r){if(q&&(r.symbol+' '+r.name+' '+r.address).toLowerCase().indexOf(q)<0)return false;if((r.main_pool_tvl_usd||0)<minT)return false;if(only&&!r.flags)return false;return true;});
 list.sort(function(a,b){var x=a[sortKey],y=b[sortKey],xn=nz(x),yn=nz(y);if(xn&&yn)return 0;if(xn)return 1;if(yn)return -1;if(typeof x==='string')return sortDir*x.localeCompare(y);return sortDir*(x-y);});
 var tb=document.querySelector('#tbl tbody');tb.textContent='';
 list.forEach(function(r){var tr=el('tr',undefined,'clickable');tr.addEventListener('click',function(){openToken(r.address);});
  COLS.forEach(function(c){var v=r[c[0]],td=el('td',undefined,c[2]);if(c[0]==='flags')flagsCell(td,v);else td.textContent=c[3]?c[3](v):(nz(v)?'':String(v));
   if(c[0]==='sell_10k_loss_pct_main'&&!nz(v))td.className=v>meta.loss_flag?'hi':(v>meta.loss_flag/2?'mid':'');
   if(c[0]==='gap_ratio'&&!nz(v))td.className=v>meta.gap_flag?'hi':(v>meta.gap_flag/2?'mid':'');tr.appendChild(td);});tb.appendChild(tr);});
 $('count').textContent=list.length+' of '+rows.length+' shown';}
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
(function(){var box=$('hist');var dates={};Object.keys(HIST).forEach(function(m){HIST[m].forEach(function(p){dates[p.date]=1;});});var ds=Object.keys(dates).sort();
 box.appendChild(el('p','Days recorded: '+(ds.length?ds.join(', '):'none yet')+'.','note'));
 var movers=rows.filter(function(r){return !nz(r.liq_change_pct_vs_prev_snapshot);}).sort(function(a,b){return a.liq_change_pct_vs_prev_snapshot-b.liq_change_pct_vs_prev_snapshot;}).slice(0,8);
 if(movers.length){box.appendChild(el('h3','Biggest liquidity drops since the previous day'));var ul=el('ul');movers.forEach(function(r){ul.appendChild(el('li',r.symbol+': token-side liquidity '+pct(r.liq_change_pct_vs_prev_snapshot)+', gap now '+xx(r.gap_ratio)));});box.appendChild(ul);}
 else{box.appendChild(el('p','Day-over-day changes appear once two daily runs exist. Click any token to see its gap and liquidity trend.','note'));}})();
/* token drawer */
function openToken(m){var r=null,i;for(i=0;i<rows.length;i++)if(rows[i].address===m)r=rows[i];var lk=null;for(i=0;i<LK.length;i++)if(LK[i].address===m)lk=LK[i];
 if(!r&&lk)r=lk;if(!r)return;var p=$('dpanel');p.textContent='';var close=el('button','Close','ghost');close.style.float='right';close.addEventListener('click',closeDrawer);p.appendChild(close);
 p.appendChild(el('h2',r.symbol+' · '+r.name));p.appendChild(el('div',r.address,'mono'));
 var pv=el('div',undefined,'pvp');var a=el('div',undefined,'paper');a.appendChild(el('small','On paper'));a.appendChild(el('b',usd(r.valuation_usd)));
 var b=el('div',undefined,'pocket');b.appendChild(el('small','Token in all pools'));b.appendChild(el('b',usd(r.token_side_reserve_all_pools_usd)));pv.appendChild(a);pv.appendChild(b);p.appendChild(pv);
 var kv=el('div',undefined,'kv');function k(n,v){kv.appendChild(el('div',n));kv.appendChild(el('div',v));}
 k('Gap (valuation ÷ token in pools)',xx(r.gap_ratio));k('Est. loss selling $1k',pct(r.sell_1k_loss_pct_main));k('Est. loss selling $10k',pct(r.sell_10k_loss_pct_main));
 k('Valuation basis',r.valuation_basis||'–');k('Price',usd(r.price_usd));k('Main pool TVL',usd(r.main_pool_tvl_usd));k('Main pool other side',usd(r.main_pool_quote_side_usd));
 k('24h volume',usd(r.volume_24h_usd));k('Main DEX',r.main_dex||'–');k('Pool age (days)',nz(r.pool_age_days)?'–':String(r.pool_age_days));k('Model',r.model_note||'–');p.appendChild(kv);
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
function renderWallet(w,box){box.textContent='';var h=el('div');h.appendChild(el('div','Wallet '+w.owner,'mono'));
 h.appendChild(el('div',(w.live?'Checked live in your browser ':'Checked ')+(w.generated||'')+' UTC · '+w.mints_held+' tokens held · '+w.priced+' priced · '+w.unpriced+' with no CoinGecko price · '+(w.token_accounts||0)+' token accounts ('+(w.empty_accounts||0)+' empty)','note'));box.appendChild(h);
 var s=el('div',undefined,'walletsum');function cell(v,l){var c=el('div',undefined,'stat');c.appendChild(el('b',v,'big'));c.appendChild(el('span',l));s.appendChild(c);}
 cell(usd(w.paper_usd),'on paper (price × balance)');cell(usd(w.pocket_usd),'estimated if each holding were sold into its pools');cell(usd(w.lost_usd),'lost to thin liquidity or no market');
 cell(nz(w.kept_pct)?'–':pct(w.kept_pct),'of the paper value you could get out');box.appendChild(s);
 if(!nz(w.kept_pct)){var bar=el('div',undefined,'kept');var i=el('i');i.style.width=Math.max(0,Math.min(100,w.kept_pct))+'%';bar.appendChild(i);box.appendChild(bar);}
 var tw=el('div',undefined,'tablew');var t=el('table');var th=el('thead');var tr=el('tr');
 ['Token','Amount','Paper value','Token in pools','Est. you get','Lost','Loss on $1k','Status'].forEach(function(x,j){tr.appendChild(el('th',x,j===0||j===7?'l':''));});th.appendChild(tr);t.appendChild(th);
 var tb=el('tbody');(w.holdings||[]).forEach(function(x){var r=el('tr');var c0=el('td',undefined,'l');c0.appendChild(el('b',x.symbol||short(x.mint)));c0.appendChild(el('div',short(x.mint),'note mono'));r.appendChild(c0);
  r.appendChild(el('td',nz(x.amount)?'–':(x.amount>=1e6?(x.amount/1e6).toFixed(2)+'M':x.amount.toLocaleString('en-US',{maximumFractionDigits:4}))));r.appendChild(el('td',usd(x.paper_usd)));
  r.appendChild(el('td',usd(x.reserve_usd)));r.appendChild(el('td',usd(x.pocket_usd)));var lt=el('td',pct(x.loss_pct));if(!nz(x.loss_pct))lt.className=x.loss_pct>50?'hi':(x.loss_pct>10?'mid':'');r.appendChild(lt);
  r.appendChild(el('td',pct(x.loss_1k_pct)));var st=el('td',undefined,'l');st.appendChild(el('span',x.status,'note'));if(x.flags){st.appendChild(el('br'));flagsCell(st,x.flags);}r.appendChild(st);tb.appendChild(r);});
 t.appendChild(tb);tw.appendChild(t);box.appendChild(tw);
 if(w.holdings_hidden)box.appendChild(el('p',w.holdings_hidden+' smaller holdings not shown here (full list in wallets/'+w.owner+'.csv).','note'));
 shareRow(box,'wallet='+w.owner);box.appendChild(el('p','Prices and pool depth: CoinGecko onchain data. Balances: Solana RPC. Estimates only; educational, not investment advice.','attr'));}
var wtabs=$('wtabs'),wout=$('wout');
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
async function liveCheck(){var addr=$('waddr').value.trim(),key=$('wkey').value.trim(),url=$('wrpc').value.trim(),max=parseInt($('wmax').value,10)||150,st=$('wstatus');
 if(!MINT_RE.test(addr)){st.textContent='That does not look like a Solana address.';return;}if(!/^https:\/\//.test(url)){st.textContent='Paste an RPC URL that starts with https:// and accepts browser requests (the public mainnet endpoint does not).';return;}
 if(!key){st.textContent='Paste your own free CoinGecko Demo API key (CoinGecko requires a key for onchain token data).';return;}
 $('wgo').disabled=true;try{st.textContent='Reading balances from Solana RPC…';
  var lam=(await rpc(url,'getBalance',[addr])).value;var amounts={},nacc=0,nempty=0;
  var progs=['TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'];
  for(var p=0;p<progs.length;p++){var res=await rpc(url,'getTokenAccountsByOwner',[addr,{programId:progs[p]},{encoding:'base64'}]);
   res.value.forEach(function(a){var d=b64(a.account.data[0]);if(d.length<72)return;nacc++;var mint=b58(d.slice(0,32)),amt=u64(d,64);if(amt===0n){nempty++;return;}amounts[mint]=(amounts[mint]||0n)+amt;});}
  var WS='So11111111111111111111111111111111111111112';if(lam>0)amounts[WS]=(amounts[WS]||0n)+BigInt(lam);
  var mints=Object.keys(amounts);var priced=mints.slice(0,max);var toks={};
  for(var i=0;i<priced.length;i+=30){st.textContent='Pricing tokens with CoinGecko… '+Math.min(i+30,priced.length)+' of '+priced.length;
   var r=await fetch('https://api.coingecko.com/api/v3/onchain/networks/solana/tokens/multi/'+priced.slice(i,i+30).join(',')+'?include=top_pools&include_composition=true',{headers:{'x-cg-demo-api-key':key,'accept':'application/json'}});
   if(!r.ok)throw new Error('CoinGecko answered HTTP '+r.status+(r.status===401?' (check your Demo key)':''));var j=await r.json();var pl={};(j.included||[]).forEach(function(p){pl[p.id]=p;});
   (j.data||[]).forEach(function(t){var a=t.attributes;a._cap=null;try{var pid=t.relationships.top_pools.data[0].id,p=pl[pid];if(p){var isb=p.relationships.base_token.data.id==='solana_'+a.address;
    var tk=parseFloat(isb?p.attributes.base_token_liquidity_usd:p.attributes.quote_token_liquidity_usd),qu=parseFloat(isb?p.attributes.quote_token_liquidity_usd:p.attributes.base_token_liquidity_usd);
    if(tk>=1&&qu>=0)a._tok=tk,a._quo=qu;}}catch(e){}toks[a.address]=a;});if(i+30<priced.length)await sleep(1500);}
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
  var w={owner:addr,live:true,generated:new Date().toISOString().slice(0,16).replace('T',' '),mints_held:mints.length,priced:np,unpriced:mints.length-np,token_accounts:nacc,empty_accounts:nempty,
   paper_usd:paper,pocket_usd:pocket,lost_usd:paper-pocket,kept_pct:paper>0?100*pocket/paper:null,holdings:hs.slice(0,60),holdings_hidden:Math.max(0,hs.length-60)};
  Array.prototype.forEach.call(wtabs.children,function(b){b.className='';});renderWallet(w,wout);history.replaceState(null,'','#wallet='+addr);st.textContent='Done. Your key was not stored.';
 }catch(e){st.textContent='Could not finish: '+e.message+'. Public RPCs sometimes rate-limit; try again or use another RPC URL.';}finally{$('wgo').disabled=false;}}
$('wgo').addEventListener('click',liveCheck);
/* deep links: #token=MINT, #wallet=ADDR (also ?token= / ?wallet=) */
function route(){var h=location.hash.replace(/^#/,''),q=new URLSearchParams(location.search),m;
 m=h.match(/^token=([1-9A-HJ-NP-Za-km-z]{32,44})$/)||(q.get('token')&&MINT_RE.test(q.get('token'))?[0,q.get('token')]:null);if(m){openToken(m[1]);return;}
 m=h.match(/^wallet=([1-9A-HJ-NP-Za-km-z]{32,44})$/)||(q.get('wallet')&&MINT_RE.test(q.get('wallet'))?[0,q.get('wallet')]:null);
 if(m){if(!new URLSearchParams(location.search).get('section'))$('wallet').scrollIntoView();if(!showWallet(m[1])){$('livebox').open=true;$('waddr').value=m[1];$('wstatus').textContent='This wallet is not in the saved checks. Paste your CoinGecko Demo key and press Check wallet.';}}}
/* ?section=wallet|case|lookalike|gaps|history shows one section only (for embeds and screenshots) */
(function(){var sec=new URLSearchParams(location.search).get('section');if(!sec||!/^(case|lookalike|wallet|gaps|history|stats)$/.test(sec))return;
 Array.prototype.forEach.call(document.querySelectorAll('section.blk'),function(s){if(s.id!==sec)s.style.display='none';});document.querySelector('nav.jump').style.display='none';})();
window.addEventListener('hashchange',route);route();
})();
</script></body></html>"""
