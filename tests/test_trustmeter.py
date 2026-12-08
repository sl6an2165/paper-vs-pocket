"""Liquidity trust meter: rules, the lookalike cap, the liquidity-credit rule, and Python/JS parity.
Run: python3 tests/test_trustmeter.py (no key, no network; the parity tests need node)"""
import itertools, json, os, shutil, subprocess, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import trustmeter as tm  # noqa: E402
import gen_trust_fixture as gen  # noqa: E402

FIXTURE = os.path.join(HERE, "trust_meter_cases.json")
JS = os.path.join(ROOT, "worker", "src", "trustmeter.js")
HAVE_NODE = shutil.which("node") is not None


def case(name):
    return next(c for c in gen.CASES if c[0] == name)


def score(name):
    _, row, tr, lk = case(name)
    return tm.trust_score(row, tr, lk)


def js_scores(inputs):
    """Run trustScore from worker/src/trustmeter.js on a list of [row, trust, isLookalike] and return the results."""
    prog = ("import {trustScore} from %s; import fs from 'node:fs'; const xs = JSON.parse(fs.readFileSync(0, 'utf8'));"
            "process.stdout.write(JSON.stringify(xs.map(x => trustScore(x[0], x[1], x[2]))));" % json.dumps("file://" + JS))
    out = subprocess.run(["node", "--input-type=module", "-e", prog], input=json.dumps(inputs), capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


class Rules(unittest.TestCase):
    def test_fixture_matches_python(self):
        with open(FIXTURE) as f:
            fx = json.load(f)
        self.assertEqual(len(fx["cases"]), len(gen.CASES))
        for c in fx["cases"]:
            got = json.loads(json.dumps(tm.trust_score(c["row"], c["trust"], c["is_lookalike"])))
            self.assertEqual(got, c["expect"], c["name"])

    def test_start_at_100_and_deduct(self):
        res = score("clean_established")
        self.assertEqual(res["score"], 100)
        self.assertEqual(res["band"], "Higher")
        res = score("unstable_uses_worst_gap")   # unstable -20, gap 1,000x+ -20
        self.assertEqual(res["score"], 100 - 20 - 20)
        self.assertEqual([(i["key"], i["points"]) for i in res["items"] if i["points"]], [("UNSTABLE", -20), ("GAP_1000", -20)])

    def test_score_is_sum_of_shown_points_when_not_capped_or_clamped(self):
        for name, row, tr, lk in gen.CASES:
            res = tm.trust_score(row, tr, lk)
            if res["scored"] and not res["capped"] and res["score"] > 0:
                self.assertEqual(res["score"], 100 + sum(i["points"] for i in res["items"]), name)

    def test_clamped_to_0_100(self):
        self.assertEqual(score("floor_at_zero")["score"], 0)
        for name, row, tr, lk in gen.CASES:
            s = tm.trust_score(row, tr, lk)["score"]
            self.assertTrue(s is None or 0 <= s <= 100, name)

    def test_bands(self):
        self.assertEqual([tm.band_of(s)[0] for s in (100, 80, 79, 50, 49, 25, 24, 0)],
                         ["Higher", "Higher", "Mixed", "Mixed", "Low", "Low", "Very low", "Very low"])
        self.assertEqual(tm.band_of(30)[1], "red")
        self.assertEqual(tm.band_of(60)[1], "amber")
        self.assertEqual(tm.band_of(90)[1], "green")

    def test_tier_boundaries(self):
        k = lambda n: [i["key"] for i in score(n)["items"] if i["key"].startswith(("GAP", "EXIT"))]
        self.assertEqual(k("gap_boundary_99_99")[0], "GAP_OK")
        self.assertEqual(k("gap_boundary_100")[0], "GAP_100")
        self.assertEqual(k("gap_boundary_1000")[0], "GAP_1000")
        self.assertEqual(k("gap_boundary_100000")[0], "GAP_100000")
        self.assertIn("EXIT_10", k("exit_boundary_10"))
        self.assertIn("EXIT_50", k("exit_boundary_50"))

    def test_nothing_measured_or_unknown_other_side_is_not_scored(self):
        for n in ("nothing_measured_is_not_scored", "not_scored_when_other_side_unknown"):
            res = score(n)
            self.assertFalse(res["scored"])
            self.assertIsNone(res["score"])
            self.assertIn("not scored", res["line"])

    def test_every_line_carries_the_disclaimer_and_avoids_verdict_words(self):
        for name, row, tr, lk in gen.CASES:
            line = tm.trust_score(row, tr, lk)["line"]
            self.assertIn("Educational, not investment advice.", line, name)
            for bad in ("safe", "buy", "avoid", "scam"):
                self.assertNotIn(bad, line.lower().replace("not investment", ""), name)
        for _, label, _, _, hlp in tm.RULES:
            for bad in (" safe", " buy ", "avoid", " scam"):
                self.assertNotIn(bad, " " + (label + " " + hlp).lower() + " ")

    def test_line_lists_the_flags_that_moved_the_score(self):
        line = score("circular_with_real_other_side_MONERO_like")["line"]
        self.assertIn("25/100 (Low)", line)
        self.assertIn("pool value is circular \u221220", line)
        self.assertIn("pool liquidity not counted \u221250", line)


class LookalikeAndLiquidity(unittest.TestCase):
    def test_fake_with_huge_liquidity_scores_below_genuine_with_little(self):
        fake, genuine = score("fake_high_liquidity"), score("genuine_low_liquidity")
        self.assertLess(fake["score"], genuine["score"])
        self.assertEqual(fake["level"], "red")
        self.assertGreaterEqual(genuine["score"], 50)
        # the fake has a pristine gap/exit profile and $500M on the token side; none of it earns credit
        _, row, _, _ = case("fake_high_liquidity")
        self.assertGreater(row["main_pool_token_side_usd"], 1e8)
        self.assertEqual([i["key"] for i in fake["items"] if i["level"] == "green" and i["key"].startswith(("GAP", "EXIT"))], [])
        self.assertIn("NOT_CREDITED", [i["key"] for i in fake["items"]])

    def test_lookalike_stays_in_red_band_for_any_liquidity_profile(self):
        """Exhaustive grid: no combination of liquidity numbers lifts a lookalike out of the red band."""
        grid = itertools.product([True, False, None], [True, False], [True, False], [None, 0.0, 0.5, 20.0, 80.0],
                                 [None, 0.1, 50.0, 5e3, 5e9], [None, {"mint_authority_set": False, "freeze_authority_set": False},
                                                               {"mint_authority_set": True, "freeze_authority_set": True}],
                                 [0.0, 1e-3, 0.7, 1.0], [""," | ".join(["CONCENTRATED", "SUSPECT TOP POOL"])])
        n = 0
        for other_real, other_lk, unstable, loss, gap, trust, share, flags in grid:
            row = dict(main_pool_other_real=other_real, main_pool_other_is_lookalike=other_lk, unstable=unstable, circular_tvl=False,
                       flags=flags, gap_ratio=gap, gap_max=gap, sell_10k_loss_pct_main=loss, main_pool_token_side_usd=share * 1e9,
                       token_side_reserve_all_pools_usd=1e9)
            res = tm.trust_score(row, trust, True)
            if res["scored"]:
                n += 1
                self.assertLessEqual(res["score"], tm.LOOKALIKE_CAP)
                self.assertEqual(res["level"], "red")
        self.assertGreater(n, 1000)

    def test_cap_guard_holds_even_if_the_points_were_changed(self):
        saved = list(tm.RULES)
        try:
            tm.RULES[:] = [(k, l, (0 if k == "NOT_CREDITED" else -5 if k == "LOOKALIKE" else p), f, h) for k, l, p, f, h in saved]
            tm.RULE.update({r[0]: r for r in tm.RULES})
            res = score("fake_high_liquidity")
            self.assertEqual(res["score"], tm.LOOKALIKE_CAP)
            self.assertTrue(res["capped"])
            self.assertIn("Capped at %d because it is a lookalike mint" % tm.LOOKALIKE_CAP, res["line"])
        finally:
            tm.RULES[:] = saved
            tm.RULE.update({r[0]: r for r in tm.RULES})

    def test_cap_sits_inside_the_red_band(self):
        self.assertEqual(tm.band_of(tm.LOOKALIKE_CAP)[1], "red")

    def test_liquidity_does_not_count_next_to_another_lookalike_or_circular_tvl(self):
        for n in ("fake_paired_with_fake_8dusxw_like", "fake_circular_6FUsoD_like", "circular_with_real_other_side_MONERO_like"):
            keys = [i["key"] for i in score(n)["items"]]
            self.assertIn("NOT_CREDITED", keys, n)
            self.assertFalse([k for k in keys if k.startswith(("GAP", "EXIT"))], n)
        # a non-lookalike token whose only pool partner is a lookalike
        _, row, tr, _ = case("clean_established")
        row = dict(row, main_pool_other_is_lookalike=True, main_pool_other_real=False)
        res = tm.trust_score(row, tr, False)
        self.assertIn("another lookalike", [i for i in res["items"] if i["key"] == "NOT_CREDITED"][0]["detail"])

    def test_liquidity_counts_when_other_side_is_real(self):
        keys = [i["key"] for i in score("clean_established")["items"]]
        self.assertIn("GAP_OK", keys)
        self.assertNotIn("NOT_CREDITED", keys)

    def test_unreal_other_side_only_matters_when_that_pool_carries_the_liquidity(self):
        self.assertNotIn("NOT_CREDITED", [i["key"] for i in score("shared_pool_with_unlisted_token_SOL_like")["items"]])
        self.assertIn("NOT_CREDITED", [i["key"] for i in score("other_side_unreal_and_holds_all_liquidity")["items"]])
        self.assertIn("NOT_CREDITED", [i["key"] for i in score("other_side_unreal_share_unknown")["items"]])


class Docs(unittest.TestCase):
    def test_methodology_md_shows_the_same_table(self):
        with open(os.path.join(ROOT, "METHODOLOGY.md")) as f:
            md = f.read()
        self.assertIn(tm.rules_markdown(), md)
        self.assertIn("hard cap", md.lower())
        self.assertIn("Educational, not investment advice", md)


@unittest.skipUnless(HAVE_NODE, "node not installed")
class JsParity(unittest.TestCase):
    def test_js_matches_fixture(self):
        with open(FIXTURE) as f:
            fx = json.load(f)
        got = js_scores([[c["row"], c["trust"], c["is_lookalike"]] for c in fx["cases"]])
        for c, g in zip(fx["cases"], got):
            self.assertEqual(g, c["expect"], c["name"])

    def test_js_matches_python_on_the_grid(self):
        inputs, want = [], []
        for other_real, other_lk, unstable, circ, loss, gap, share, lk in itertools.product(
                [True, False, None], [True, False], [True, False], [True, False], [None, 0.0, 10.0, 49.9, 50.0, 99.0],
                [None, 0.5, 99.99, 100.0, 1000.0, 99999.0, 1e5, 1e10], [None, 0.0, 0.3, 0.5, 1.0], [True, False]):
            row = dict(main_pool_other_real=other_real, main_pool_other_is_lookalike=other_lk, unstable=unstable, circular_tvl=circ,
                       flags="CONCENTRATED | SUSPECT TOP POOL" if unstable else "", gap_ratio=gap, gap_max=None if gap is None else gap * 3,
                       sell_10k_loss_pct_main=loss, main_pool_token_side_usd=None if share is None else share * 1e6,
                       token_side_reserve_all_pools_usd=None if share is None else 1e6)
            tr = {"mint_authority_set": bool(loss and loss > 20), "freeze_authority_set": False} if loss is not None else None
            inputs.append([row, tr, lk])
            want.append(json.loads(json.dumps(tm.trust_score(row, tr, lk))))
        self.assertGreater(len(inputs), 5000)
        got = js_scores(inputs)
        bad = [i for i, (g, w) in enumerate(zip(got, want)) if g != w]
        self.assertEqual(bad[:3], [], "Python and JS disagree; first inputs: %s" % [inputs[i] for i in bad[:1]])

    def test_page_inlines_the_same_js(self):
        import page
        with open(JS) as f:
            src = f.read()
        self.assertIn("function trustScore(row, trust, isLookalike)", page.trust_js())
        self.assertNotIn("export ", page.trust_js())
        self.assertEqual(page.trust_js().replace("\n", ""), src.replace("export ", "").replace("\n", ""))


@unittest.skipUnless(HAVE_NODE, "node not installed")
class BlinkParity(unittest.TestCase):
    """The Python Blink server and the Cloudflare Worker must give the same trust line for the same published snapshot."""

    def worker_descriptions(self, mints):
        prog = ("import worker from %s; import fs from 'node:fs'; const data = fs.readFileSync(%s, 'utf8');"
                "globalThis.fetch = async (u) => String(u).endsWith('blink-data.json') ? new Response(data) : new Response('no', {status: 500});"
                "const out = {}; for (const m of JSON.parse(process.argv[1])) {"
                " const r = await worker.fetch(new Request('https://w/api/actions/liquidity-check?mint=' + m, {method: 'POST', body: '{}'}), {SITE_URL: 'https://s.example/'}, {});"
                " out[m] = (await r.json()).links.next.action.description; }"
                "process.stdout.write(JSON.stringify(out));" % (
                    json.dumps("file://" + os.path.join(ROOT, "worker", "src", "index.js")), json.dumps(os.path.join(ROOT, "docs", "blink-data.json"))))
        out = subprocess.run(["node", "--input-type=module", "-e", prog, json.dumps(mints)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_same_trust_line_in_python_server_and_worker(self):
        sys.path.insert(0, os.path.join(ROOT, "blink"))
        import server
        snap = server.load_snapshot()
        with open(os.path.join(ROOT, "docs", "blink-data.json")) as f:
            blink = json.load(f)
        mints = [r["address"] for r in blink["lookalikes"]] + [r["address"] for r in blink["rows"]][:25]
        mints = list(dict.fromkeys(mints))
        wd = self.worker_descriptions(mints)
        self.assertGreater(len(mints), 20)
        scored = 0
        for m in mints:
            res, err = server.token_result(m)
            self.assertIsNone(err)
            py, js = res["description"], wd[m]
            line = tm.score_for(snap, next(r for r in snap["rows"] + snap["lookalikes"] if r["address"] == m))["line"]
            self.assertTrue(py.startswith(line), m)
            self.assertTrue(js.startswith(line), "worker differs for %s:\n%s\n%s" % (m, js[:200], line))
            scored += 1 if "not scored" not in line else 0
        self.assertGreater(scored, 3)


class Integration(unittest.TestCase):
    def payload(self):
        import re
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as f:
            src = f.read()
        return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))

    def test_other_side_real_marking(self):
        import pvp
        looks = [{"address": "FAKE1"}, {"address": "FAKE2"}]
        rows = [{"address": "FAKE1", "main_pool_other_mint": "FAKE2"}, {"address": "A", "main_pool_other_mint": "SOLMINT"},
                {"address": "B", "main_pool_other_mint": "UNLISTED"}, {"address": "C", "main_pool_other_mint": ""},
                {"address": "D", "main_pool_other_mint": "FAKE1"}]
        pvp.mark_other_side_real(rows, looks, {"SOLMINT", "FAKE1"})
        self.assertEqual([r["main_pool_other_real"] for r in rows], [False, True, False, None, False])
        rows2 = [{"address": "B", "main_pool_other_mint": "UNLISTED"}]
        pvp.mark_other_side_real(rows2, [], {"SOLMINT"}, have_list=False)   # no CoinGecko list: unknown, never guessed
        self.assertIsNone(rows2[0]["main_pool_other_real"])

    def test_annotate_uses_listed_mints_and_canonical(self):
        import page
        p = {"meta": {"canonical": {"USDC": "USDCMINT"}}, "lookalikes": [{"address": "FAKE", "main_pool_other_mint": ""}],
             "rows": [{"address": "A", "main_pool_other_mint": "USDCMINT"}, {"address": "B", "main_pool_other_mint": "LISTED"},
                      {"address": "C", "main_pool_other_mint": "NOBODY"}, {"address": "D", "main_pool_other_mint": "FAKE"}], "cases": []}
        page.annotate_other_side(p)   # no list: only canonical mints are known to be real
        self.assertEqual([r["main_pool_other_real"] for r in p["rows"]], [True, None, None, False])
        for r in p["rows"]:
            r["main_pool_other_real"] = None
        page.annotate_other_side(p, {"LISTED"})
        self.assertEqual([r["main_pool_other_real"] for r in p["rows"]], [True, True, False, False])

    def test_published_page_has_the_meter_everywhere(self):
        import page, pvp
        html = page.render(self.payload(), pvp.METHOD_HTML.replace("__GAP__", "100").replace("__LOSS__", "10").replace("__THIN__", "50,000").replace("__DROP__", "20"), pvp.DISCLAIMER, "x")
        for needle in ("function tmMeter(", "role','meter'", "Educational, not investment advice.", "How this score was made",
                       "['Liquidity trust','l w']", "TMGLYPH={red:", "id=\"trustmeter\"", "hard-capped inside the red band"):
            self.assertIn(needle, html, needle)
        self.assertNotIn("__TRUSTJS__", html)

    def test_readme_block_carries_the_score_and_disclaimer(self):
        import pvp
        p = self.payload()
        md = pvp.readme_findings(p)
        self.assertIn("Liquidity trust 0/100 (Very low)", md)
        self.assertIn("Liquidity trust meter (0/100, Very low)", md)
        self.assertIn("METHODOLOGY.md#liquidity-trust-meter", md)
        self.assertIn("Educational, not investment advice.", md)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn(md, f.read())   # the committed README block is what the generator produces from the committed page

    def test_blink_data_json_has_the_meter_inputs_and_matches_the_page(self):
        import pvp
        with open(os.path.join(ROOT, "docs", "blink-data.json")) as f:
            b = json.load(f)
        for k in ("main_pool_other_real", "main_pool_other_is_lookalike", "circular_tvl", "main_pool_token_side_usd"):
            self.assertIn(k, b["rows"][0])
        p = self.payload()
        for r in b["rows"] + b["lookalikes"]:
            self.assertEqual(tm.score_for(b, r)["score"], tm.score_for(p, next(x for x in p["rows"] + p["lookalikes"] if x["address"] == r["address"]))["score"], r["address"])

    def test_headline_scores_on_the_published_snapshot(self):
        p = self.payload()
        s = lambda pre: tm.score_for(p, next(x for x in p["rows"] + p["lookalikes"] if x["address"].startswith(pre)))
        self.assertEqual((s("8dusxw")["score"], s("8dusxw")["level"]), (0, "red"))
        self.assertEqual((s("6FUsoD")["score"], s("6FUsoD")["level"]), (0, "red"))
        for x in p["lookalikes"]:
            self.assertLessEqual(tm.score_for(p, x)["score"], tm.LOOKALIKE_CAP)
        monero = [x for x in p["rows"] if x["address"].startswith("2HeAfX")][0]
        self.assertEqual(tm.score_for(p, monero)["score"], 25)
        self.assertGreaterEqual(s("So1111")["score"], 80)


@unittest.skipUnless(HAVE_NODE, "node not installed")
class PayloadParity(unittest.TestCase):
    def test_js_equals_python_for_every_published_row(self):
        import re
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as f:
            src = f.read()
        p = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', src, re.S).group(1))
        lk = {x["address"] for x in p["lookalikes"]}
        rows = p["rows"] + p["lookalikes"] + p["cases"]
        inputs = [[r, p["trust"].get(r["address"]), r["address"] in lk] for r in rows]
        got = js_scores(inputs)
        for r, i, g in zip(rows, inputs, got):
            self.assertEqual(g, json.loads(json.dumps(tm.trust_score(*i))), r["address"])
        self.assertGreater(len(rows), 60)


if __name__ == "__main__":
    unittest.main()
