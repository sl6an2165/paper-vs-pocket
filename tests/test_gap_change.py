"""Gap day-over-day change in the History list "Biggest liquidity drops since the previous day".
Run: python3 tests/test_gap_change.py
No key, no network. Each line keeps its old text and adds the gap's own change since the previous day, e.g.
  CASH: token-side liquidity -67.29%, gap now 838.5× (up 208.50% since the previous run)
List items carry the lookalike / official-mint mark (symEl), a gap under 0.05× reads "<0.1×", and only real drops are listed.
The change compares the token's gap in the last two recorded daily runs (the same two runs the liquidity change uses).
It is left out, not guessed, when the previous day's gap is missing, 0 or below, or this day's gap is missing.
The rendered-page checks need playwright + Chrome; they are skipped with a reason when those are absent."""
import copy, json, os, re, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import page, pvp  # noqa: E402

DOCS = os.path.join(ROOT, "docs", "index.html")
NB = "\u00a0"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def payload_of(path):
    src = read(path)
    return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))


OPEN = '<script id="payload" type="application/json">'


def split_page(src):
    """(HTML before the payload, parsed payload, HTML after the payload)."""
    a, rest = src.split(OPEN, 1)
    blob, c = rest.split("</script>", 1)
    return a, json.loads(blob), c


STAMP = re.compile(r"Generated [^<]*? UTC\.")


def content_matches_render(src):
    """True when `src` has the content the current template renders for its own payload.
    Compared as content, not bytes: the payload is compared as parsed JSON (so re-serialising it with json.dumps, which adds
    spaces, changes nothing), and the HTML around it is compared with the visible "Generated ... UTC." stamp masked (a page whose
    stamp was edited in the payload only is still the same template). Any template difference outside the payload still fails."""
    _, p, _ = split_page(src)
    a1, p1, c1 = split_page(src)
    a2, p2, c2 = split_page(render(p))
    mask = lambda x: STAMP.sub("Generated <stamp> UTC.", x)
    return p1 == p2 and mask(a1) == mask(a2) and STAMP.sub("Generated <stamp> UTC.", c1) == STAMP.sub("Generated <stamp> UTC.", c2)


def render(payload):
    method = (pvp.METHOD_HTML.replace("__GAP__", str(int(pvp.GAP_FLAG))).replace("__LOSS__", str(int(pvp.LOSS10K_FLAG)))
              .replace("__THIN__", "{:,}".format(int(pvp.THIN_POOL_USD))).replace("__DROP__", str(abs(int(pvp.LIQ_DROP_FLAG)))))
    return page.render(payload, method, pvp.DISCLAIMER, payload["meta"].get("generated", ""))


def movers(p):
    """The list as the page builds it: only tokens whose token-side liquidity fell, biggest fall first, at most 8."""
    mv = [r for r in p["rows"] if r.get("liq_change_pct_vs_prev_snapshot") not in (None, "") and r["liq_change_pct_vs_prev_snapshot"] < 0]
    return sorted(mv, key=lambda r: r["liq_change_pct_vs_prev_snapshot"])[:8]


def pct_js(v):
    """The page's pct(): 2 decimals, significant digits only for values between 0 and 0.01."""
    if 0 < v < 0.01:
        return "%.2g%%" % v
    return "%.2f%%" % v


def expected_change(p, addr):
    days = p["meta"]["days"]
    if len(days) < 2:
        return None
    ser = {q["date"]: q for q in p["history"].get(addr, [])}
    a, b = ser.get(days[-2]), ser.get(days[-1])
    if not a or not b or a.get("gap") is None or b.get("gap") is None or not a["gap"] > 0:
        return None
    return 100.0 * (b["gap"] - a["gap"]) / a["gap"]


def have_browser():
    try:
        import playwright.sync_api  # noqa: F401
    except Exception:
        return False
    return os.path.exists("/usr/bin/google-chrome")


