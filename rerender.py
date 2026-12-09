"""Re-render docs/index.html with the current page template, keeping its data payload unchanged, and rebuild the files
derived from that payload (docs/blink-data.json and the README findings block). No network, no API calls.
Usage: python3 rerender.py [docs/index.html] coins-list.json [other-sides.json]

coins-list.json is REQUIRED: a saved CoinGecko /coins/list?include_platform=true response (a list, or a cache file with "body").
Without it, a pool partner that is not SOL, USDC or USDT cannot be told apart from an unknown asset, and tokens such as WBTC would
show "Not scored" instead of a score. other-sides.json (optional) backfills pool partners the snapshot did not store."""
import json, os, re, sys
import page, pvp

def main(path="docs/index.html", coins_list=None, other_sides=None):
    if not coins_list:
        sys.exit("rerender.py: the saved CoinGecko coins list is required (2nd argument), e.g. cache_data/4f44f1b27ef66a17c195db660acaf485d12dd2ae.json. "
                 "Without it pool partners cannot be told apart from unknown assets and tokens such as WBTC would show 'Not scored'. Nothing was written.")
    src = open(path, encoding="utf-8").read()
    payload = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))
    real = None
    if coins_list:   # optional: a saved CoinGecko /coins/list?include_platform=true response (list, or a cache file with "body")
        data = json.load(open(coins_list, encoding="utf-8"))
        for g in (payload.get("rows") or [], payload.get("lookalikes") or [], payload.get("cases") or []):
            for x in g:
                x["main_pool_other_real"] = None   # derived: recomputed below from the coins list and market caps
        real = page.real_mints_from_coins_list(data.get("body") if isinstance(data, dict) else data, payload.get("rows") or [])
    if other_sides:   # optional backfill for a snapshot recorded before the page stored each pool's other mint
        known = json.load(open(other_sides, encoding="utf-8"))
        for g in (payload.get("rows") or [], payload.get("lookalikes") or [], payload.get("cases") or []):
            for x in g:
                k = known.get(x.get("address"))
                if k and k.get("other") and k.get("main_pool") == x.get("main_pool") and not x.get("main_pool_other_mint"):
                    x["main_pool_other_mint"] = k["other"]
    page.annotate_other_side(payload, real)
    method = (pvp.METHOD_HTML.replace("__GAP__", str(int(pvp.GAP_FLAG))).replace("__LOSS__", str(int(pvp.LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(pvp.THIN_POOL_USD))).replace("__DROP__", str(abs(int(pvp.LIQ_DROP_FLAG)))))
    out = page.render(payload, method, pvp.DISCLAIMER, payload["meta"].get("generated", ""))
    open(path, "w", encoding="utf-8").write(out)
    print("Re-rendered", path, "(data from", payload["meta"].get("generated"), "UTC)")
    docs = os.path.dirname(os.path.abspath(path))
    pvp.write_blink_data(os.path.join(docs, "blink-data.json"), payload.get("rows") or [], payload.get("lookalikes") or [],
                         payload.get("trust") or {}, payload.get("meta") or {})
    print("Rebuilt", os.path.join(docs, "blink-data.json"))
    readme = os.path.join(os.path.dirname(docs), "README.md")
    if os.path.exists(readme) and pvp.update_readme(readme, payload):
        print("Rewrote the README findings block")

if __name__ == "__main__":
    main(*sys.argv[1:])
