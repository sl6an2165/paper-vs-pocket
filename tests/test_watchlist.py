"""The pinned lookalike watchlist (lookalike_watchlist.json): generated from every published page, only mints the detection flagged,
with when and why; display only.
Run: python3 tests/test_watchlist.py (no key, no network; the generator test needs the git history of origin/main)"""
import json, os, re, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ.setdefault("PVP_WATCHLIST_FILE", os.path.join(ROOT, "fixtures", "lookalike_watchlist_pinned.json"))   # the three pinned mints, whatever a daily run adds
sys.path.insert(0, ROOT)
import page, pvp, trustmeter as tm, watchlist  # noqa: E402

FIRST = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-05_index.html")
PINNED = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html")
ZERO = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-10_index.html")
WATCH = os.path.join(ROOT, "lookalike_watchlist.json")
EXPECTED = ["8dusxw", "6FUsoD", "8ru8En"]       # 8ru8En: the USDC lookalike flagged on the 5 Dec 2026 page only


def have_published_history():
    r = subprocess.run(["git", "-C", ROOT, "rev-parse", "--verify", "-q", watchlist.PUBLISHED_REF + "^{commit}"], capture_output=True)
    return r.returncode == 0


class Watchlist(unittest.TestCase):
    def test_it_is_loaded_from_the_file_and_holds_exactly_the_three_mints(self):
        w = watchlist.load()
        self.assertEqual([e["address"][:6] for e in w], EXPECTED)
        self.assertEqual(watchlist.load(os.path.join(tempfile.mkdtemp(), "missing.json")), [])

    def test_every_entry_matches_the_published_page_it_was_last_flagged_on(self):
        pages = {"8509a36": FIRST, "a7e2669": PINNED}
        for e in watchlist.load():
            p = watchlist.payload_of_page(pages[e["last_flagged_commit"]])
            reason, case = watchlist.case_from_page(p, e["address"])        # raises unless the page flagged it as a lookalike
            self.assertEqual(e["reason"], reason, e["address"][:6])
            self.assertEqual(e["case"], case, e["address"][:6])              # the frozen figures are exactly the page's
            self.assertEqual(e["case"]["as_of_utc"], p["meta"]["generated"])
            self.assertRegex(e["first_flagged_utc"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
            self.assertLessEqual(e["first_flagged_utc"], e["last_flagged_utc"])
            self.assertEqual(e["last_flagged_utc"], p["meta"]["generated"])
            self.assertIn("reads as %s" % e["reason"]["looks_like"], e["why"])
            self.assertIn(e["reason"]["canonical_mint"][:6], e["why"])
            self.assertEqual(e["flagged_on"][0], e["first_flagged_utc"][:10])

    def test_dates_and_run_counts(self):
        by = {e["address"][:6]: e for e in watchlist.load()}
        self.assertEqual({k: (v["first_flagged_utc"], v["last_flagged_utc"], v["published_runs_flagged"]) for k, v in by.items()}, {
            "8dusxw": ("2026-12-05 11:57", "2026-12-09 17:23", 9),
            "6FUsoD": ("2026-12-05 11:57", "2026-12-09 17:23", 9),
            "8ru8En": ("2026-12-05 11:57", "2026-12-05 11:57", 1)})
        self.assertEqual(by["8ru8En"]["reason"]["looks_like"], "USDC")
        self.assertEqual(by["8ru8En"]["reason"]["letters"], [])
        self.assertIn("not the one CoinGecko lists for USDC", by["8ru8En"]["why"])

    def test_it_records_whether_each_detection_was_inside_the_top_60(self):
        by = {e["address"][:6]: e for e in watchlist.load()}
        self.assertEqual({k: (v["in_top_runs"], v["outside_top_runs"]) for k, v in by.items()}, {
            "8dusxw": (9, []), "6FUsoD": (9, []), "8ru8En": (0, ["2026-12-05 11:57"])})   # 8ru8En came from the extra USDT/USDC pool search
        self.assertEqual(by["8dusxw"]["top_sizes"], [56, 60])

    def test_the_page_says_what_the_watchlist_covers_and_does_not_say_flagged(self):
        src = open(os.path.join(ROOT, "page.py")).read()
        self.assertIn("We only check the top 60 tokens by 24h volume each run, plus a pool search for USDT and USDC", src)
        self.assertIn("detected as a lookalike each time", src)
        self.assertNotIn("Watchlist: flagged", src)

    def test_a_token_the_detection_did_not_flag_cannot_be_added(self):
        p = watchlist.payload_of_page(FIRST)
        lk = {x["address"] for x in p["lookalikes"]}
        with self.assertRaises(ValueError):
            watchlist.case_from_page(p, next(r["address"] for r in p["rows"] if r["address"] not in lk))

    @unittest.skipUnless(have_published_history(), "no origin/main history")
    def test_the_committed_file_is_what_the_generator_builds(self):
        """The daily run regenerates the file before each run, so by the next day it is one run behind origin/main. The test therefore builds
        from the last page the committed file records (not from today's origin/main) and expects exactly the committed entries."""
        with open(WATCH, encoding="utf-8") as f:
            committed = json.load(f)
        last = committed["published_runs"][-1]["last_commit"]
        built = watchlist.build(ref=last)
        added = {e["address"]: e.get("added_utc") for e in committed["entries"]}
        for e in built["entries"]:
            e["added_utc"] = added.get(e["address"], e["added_utc"])
        self.assertEqual(built["entries"], committed["entries"])              # regenerate with: python3 watchlist.py --build
        self.assertEqual(built["published_runs"], committed["published_runs"])
        self.assertGreaterEqual(len(built["published_runs"]), 1)
        flagged = {a for r in built["published_runs"] for a in r["lookalikes"]}
        self.assertEqual(flagged, {e["address"] for e in committed["entries"]})   # nothing the detection flagged on a published page is left out
        self.assertLessEqual(set(EXPECTED), {e["address"][:6] for e in committed["entries"]})   # the three known mints stay (a later daily run may add more)

    def test_the_pinned_copy_used_by_the_other_tests_has_the_three_known_mints(self):
        with open(os.path.join(ROOT, "fixtures", "lookalike_watchlist_pinned.json"), encoding="utf-8") as f:
            pinned = json.load(f)["entries"]
        self.assertEqual([e["address"][:6] for e in pinned], EXPECTED)
        self.assertLessEqual({e["address"] for e in pinned}, {e["address"] for e in watchlist.load(WATCH)})   # the daily run only adds

    def test_it_never_changes_a_score_or_the_lookalike_list(self):
        for src in (PINNED, ZERO):
            p = watchlist.payload_of_page(src)
            before = [tm.score_for(p, x)["score"] for x in p["rows"] + p["lookalikes"]]
            h = page.render(p, pvp.METHOD_HTML, pvp.DISCLAIMER, p["meta"]["generated"])
            q = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', h, re.S).group(1))
            self.assertEqual([e["address"][:6] for e in q["watchlist"]], EXPECTED)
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