LIST_JS = """()=>{const h=[...document.querySelectorAll('#hist h3')].find(x=>x.textContent.startsWith('Biggest liquidity drops'));
 const vis=e=>{const c=e.cloneNode(true);c.querySelectorAll('.sr').forEach(x=>x.remove());return c.textContent;};
 const note=[...document.querySelectorAll('#hist .honest')].map(vis);
 return {items:h?[...h.nextElementSibling.querySelectorAll('li')].map(li=>({t:vis(li),lk:!!li.querySelector('.lkb'),off:!!li.querySelector('.offb')})):null,
  note:note, noteMarks:document.querySelectorAll('#hist .honest .lkb, #hist .honest .offb').length,
  after:h?null:[...document.querySelectorAll('#hist p')].map(x=>x.textContent).filter(t=>/liquidity fell|Day-over-day/.test(t))};}"""


class TestSource(unittest.TestCase):
    def test_docs_page_is_rendered_by_the_current_template(self):
        self.assertTrue(content_matches_render(read(DOCS)), "docs/index.html is not what the current page.py renders")

    def test_a_reserialised_payload_or_edited_stamp_still_passes(self):
        """Rehearsal and seed scripts rewrite the payload with plain json.dumps and change meta.generated without re-rendering."""
        src = read(DOCS)
        a, p, c = split_page(src)
        self.assertTrue(content_matches_render(a + OPEN + json.dumps(p) + "</script>" + c))
        p2 = copy.deepcopy(p); p2["meta"]["generated"] = "2026-12-09 12:00"
        self.assertTrue(content_matches_render(a + OPEN + json.dumps(p2) + "</script>" + c))

    def test_an_older_template_or_an_edited_page_fails(self):
        src = read(DOCS)
        old = src.replace("Biggest liquidity drops since the previous day", "Biggest liquidity drops", 1)
        self.assertNotEqual(old, src)
        self.assertFalse(content_matches_render(old))
        a, p, c = split_page(src)
        self.assertFalse(content_matches_render(a.replace("<title>", "<title>x", 1) + OPEN + json.dumps(p) + "</script>" + c))

    def test_no_flagged_wording_in_the_history_list(self):
        src = read(os.path.join(ROOT, "page.py"))
        block = src[src.index("function gapChgTxt"):src.index("Day-over-day changes appear")]
        self.assertNotIn("flag", block.lower())


