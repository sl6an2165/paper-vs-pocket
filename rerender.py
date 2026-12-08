"""Re-render docs/index.html with the current page template, keeping its data payload unchanged.
No network, no API calls. Usage: python3 rerender.py [docs/index.html]"""
import html, json, re, sys
import page, pvp

def main(path="docs/index.html"):
    src = open(path, encoding="utf-8").read()
    payload = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))
    page.annotate_other_side(payload)
    method = (pvp.METHOD_HTML.replace("__GAP__", str(int(pvp.GAP_FLAG))).replace("__LOSS__", str(int(pvp.LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(pvp.THIN_POOL_USD))).replace("__DROP__", str(abs(int(pvp.LIQ_DROP_FLAG)))))
    out = (page.TEMPLATE.replace("__DISCLAIMER__", html.escape(pvp.DISCLAIMER))
           .replace("__ATTR__", page.ATTRIBUTION_URL).replace("__GT__", page.GT_URL).replace("__METHOD__", method)
           .replace("__GENERATED__", html.escape(payload["meta"].get("generated", ""))).replace("__SITE__", page.SITE_URL)
           .replace("__PAYLOAD__", page.json_for_html(payload)))
    open(path, "w", encoding="utf-8").write(out)
    print("Re-rendered", path, "(data from", payload["meta"].get("generated"), "UTC)")

if __name__ == "__main__":
    main(*sys.argv[1:])
