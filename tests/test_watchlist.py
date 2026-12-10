"""The pinned lookalike watchlist (lookalike_watchlist.json): only mints the detection flagged, with when and why; display only.
Run: python3 tests/test_watchlist.py (no key, no network)"""
import json, os, re, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import page, pvp, trustmeter as tm, watchlist  # noqa: E402

PINNED = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html")
ZERO = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-10_index.html")


class Watchlist(unittest.TestCase):
    def test_it_is_loaded_from_the_file_and_holds_the_two_mints(self):
        w = watchlist.load()
        self.assertEqual([e["address"][:6] for e in w], ["8dusxw", "6FUsoD"])
        self.assertEqual(watchlist.load(os.path.join(tempfile.mkdtemp(), "missing.json")), [])

    def test_only_mints_the_detection_flagged_with_date_and_reason(self):
        p = watchlist.payload_of_page(PINNED)
        for e in watchlist.load():
            reason, case = watchlist.case_from_page(p, e["address"])        # raises unless the page flagged it as a lookalike
            self.assertEqual(e["reason"], reason)
            self.assertEqual(e["case"], case)                                # the frozen figures are exactly the page's
            self.assertEqual(e["case"]["as_of_utc"], p["meta"]["generated"])
            self.assertEqual((e["case"]["trust_score"], e["case"]["trust_band"]), (0, "Very high concern"))
            self.assertRegex(e["first_flagged_utc"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
            self.assertLessEqual(e["first_flagged_utc"], e["last_flagged_utc"])
            self.assertEqual(e["last_flagged_utc"], p["meta"]["generated"])
            self.assertIn("reads as USDT", e["why"])
            self.assertIn(e["reason"]["canonical_mint"][:6], e["why"])
            self.assertEqual(e["flagged_on"][0], e["first_flagged_utc"][:10])
        with self.assertRaises(ValueError):
            lk = {x["address"] for x in p["lookalikes"]}
            watchlist.case_from_page(p, next(r["address"] for r in p["rows"] if r["address"] not in lk))   # a token it did not flag cannot be added

    def test_it_never_changes_a_score_or_the_lookalike_list(self):
        for src in (PINNED, ZERO):
            p = watchlist.payload_of_page(src)
            before = [tm.score_for(p, x)["score"] for x in p["rows"] + p["lookalikes"]]
            h = page.render(p, pvp.METHOD_HTML, pvp.DISCLAIMER, p["meta"]["generated"])
            q = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', h, re.S).group(1))
            self.assertEqual(len(q["watchlist"]), 2)
            self.assertEqual(q["lookalikes"], json.loads(json.dumps(p["lookalikes"])))
            self.assertEqual([tm.score_for(q, x)["score"] for x in q["rows"] + q["lookalikes"]], before)
            self.assertNotIn("watchlist", p)                                   # render does not change the caller's payload

    def test_page_keeps_it_out_of_the_scored_set(self):
        src = page.TEMPLATE
        block = src[src.index("/* lookalike watchlist (11 Dec)"):]
        block = block[:block.index("})();") + 5]
        self.assertNotIn("LKSET[x.address]=", block)
        self.assertNotIn("LK.push", block)


if __name__ == "__main__":
    unittest.main(verbosity=1)