@unittest.skipUnless(have_browser(), "playwright/chrome not installed")
class TestRenderedList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.b = cls.pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        cls.b.close(); cls.pw.stop()

    def lines(self, payload=None, width=1280):
        if payload is None:
            url = "file://" + DOCS
        else:
            f = os.path.join(self.tmp, "p%d.html" % abs(hash(json.dumps(payload, sort_keys=True))))
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(render(payload))
            url = "file://" + f
        pg = self.b.new_page(viewport={"width": width, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(url); pg.wait_for_timeout(500)
        out = pg.evaluate(LIST_JS); pg.close()
        self.assertEqual(errs, [])
        self.last = out
        return None if out["items"] is None else [x["t"] for x in out["items"]]

    def test_every_line_shows_the_gap_change_from_the_last_two_runs(self):
        p = payload_of(DOCS); mv = movers(p)
        self.assertTrue(mv, "the published page has no liquidity movers, so this check would prove nothing")
        got = self.lines()
        self.assertEqual(len(got), len(mv))
        shown = 0
        for r, line in zip(mv, got):
            self.assertTrue(line.startswith(r["symbol"] + ": token-side liquidity "), line)
            c = expected_change(p, r["address"])
            if c is None:
                self.assertNotIn("previous run)", line)
                continue
            shown += 1
            if pct_js(abs(c)) == "0.00%":
                want = NB + "(unchanged since the previous" + NB + "run)"
            else:
                want = NB + "(" + ("up" if c > 0 else "down") + NB + pct_js(abs(c)) + " since the previous" + NB + "run)"
            self.assertIn("gap now ", line)
            self.assertTrue(line.endswith(want + (" (unstable)" if r.get("unstable") else "")), "%r does not end with %r" % (line, want))
        self.assertGreater(shown, 0)

    def test_published_examples(self):
        got = [x.replace(NB, " ") for x in self.lines()]
        by = {x.split(":")[0]: x for x in got}
        if "CASH" in by and payload_of(DOCS)["meta"]["days"][-1] == "2026-12-10":
            self.assertEqual(by["CASH"], "CASH: token-side liquidity -67.29%, gap now 838.5× (up 208.50% since the previous run)")
            self.assertEqual(by["GTA 7 VII"], "GTA 7 VII: token-side liquidity -20.22%, gap now <0.1× (down 100.00% since the previous run)")
            self.assertEqual(by["JLP"], "JLP: token-side liquidity -11.07%, gap now 195.8× (up 9.95% since the previous run)")

    def test_only_real_drops_are_listed(self):
        p = payload_of(DOCS)
        got = self.lines() or []
        for line in got:
            m = re.search(r"token-side liquidity (-?[\d.]+)%", line)
            self.assertLess(float(m.group(1)), 0, line)
        if p["meta"]["days"][-1] == "2026-12-10":
            self.assertEqual(len(got), 8)

    def test_nine_dec_list_drops_the_two_rises_and_marks_lookalikes(self):
        pin = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html")
        p = payload_of(pin)
        got = self.lines(p)
        syms = [x.split(":")[0] for x in got]
        self.assertNotIn("SOL", syms); self.assertNotIn("USDT", syms)
        self.assertEqual(len(got), 6)
        first = self.last["items"][0]
        self.assertTrue(first["lk"], first)
        self.assertIn("LOOKALIKE", first["t"])

    def test_marks_in_the_list_and_the_unstable_note(self):
        p = payload_of(DOCS); self.lines()
        lk = {x["address"] for x in p.get("lookalikes") or []}
        for r, it in zip(movers(p), self.last["items"]):
            self.assertEqual(it["lk"], r["address"] in lk, it)
        unst = [r for r in p["rows"] + (p.get("lookalikes") or []) if r.get("unstable")]
        if any(r["address"] in lk for r in unst[:6]):
            self.assertGreater(self.last["noteMarks"], 0, self.last["note"])

    def edge(self, mutate):
        p = copy.deepcopy(payload_of(DOCS)); mv = movers(p); self.assertTrue(mv)
        target = mv[0]; mutate(p, target)
        got = self.lines(p)
        line = [x for x in got if x.startswith(target["symbol"] + ": token-side liquidity ")]
        self.assertEqual(len(line), 1, got)
        return line[0].replace(NB, " ")

    @staticmethod
    def _pt(p, addr, day):
        return [q for q in p["history"].get(addr, []) if q["date"] == day]

    def test_previous_gap_zero_omits_the_change(self):
        def m(p, t):
            for q in self._pt(p, t["address"], p["meta"]["days"][-2]): q["gap"] = 0
        line = self.edge(m)
        self.assertNotIn("previous run)", line); self.assertIn("gap now ", line)

    def test_previous_reading_missing_omits_the_change(self):
        def m(p, t):
            pd = p["meta"]["days"][-2]
            p["history"][t["address"]] = [q for q in p["history"][t["address"]] if q["date"] != pd]
        self.assertNotIn("previous run)", self.edge(m))

    def test_previous_gap_missing_omits_the_change(self):
        def m(p, t):
            for q in self._pt(p, t["address"], p["meta"]["days"][-2]): q["gap"] = None
        self.assertNotIn("previous run)", self.edge(m))

    def test_current_gap_missing_omits_the_change(self):
        def m(p, t):
            for q in self._pt(p, t["address"], p["meta"]["days"][-1]): q["gap"] = None
        self.assertNotIn("previous run)", self.edge(m))

    def test_current_gap_zero_shows_minus_100(self):
        def m(p, t):
            for q in self._pt(p, t["address"], p["meta"]["days"][-1]): q["gap"] = 0
        line = self.edge(m)
        self.assertTrue(line.endswith("(down 100.00% since the previous run)") or "(down 100.00% since the previous run) (unstable)" in line, line)

    def test_phone_widths_do_not_overflow(self):
        for w in (390, 360, 320):
            pg = self.b.new_page(viewport={"width": w, "height": 800}); pg.goto("file://" + DOCS); pg.wait_for_timeout(500)
            self.assertLessEqual(pg.evaluate("document.documentElement.scrollWidth"), w)
            pg.close()


if __name__ == "__main__":
    unittest.main(verbosity=1)
