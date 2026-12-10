"""Lookalike and official-mint marks (page, Blink text). Run: python3 tests/test_lookalike_marks.py
No key, no network. The page checks need node (marks logic) and, for the rendered-DOM check, playwright + Chrome (skipped with a reason if absent).

What is pinned:
  * every token in the lookalike list gets the lookalike mark, in every place the page shows a ticker;
  * the genuine SOL, USDC and USDT (the canonical mints the detection compares against) get the official mark;
  * nothing else gets either; with zero lookalikes there are zero lookalike marks (and the test says so, it does not pass silently);
  * the marks add no list of their own and change no score."""
import json, os, re, shutil, subprocess, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import lookalike, page, pvp, trustmeter  # noqa: E402

PINNED = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html")   # the 9 Dec 2026 page: 8dusxw and 6FUsoD lookalikes
HAVE_NODE = shutil.which("node") is not None
OFFICIAL = set(lookalike.FALLBACK_CANONICAL.values())


def pinned_payload():
    src = open(PINNED, encoding="utf-8").read()
    return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))


def render(payload):
    method = (pvp.METHOD_HTML.replace("__GAP__", str(int(pvp.GAP_FLAG))).replace("__LOSS__", str(int(pvp.LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(pvp.THIN_POOL_USD))).replace("__DROP__", str(abs(int(pvp.LIQ_DROP_FLAG)))))
    return page.render(payload, method, pvp.DISCLAIMER, payload["meta"].get("generated", ""))


def pinned_watchlist():
    import watchlist
    return watchlist.load()


def all_addresses(p):
    out = {x["address"] for g in ("rows", "lookalikes", "cases") for x in (p.get(g) or [])}
    out |= {t["address"] for t in ((p.get("pairs") or {}).get("tokens") or [])}
    return out


def marks_in_node(html, payload):
    """Evaluate the page's own marks code (between its OFFICIAL declaration and the lkmark:end comment) for every address."""
    a = html.index("var OFFICIAL="); b = html.index("/* lkmark:end */") + len("/* lkmark:end */")
    prog = ("const LK=%s, CASES=%s; function short(m){return m;}\n%s\n"
            "const out={}; for (const a of %s) { const m = lkMark(a); out[a] = m ? m.kind : null; } console.log(JSON.stringify(out));"
            % (json.dumps(payload.get("lookalikes") or []), json.dumps(payload.get("cases") or []), html[a:b], json.dumps(sorted(all_addresses(payload)))))
    r = subprocess.run(["node", "-e", prog], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


class TestMarksLogic(unittest.TestCase):
    @unittest.skipUnless(HAVE_NODE, "node not installed")
    def test_lookalikes_official_and_nothing_else(self):
        p = pinned_payload()
        lk = {x["address"] for x in p["lookalikes"]}
        self.assertEqual(len(lk), 2, "the pinned 9 Dec snapshot must carry its two lookalikes, or this test proves nothing")
        got = marks_in_node(render(p), p)
        self.assertEqual({a for a, k in got.items() if k == "lookalike"}, lk)
        self.assertEqual({a for a, k in got.items() if k == "official"}, OFFICIAL & set(got))
        self.assertTrue(OFFICIAL & set(got), "the snapshot must contain at least one official mint")
        self.assertEqual({a for a, k in got.items() if k} , lk | (OFFICIAL & set(got)))

    @unittest.skipUnless(HAVE_NODE, "node not installed")
    def test_zero_lookalikes_means_zero_lookalike_marks_but_official_stay(self):
        p = pinned_payload(); p["lookalikes"] = []
        for c in p.get("cases") or []:
            c.pop("lookalike", None)
        got = marks_in_node(render(p), p)
        self.assertEqual([a for a, k in got.items() if k == "lookalike"], [])
        self.assertEqual({a for a, k in got.items() if k == "official"}, OFFICIAL & set(got))
        self.assertTrue(OFFICIAL & set(got))

    def test_every_symbol_site_goes_through_the_marks(self):
        html = render(pinned_payload())
        for needle in ("titleEl('h3',c)", "titleEl('p',c,'hg-name')", "titleEl('h2',r)", "symEl(r.address,r.symbol,{real:1})", "symEl(x.address,x.symbol,{real:1})",
                       "symEl(t.address,t.symbol,{real:1})", "symEl(x.mint,x.symbol)", "symEl(s.addr,s.sym)", "symTxt(c.address,c.symbol)"):
            self.assertIn(needle, html, "a place that shows a ticker no longer uses the lookalike mark: " + needle)
        self.assertNotIn("cardTitle", html)         # the bare-ticker heading builder is gone
        self.assertNotIn("el('b',r.symbol)", html)

    def test_wording_has_no_accusation(self):
        html = render(pinned_payload())
        a = html.index("var OFFICIAL="); b = html.index("e.target.closest('.lkhow')")
        block = html[a:b].lower()
        for w in ("scam", "fraud", "rug"):
            self.assertNotIn(w, block)
        self.assertIn("not the official", block)

    def test_marks_use_the_detections_own_mints_and_change_no_score(self):
        html = render(pinned_payload())
        self.assertIn(json.dumps(lookalike.FALLBACK_CANONICAL, sort_keys=True), html)
        self.assertEqual(set(lookalike.ISSUER), set(lookalike.FALLBACK_CANONICAL))
        self.assertEqual(trustmeter.LOOKALIKE_CAP, 24)
        for x in pinned_payload()["lookalikes"]:
            t = trustmeter.score_for(pinned_payload(), x)
            self.assertLessEqual(t["score"], trustmeter.LOOKALIKE_CAP)


class TestBlinkText(unittest.TestCase):
    def test_python_text(self):
        m = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv"
        s = lookalike.marked_symbol(m, "USDT", "USDT")
        self.assertTrue(s.startswith("\u26a0 LOOKALIKE of USDT, not the official Tether (USDT) token"))
        self.assertIn("8dus\u2026DzFv", s)
        self.assertEqual(lookalike.marked_symbol(lookalike.FALLBACK_CANONICAL["USDC"], "USDC"), "USDC (\u2713 official mint)")
        self.assertEqual(lookalike.marked_symbol("Abc123def456", "BONK"), "BONK")
        for w in ("scam", "fraud"):
            self.assertNotIn(w, s.lower())
        c = lookalike.marked_symbol("8ru8EnAh6g8S2rQWji5xtvbGzh7p8v66hrtkAa85Cvxz", "USDC", "USDC", same_name=True)
        self.assertEqual(c, "\u26a0 SAME-NAME COPY of USDC, not the official Circle (USDC) token: \u201cUSDC\u201d (8ru8\u2026Cvxz)")
        self.assertNotRegex(c.lower(), r"scam|fraud|impersonat")

    def test_blink_data_names_what_a_lookalike_imitates(self):
        """The Blink snapshot (docs/blink-data.json) carries looks_like and letters for lookalikes only, so the Blink text can say
        "LOOKALIKE of USDT" (or "SAME-NAME COPY of USDC" when there are no lookalike letters) instead of "a major token"."""
        import tempfile
        d = tempfile.mkdtemp(); f = os.path.join(d, "b.json")
        row = {"address": "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv", "symbol": "X", "looks_like": "USDT", "letters": ["U+054D"]}
        plain = {"address": "8ru8EnAh6g8S2rQWji5xtvbGzh7p8v66hrtkAa85Cvxz", "symbol": "USDC", "looks_like": "USDC", "letters": []}
        pvp.write_blink_data(f, [{"address": "Abc", "symbol": "BONK", "looks_like": "no"}], [row, plain], {}, {"generated": "x"})
        got = json.load(open(f))
        self.assertEqual([(x["looks_like"], x["letters"]) for x in got["lookalikes"]], [("USDT", ["U+054D"]), ("USDC", [])])
        self.assertNotIn("looks_like", got["rows"][0])

    def test_worker_twin_has_the_same_mints_and_issuers(self):
        js = open(os.path.join(ROOT, "worker", "src", "marks.js"), encoding="utf-8").read()
        mints = dict(re.findall(r'(\w+): "([1-9A-HJ-NP-Za-km-z]{32,44})"', js.split("export const ISSUER")[0]))
        self.assertEqual(mints, lookalike.FALLBACK_CANONICAL)
        iss = dict(re.findall(r'(\w+): "(\w+)"', js.split("export const ISSUER")[1].split("\n")[0]))
        self.assertEqual(iss, lookalike.ISSUER)


def _chrome():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception:
        return None
    return shutil.which("google-chrome") or shutil.which("chromium") or ""


@unittest.skipIf(_chrome() is None, "playwright is not installed (the DOM check is optional; the logic checks above still run)")
class TestRenderedDom(unittest.TestCase):
    def test_every_lookalike_and_official_row_is_marked_in_the_page(self):
        from playwright.sync_api import sync_playwright
        p = pinned_payload()
        lk = {x["address"] for x in p["lookalikes"]}
        d = tempfile.mkdtemp(); f = os.path.join(d, "index.html"); open(f, "w", encoding="utf-8").write(render(p))
        with sync_playwright() as pw:
            kw = {"executable_path": _chrome()} if _chrome() else {}
            b = pw.chromium.launch(args=["--no-sandbox"], **kw)
            pg = b.new_page(viewport={"width": 1280, "height": 900}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto("file://" + f); pg.wait_for_timeout(600)
            res = pg.evaluate("""(lk) => {
              const o = {rows: [], hero: !!document.querySelector('.gapcard .lkb'), lkSection: document.querySelectorAll('#lktbl .lkb').length,
                wl: [...document.querySelectorAll('#lkwatch .wl')].map(w => { const c = w.cloneNode(true); c.querySelectorAll('q.lksym').forEach(q => q.remove()); return {badge: (w.querySelector('.lkb')||{}).textContent||'', real: !!w.querySelector('.lkreal'), mint: (w.querySelector('.wl-mint a')||{}).textContent||'', how: !!w.querySelector('details.lkhow'), official: !!w.querySelector('.offb'), text: c.textContent}; }), caseCards: document.querySelectorAll('#case .case .lkb').length};
              document.querySelectorAll('#gaps tbody tr.clickable').forEach(tr => { tr.click(); const a = (document.querySelector('#dpanel .mono')||{}).textContent; const d = document.querySelector('#dpanel'); o.rows.push([tr.querySelector('td b').textContent, !!tr.querySelector('.lkb'), !!tr.querySelector('.offb'), a, !!(d&&d.querySelector('h2 .lkb')), !!(d&&d.querySelector('h2 .offb'))]); });
              return o; }""", list(lk))
            b.close()
        self.assertEqual(errs, [])
        self.assertTrue(res["hero"], "hero shows a lookalike without its badge")
        self.assertEqual(res["lkSection"], 2)
        self.assertGreaterEqual(res["caseCards"], 1)
        wl = pinned_watchlist()
        self.assertEqual(len(res["wl"]), len(wl), "every watchlist entry is a card")
        self.assertGreaterEqual(len(wl), 3, "the committed watchlist has 8dusxw, 6FUsoD and 8ru8En, or this test proves nothing")
        for card, e in zip(res["wl"], wl):
            R = e["reason"]; plain = not R.get("letters")
            self.assertEqual(card["badge"].strip(), "\u26a0 " + ("SAME-NAME COPY" if plain else "LOOKALIKE") + " of " + R["looks_like"], e["address"])
            self.assertTrue(card["real"] and card["how"] and not card["official"], e["address"])
            self.assertEqual(card["mint"], e["address"][:4] + "\u2026" + e["address"][-4:])
            if not R["symbol"].isascii():      # a lookalike's letters never appear outside the quoted, hidden ticker
                self.assertNotIn(R["symbol"], card["text"], "a lookalike ticker shows bare in the watchlist: " + e["address"])
        nl = sum(1 for r in res["rows"] if r[1]); no = sum(1 for r in res["rows"] if r[2])
        self.assertEqual(nl, 2, "both pinned lookalikes appear in Top gaps and both carry the badge")
        self.assertEqual(no, len(OFFICIAL & {x["address"] for x in p["rows"]}))
        for sym, has_lk, has_off, addr, d_lk, d_off in res["rows"]:
            self.assertEqual(has_lk, d_lk, "drawer and row disagree about a lookalike: " + sym)
            self.assertEqual(has_off, d_off, "drawer and row disagree about an official mint: " + sym)
            self.assertFalse(has_lk and has_off)



@unittest.skipIf(_chrome() is None, "playwright is not installed (the DOM check is optional; the logic checks above still run)")
class TestUiDetails(unittest.TestCase):
    """f11 review items: the drawer takes focus, the phone cards do not mention headers, the phone Best pair bar stays short,
    (the social card has its own class below: it needs no browser)."""

    def page(self, pairs=False):
        from datetime import datetime, timedelta, timezone
        p = pinned_payload()
        if pairs:
            p["pairs"] = json.load(open(os.path.join(ROOT, "fixtures", "pairs", "pairs.json"), encoding="utf-8"))
            p["pairs"]["generated"] = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")   # fresh, whatever the date
        d = tempfile.mkdtemp(); f = os.path.join(d, "index.html")
        open(f, "w", encoding="utf-8").write(render(p))
        return "file://" + f

    def browser(self, pw):
        kw = {"executable_path": _chrome()} if _chrome() else {}
        return pw.chromium.launch(args=["--no-sandbox"], **kw)

    def test_drawer_takes_focus_and_gives_it_back(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = self.browser(pw); pg = b.new_page(viewport={"width": 1280, "height": 900}); pg.goto(self.page()); pg.wait_for_timeout(500)
            row = pg.locator("#tbl tbody tr.clickable").first
            row.focus(); pg.keyboard.press("Enter"); pg.wait_for_timeout(200)
            self.assertTrue(pg.evaluate("document.getElementById('drawer').style.display==='block'"))
            self.assertTrue(pg.evaluate("document.activeElement===document.querySelector('#drawer .panel button')"), "focus is not on the drawer's Close button")
            pg.keyboard.press("Escape"); pg.wait_for_timeout(200)
            self.assertTrue(pg.evaluate("document.getElementById('drawer').style.display==='none'"))
            self.assertTrue(pg.evaluate("document.activeElement===document.querySelector('#tbl tbody tr.clickable')"), "focus did not return to the row")
            b.close()

    def test_sort_hint_only_where_there_are_headers(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = self.browser(pw); url = self.page()
            for w, shown in ((1280, True), (390, False), (360, False)):
                pg = b.new_page(viewport={"width": w, "height": 900}); pg.goto(url); pg.wait_for_timeout(400)
                self.assertEqual(pg.evaluate("document.querySelector('#gaps .sorthint').offsetParent!==null"), shown, w)
                self.assertEqual(pg.evaluate("getComputedStyle(document.querySelector('#tbl thead')).display!=='none'"), shown, w)
                pg.close()
            b.close()

    def test_phone_sell_size_bar_stays_short(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = self.browser(pw); url = self.page(pairs=True)
            for w in (320, 360, 390):
                pg = b.new_page(viewport={"width": w, "height": 780}); pg.goto(url); pg.wait_for_timeout(500)
                pg.locator("#tabpairs").click(); pg.wait_for_timeout(500)
                bb = pg.locator("#sizebar").bounding_box()
                self.assertLessEqual(bb["height"], 96, "the sticky Sell size bar takes %dpx at %d" % (bb["height"], w))
                self.assertLessEqual(pg.evaluate("document.documentElement.scrollWidth"), w)
                for btn in pg.locator("#sizebar button").all():
                    self.assertGreaterEqual(btn.bounding_box()["height"], 24)   # WCAG 2.2 target size (minimum)
                pg.close()
            b.close()


class TestSocialCard(unittest.TestCase):
    """The social card is the evergreen 1200x630 one (no date, no figures), so it never needs a re-shoot after a run."""

    def test_social_card_is_the_evergreen_one(self):
        with open(os.path.join(ROOT, "docs", "og.png"), "rb") as f:
            head = f.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")), (1200, 630))

if __name__ == "__main__":
    unittest.main(verbosity=1)
