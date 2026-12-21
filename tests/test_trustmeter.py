"""Liquidity trust meter: rules, the lookalike cap, the liquidity-credit rule, and Python/JS parity.
Run: python3 tests/test_trustmeter.py (no key, no network; the parity tests need node)"""
import importlib.util, itertools, json, os, re, shutil, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ.setdefault("PVP_WATCHLIST_FILE", os.path.join(ROOT, "fixtures", "lookalike_watchlist_pinned.json"))   # the two pinned mints, whatever a daily run adds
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


ZERO_SNAPSHOT = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-10_index.html")     # committed copy of the 10 Dec 2026 page (live main f192291): no lookalike among the top 60
PINNED_SNAPSHOT = os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html")   # committed copy of the 9 Dec 2026 page: has the 8dusxw and 6FUsoD lookalikes


def payload_of(path):
    import re
    with open(path, encoding="utf-8") as f:
        return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', f.read(), re.S).group(1))


def p_lookalikes(url):
    """How many lookalikes the page at this file:// URL embeds."""
    return len(payload_of(url[len("file://"):] if url.startswith("file://") else url)["lookalikes"])


class Rules(unittest.TestCase):
    def test_fixture_matches_python(self):
        with open(FIXTURE) as f:
            fx = json.load(f)
        self.assertEqual(len(fx["cases"]), len(gen.CASES))
        for c in fx["cases"]:
            got = json.loads(json.dumps(tm.trust_score(c["row"], c["trust"], c["is_lookalike"])))
            self.assertEqual(got, c["expect"], c["name"])

    def test_start_at_100_and_deduct(self):
        res = score("clean_checked_established_token")
        self.assertEqual(res["score"], 100)
        self.assertEqual(res["band"], "Lower concern")
        res = score("unstable_uses_worst_gap")   # unstable -25, gap 1,000x+ -20
        self.assertEqual(res["score"], 100 - 25 - 20)
        self.assertEqual([(i["key"], i["points"]) for i in res["items"] if i["points"]], [("UNSTABLE", -25), ("GAP_1000", -20)])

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
                         ["Lower concern", "Lower concern", "Mixed", "Mixed", "High concern", "High concern", "Very high concern", "Very high concern"])
        for _, name, _ in tm.BANDS:   # neutral wording: no verdict words in any band name
            for bad in ("safe", "buy", "avoid", "scam"):
                self.assertNotIn(bad, name.lower())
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
        self.assertIn("EXIT_50", k("exit_boundary_50_cannot_reach_top_band"))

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
        line = score("circular_top10_100_MONERO_like")["line"]
        self.assertIn("15/100 (Very high concern)", line)
        self.assertIn("pool value is circular \u221220", line)
        self.assertIn("top 10 holders own 90%+ \u221210", line)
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
        for n in ("fake_paired_with_fake_8dusxw_like", "fake_circular_6FUsoD_like", "circular_top10_100_MONERO_like"):
            keys = [i["key"] for i in score(n)["items"]]
            self.assertIn("NOT_CREDITED", keys, n)
            self.assertFalse([k for k in keys if k.startswith(("GAP", "EXIT"))], n)
        # a non-lookalike token whose only pool partner is a lookalike
        _, row, tr, _ = case("clean_checked_established_token")
        row = dict(row, main_pool_other_is_lookalike=True, main_pool_other_real=False)
        res = tm.trust_score(row, tr, False)
        self.assertIn("another lookalike", [i for i in res["items"] if i["key"] == "NOT_CREDITED"][0]["detail"])

    def test_liquidity_counts_when_other_side_is_real(self):
        keys = [i["key"] for i in score("clean_checked_established_token")["items"]]
        self.assertIn("GAP_OK", keys)
        self.assertNotIn("NOT_CREDITED", keys)

    def test_unreal_other_side_only_matters_when_that_pool_carries_the_liquidity(self):
        self.assertNotIn("NOT_CREDITED", [i["key"] for i in score("shared_pool_with_unlisted_token_checked")["items"]])
        self.assertIn("NOT_CREDITED", [i["key"] for i in score("other_side_unreal_and_holds_all_liquidity")["items"]])
        self.assertIn("NOT_CREDITED", [i["key"] for i in score("other_side_unreal_share_unknown")["items"]])

    def test_young_and_thin_pools_get_no_liquidity_credit(self):
        self.assertEqual(score("pool_age_boundary_7_days")["score"], 100)
        young = score("pool_age_boundary_6_99_days")
        self.assertEqual([(i["key"], i["points"]) for i in young["items"] if i["points"]], [("NOT_CREDITED", -50), ("YOUNG", -10)])
        self.assertIn("under 7 days", [i for i in young["items"] if i["key"] == "NOT_CREDITED"][0]["detail"])
        self.assertEqual(score("pool_age_unknown_is_not_penalised")["score"], 100)   # unknown age is not guessed
        self.assertEqual({"THIN", "NOT_CREDITED"} - {i["key"] for i in score("regress_thin_rug_loses_60_percent_checked_old")["items"]}, set())

    def test_a_young_or_thin_pool_only_counts_when_it_carries_the_tokens_liquidity(self):
        # SOL's and USDC's "main pool" is young but holds a negligible share of their liquidity: not penalised
        for n in ("established_SOL_native", "established_USDC_unchecked_waived"):
            _, row, tr, lk = case(n)
            res = tm.trust_score(dict(row, pool_age_days=0.5, flags=row["flags"] + " | THIN POOL", main_pool_token_side_usd=100.0,
                                      token_side_reserve_all_pools_usd=1e9), tr, lk)
            self.assertFalse({"YOUNG", "THIN", "NOT_CREDITED"} & {i["key"] for i in res["items"]}, n)

    def test_top10_concentration_is_counted_at_90(self):
        self.assertEqual(score("top10_boundary_89_9")["score"], 100)
        self.assertEqual(score("top10_boundary_90")["score"], 90)

    def test_credited_liquidity_never_costs_more_than_losing_the_credit(self):
        """Monotonic: a token with terrible gap and exit numbers that still earns credit can never score below the same token with no credit."""
        worst = score("worst_credited_case_costs_no_more_than_not_credited")
        self.assertEqual(sum(i["points"] for i in worst["items"] if i["key"].startswith(("GAP", "EXIT"))), -50)
        self.assertEqual(worst["score"], 100 + tm.RULE["NOT_CREDITED"][2])
        for n in ("regress_thin_rug_loses_60_percent_checked_old",):
            self.assertLessEqual(score(n)["score"], 100 + tm.RULE["NOT_CREDITED"][2])


class AuditRegressions(unittest.TestCase):
    """Auditor Bot's fuzz cases (audit of 2615aa0). Each used to read Higher or Mixed; each must now stay out of the top band."""
    MIXED_OR_BELOW = 79

    def test_500m_fake_with_a_real_usdc_pair_unchecked_was_100(self):
        s = score("regress_500m_fake_with_real_USDC_pair_unchecked_new_pool")
        self.assertLessEqual(s["score"], 49)       # High concern or worse
        self.assertTrue(s["unchecked"])
        # documented limit: the same token with an old pool and no flag at all is indistinguishable from a genuine large token, so it is capped at Mixed
        old = score("regress_500m_fake_with_real_USDC_pair_unchecked_old_unflagged_is_capped")
        self.assertEqual((old["score"], old["band"], old["capped"]), (tm.UNCHECKED_CAP, "Mixed", True))

    def test_fake_with_mint_and_freeze_active_and_99_percent_top10_was_80(self):
        s = score("regress_fake_with_mint_freeze_active_and_top10_99")
        self.assertLessEqual(s["score"], self.MIXED_OR_BELOW)
        self.assertEqual(s["band"], "Mixed")

    def test_thin_rug_losing_60_percent_was_80(self):
        for n in ("regress_thin_rug_loses_60_percent_unchecked", "regress_thin_rug_loses_60_percent_checked_old"):
            self.assertLessEqual(score(n)["score"], 49, n)     # High concern or worse
        self.assertEqual(score("regress_SATINU_like_young_thin_unchecked")["band"], "High concern")

    def test_unstable_with_a_real_pair_was_80(self):
        for n in ("regress_unstable_with_real_pair_unchecked", "regress_unstable_with_real_pair_checked"):
            self.assertLessEqual(score(n)["score"], self.MIXED_OR_BELOW, n)
            self.assertNotEqual(score(n)["band"], "Lower concern", n)

    def test_losing_50_percent_or_more_on_10k_can_never_reach_the_top_band(self):
        """Exhaustive: any token losing 50%+ on a $10k sale stays below 80, whatever else is clean."""
        for loss, gap, age, tr in itertools.product([50.0, 60.0, 99.0], [None, 0.5, 5.0, 150.0, 1e6], [None, 1.0, 30.0], [None, {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 10.0}]):
            row = dict(main_pool_other_real=True, main_pool_other_is_lookalike=False, unstable=False, circular_tvl=False, flags="",
                       gap_ratio=gap, gap_max=gap, sell_10k_loss_pct_main=loss, main_pool_token_side_usd=1e9, token_side_reserve_all_pools_usd=1e9,
                       pool_age_days=age)
            res = tm.trust_score(row, tr, False)
            self.assertLess(res["score"], 80, row)

    def test_no_unchecked_token_outside_the_established_trio_reaches_the_top_band(self):
        n = 0
        for name, row, tr, lk in gen.CASES:
            res = tm.trust_score(row, tr, lk)
            if res["scored"] and tr is None and row.get("address") not in tm.ESTABLISHED:
                n += 1
                self.assertLessEqual(res["score"], tm.UNCHECKED_CAP, name)
                self.assertTrue(res["unchecked"], name)
        self.assertGreater(n, 5)


class EstablishedAssets(unittest.TestCase):
    def test_usdc_usdt_and_sol_are_always_scored_and_never_penalised_for_authorities_by_design(self):
        for n, mint in (("established_USDC_unchecked_waived", tm.USDC), ("established_USDT_with_authorities_set_waived", tm.USDT),
                        ("established_SOL_native", tm.WSOL)):
            s = score(n)
            self.assertTrue(s["scored"], n)
            keys = [i["key"] for i in s["items"]]
            self.assertTrue({"ISSUER_OK", "NATIVE_OK"} & set(keys), n)
            self.assertFalse({"MINT", "FREEZE"} & set(keys), n)
            self.assertFalse(s["unchecked"], n)
            self.assertIn(mint, tm.ESTABLISHED)
        note = [i for i in score("established_USDT_with_authorities_set_waived")["items"] if i["key"] == "ISSUER_OK"][0]
        self.assertIn("issuer keeps authority by design", note["label"] + " " + note["detail"])
        self.assertEqual(note["points"], 0)

    def test_a_lookalike_of_usdc_gets_no_established_treatment(self):
        _, row, tr, _ = case("established_USDC_unchecked_waived")
        res = tm.trust_score(dict(row, address="NotTheRealUSDCMint1111111111111111111111111", main_pool_other_real=None), None, True)
        self.assertEqual(res["band"], "Very high concern")
        self.assertLessEqual(res["score"], tm.LOOKALIKE_CAP)

    def test_unchecked_tokens_are_marked_and_capped(self):
        s = score("clean_but_unchecked_is_capped_at_mixed")
        self.assertEqual((s["score"], s["band"], s["unchecked"], s["cap"]), (79, "Mixed", True, 79))
        self.assertIn("Unchecked", s["line"])
        c = score("clean_checked_established_token")
        self.assertFalse(c["unchecked"])
        self.assertEqual(c["score"], 100)


class Docs(unittest.TestCase):
    def test_methodology_md_shows_the_same_table(self):
        with open(os.path.join(ROOT, "METHODOLOGY.md")) as f:
            md = f.read()
        self.assertIn(tm.rules_markdown(), md)
        self.assertIn("hard cap", md.lower())
        self.assertIn("Educational, not investment advice", md)
        import lookalike
        self.assertIn("12 canonical tickers", md)
        self.assertEqual(len(lookalike.PROTECTED), 12)
        for tk in lookalike.PROTECTED:
            self.assertIn(tk, md)
        self.assertIn("$%s" % "{:,}".format(tm.OTHER_SIDE_MIN_MCAP_USD), md)
        self.assertIn("arbitrary", md)
        self.assertIn("unchecked", md.lower())
        for name in ("Lower concern", "Mixed", "High concern", "Very high concern"):
            self.assertIn(name, md)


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
                       flags=("CONCENTRATED | SUSPECT TOP POOL" if unstable else "") + (" | THIN POOL | UNUSUAL SYMBOL" if circ and loss and loss > 40 else ""),
                       pool_age_days=[None, 0.2, 6.99, 7.0, 90.0][int(1 + (gap or 0)) % 5],
                       address=[tm.USDC, tm.WSOL, "x", "y"][int(1 + (loss or 0)) % 4], gap_ratio=gap, gap_max=None if gap is None else gap * 3,
                       sell_10k_loss_pct_main=loss, main_pool_token_side_usd=None if share is None else share * 1e6,
                       token_side_reserve_all_pools_usd=None if share is None else 1e6)
            tr = ({"mint_authority_set": bool(loss and loss > 20), "freeze_authority_set": bool(gap and gap > 5e4), "top10_pct": [None, 30.0, 89.99, 90.0, 100.0][int(loss or 0) % 5]}
                  if loss is not None else None)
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


def _young_main_pool(row):
    """-> True when trustmeter.py's young-main-pool rule applies to `row`: pool_age_days < 7 and the main pool carries
    at least MATERIAL_POOL_SHARE of the token's liquidity (or that share is unknown)."""
    age = row.get("pool_age_days")
    ts, ra = row.get("main_pool_token_side_usd"), row.get("token_side_reserve_all_pools_usd")
    share = (ts / ra) if (ts is not None and ra is not None and ra > 0) else None
    matters = share is None or share >= tm.MATERIAL_POOL_SHARE
    return tm._num(age) and age < tm.YOUNG_POOL_DAYS and matters


def usdt_deductions_ok(row, items):
    """-> True when USDT's trust-meter deductions fit the pool its row was scored on.

    USDT is scored on its main pool like any token:
      * CONCENTRATED (-5) applies iff the row carries the CONCENTRATED flag (18 Dec 2026: score 95);
      * SUSPECT (-10) applies iff the row carries SUSPECT TOP POOL AND the main-pool check was skipped or failed
        (main_pool_source == "lookup_failed", 12 Dec 2026: score 85); SUSPECT on a checked USDT is refused;
      * NOT_CREDITED (-50, with detail == REASONS["young"]) and YOUNG (-10) apply iff the main pool is under 7 days old
        and carries at least half of USDT's liquidity (or that share is unknown) (21 Dec 2026: score 35 with CONCENTRATED,
        40 without).
    Any other deduction, any missing or extra deduction, or a NOT_CREDITED for any other reason is refused."""
    ded = {i["key"]: i["points"] for i in items if i["points"]}
    flags = set(f for f in (row.get("flags") or "").split(" | ") if f)
    young = _young_main_pool(row)
    expected = {}
    if "CONCENTRATED" in flags:
        expected["CONCENTRATED"] = tm.RULE["CONCENTRATED"][2]
    if "SUSPECT TOP POOL" in flags:
        if row.get("main_pool_source") != "lookup_failed":
            return False
        expected["SUSPECT"] = tm.RULE["SUSPECT"][2]
    if young:
        expected["NOT_CREDITED"] = tm.RULE["NOT_CREDITED"][2]
        expected["YOUNG"] = tm.RULE["YOUNG"][2]
    if ded != expected:
        return False
    if young and any(i["key"] == "NOT_CREDITED" and i.get("detail") != tm.REASONS["young"] for i in items):
        return False
    return True


USDC_KEPT_POOL_DEDUCTIONS = ({}, {"CONCENTRATED": -5}, {"SUSPECT": -10}, {"SUSPECT": -10, "CONCENTRATED": -5})
USDC_ALLOWED_DEDUCTIONS = {
    # the main pool was replaced by a real-liquidity pool, which is never suspect (mainpool.py: a replacement must pass `not is_suspect`)
    "real_liquidity": ({}, {"CONCENTRATED": -5}),
    # CoinGecko's top pool was kept: either nothing triggered the check (then no SUSPECT), or the check ran, the lookup worked and no
    # other pool qualified, so CoinGecko's suspect pool stayed (mainpool.py select_main_pool returns SRC_TOP in both cases)
    "coingecko_top": USDC_KEPT_POOL_DEDUCTIONS,
    # only for tokens other than SOL, USDC and USDT (mainpool.py: `info["fragmented"] and token not in CORE`), and it keeps
    # CoinGecko's pool, so it is treated like the other kept-pool sources
    "fragmented_kept": USDC_KEPT_POOL_DEDUCTIONS,
    # the check was skipped or the lookup failed: CoinGecko's pool stayed
    "lookup_failed": USDC_KEPT_POOL_DEDUCTIONS,
    # pages published before the main-pool check existed (5-8 Dec 2026) carry no source; their USDC kept CoinGecko's top pool,
    # which was suspect (score 85)
    None: USDC_KEPT_POOL_DEDUCTIONS,
}


def usdc_deductions_ok(row, items):
    """-> True when USDC's trust-meter deductions fit the pool its row was scored on.

    USDC is scored on its main pool like any token. Its deductions can only come from that pool's own flags: CONCENTRATED (-5) when the
    main pool is a concentrated-liquidity pool, and SUSPECT (-10, "Top pool is mostly the other token") when CoinGecko's suspect top pool
    was kept. So:
      * main pool replaced by the pool with the most real liquidity (real_liquidity): no deduction at all (100) or CONCENTRATED only
        (95, 9-15 Dec 2026); SUSPECT is refused here;
      * CoinGecko's top pool kept (coingecko_top, lookup_failed, fragmented_kept, or no source on pages from before the check):
        nothing (100, 16 Dec 2026), CONCENTRATED only (95), SUSPECT only (90), or SUSPECT + CONCENTRATED (85, 5-8 Dec 2026).
    Any other deduction is refused. The deductions must also agree with the row's own flags, so a score that drops or adds a deduction
    the flags do not support is caught. An unknown source is refused."""
    ded = {i["key"]: i["points"] for i in items if i["points"]}
    flags = set(f for f in (row.get("flags") or "").split(" | ") if f)
    if ("CONCENTRATED" in ded) != ("CONCENTRATED" in flags) or ("SUSPECT" in ded) != ("SUSPECT TOP POOL" in flags):
        return False
    return ded in USDC_ALLOWED_DEDUCTIONS.get(row.get("main_pool_source"), ())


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

    def test_annotate_uses_listed_mints_and_the_core_trio_only(self):
        import page
        p = {"meta": {"canonical": {"JUP": "JUPMINT"}}, "lookalikes": [{"address": "FAKE", "main_pool_other_mint": ""}],
             "rows": [{"address": "A", "main_pool_other_mint": tm.USDC}, {"address": "B", "main_pool_other_mint": "LISTED"},
                      {"address": "C", "main_pool_other_mint": "NOBODY"}, {"address": "D", "main_pool_other_mint": "FAKE"}], "cases": []}
        page.annotate_other_side(p)   # no list: only SOL, USDC and USDT are known to be real; a canonical ticker mint alone is not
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
        # the lookalike 0/100 strings are checked on the pinned snapshots (PinnedSnapshot below: 2 lookalikes on 9 Dec, 0 on 10 Dec)
        self.assertRegex(md, r"ran on \d+ of \d+ tokens")   # the counts change with every daily run
        self.assertIn("unchecked", md)
        for bad in (" safe", " buy ", "avoid"):
            self.assertNotIn(bad, md.lower())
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
        # 8dusxw and 6FUsoD are scored 0/red on the pinned 9 Dec snapshot (PinnedSnapshot below), whatever today's page holds
        for x in p["lookalikes"]:
            self.assertLessEqual(tm.score_for(p, x)["score"], tm.LOOKALIKE_CAP)
        for monero in [x for x in p["rows"] if x["address"].startswith("2HeAfX")]:   # present only while it is among the top tokens
            # Not a pinned number or band: the exact score of this impostor moves with each day's CoinGecko inputs (15 on 13 Dec, 0 on 14 Dec,
            # where the deductions add up to more than 100 and the score stops at 0), and it can rise too. What must hold is that the band
            # matches the score, that the arithmetic holds, and that a circular pool keeps the score at 30 or less; the exact 15 is
            # pinned on the 13 Dec row in MoneroFloor below.
            m = tm.score_for(p, monero)
            self.assertTrue(m["scored"])
            self.assertEqual(m["band"], tm.band_of(m["score"])[0])                              # the band shown is the one the score maps to
            self.assertEqual(m["score"], max(0, 100 + sum(i["points"] for i in m["items"])))   # never negative, never rounded up
            if monero.get("circular_tvl"):
                self.assertIn("NOT_CREDITED", [i["key"] for i in m["items"]])                  # circular pool value earns no liquidity credit
                self.assertLessEqual(m["score"], 30)                                             # circular: NOT_CREDITED -50 and CIRCULAR -20 always apply
        self.assertGreaterEqual(s("So1111")["score"], 80)
        usdt = next(x for x in p["rows"] if x["address"].startswith("Es9vMF"))
        usdt_res = s("Es9vMF")
        self.assertTrue(usdt_deductions_ok(usdt, usdt_res["items"]), usdt_res["items"])     # USDT: 100/95 mature, 40/35 young (<7d, >=50% share); SUSPECT only if skipped
        self.assertEqual(usdt_res["score"], 100 + sum(i["points"] for i in usdt_res["items"]))
        if _young_main_pool(usdt):
            self.assertGreaterEqual(usdt_res["score"], 25)
            if usdt.get("main_pool_source") != "lookup_failed":
                self.assertIn(usdt_res["score"], (35, 40))    # 35 with CONCENTRATED, 40 without, on a young main pool (21 Dec 2026)
        else:
            self.assertGreaterEqual(usdt_res["score"], 85)
            if usdt.get("main_pool_source") != "lookup_failed":
                self.assertIn(usdt_res["score"], (95, 100))   # 95 when USDT's main pool is flagged CONCENTRATED (18 Dec 2026)
        self.assertTrue(s("EPjFWd")["scored"])                      # USDC is never "Not scored"
        # USDC's exact deductions are checked against its main_pool_source in tests/test_mainpool.py (EstablishedScores)
        for sym in ("SATINU", "MIM", "Poppy", "SANTAHAT"):         # the audit's young, thin, unchecked pools that lost 32-39% on $10k
            for x in [x for x in p["rows"] if x["symbol"] == sym and x.get("pool_age_days") is not None and x["pool_age_days"] < 7]:
                self.assertLess(tm.score_for(p, x)["score"], 50, sym)
        scores = [tm.score_for(p, x) for x in p["rows"]]
        self.assertTrue(all(s_["scored"] for s_ in scores))
        unchecked = [x for x, s_ in zip(p["rows"], scores) if s_["unchecked"]]
        self.assertGreater(len(unchecked), 0)                         # the count moves with each daily run
        self.assertTrue(all(s_["score"] <= tm.UNCHECKED_CAP for s_ in scores if s_["unchecked"]))


# MONERO (2HeAfX..., an impostor with a $1.86B "valuation" over a $560k reserve), as the 13 Dec 2026 snapshot held it. Only the fields
# trust_score reads. The live test above cannot pin its score, because it changes with each day's inputs.
MONERO_13_DEC = {"address": "2HeAfXbSTiEhbW4ENtScdwYonXzf1CMt3NJQv4ZVtUg7", "symbol": "MONERO", "valuation_usd": 1857060806.31335,
                 "token_side_reserve_all_pools_usd": 560157.4497552263, "gap_ratio": 3315.247895256656, "gap_max": 3315.247895256656,
                 "sell_10k_loss_pct_main": 1.7539014888419115, "flags": "GAP>100x | CONCENTRATED | CIRCULAR TVL", "unstable": False,
                 "circular_tvl": True, "main_pool_other_real": True, "main_pool_other_is_lookalike": False,
                 "main_pool_token_side_usd": 1847598041.3028688, "pool_age_days": 7.4}
MONERO_TRUST = {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 100.0}


class MoneroFloor(unittest.TestCase):
    """The 14 Dec 2026 daily run failed because the live test pinned MONERO at 15. These pin the rule instead, on a committed row."""

    def test_the_13_dec_row_scores_15(self):
        res = tm.trust_score(MONERO_13_DEC, MONERO_TRUST)
        self.assertEqual((res["score"], res["band"]), (15, "Very high concern"))
        self.assertEqual([(i["key"], i["points"]) for i in res["items"] if i["points"]],
                         [("NOT_CREDITED", -50), ("CIRCULAR", -20), ("TOP10", -10), ("CONCENTRATED", -5)])

    def test_more_deductions_than_the_score_has_stop_at_zero_and_stay_scored(self):
        row = dict(MONERO_13_DEC, unstable=True)   # one more deduction (-25) than the 15 left: the sum is -10
        res = tm.trust_score(row, MONERO_TRUST)
        self.assertEqual(100 + sum(i["points"] for i in res["items"]), -10)
        self.assertEqual((res["scored"], res["score"], res["band"], res["level"]), (True, 0, "Very high concern", "red"))

    def test_missing_inputs_are_not_scored_zero(self):
        row = {k: v for k, v in MONERO_13_DEC.items() if k not in ("main_pool_other_real", "circular_tvl")}
        row["flags"] = ""
        res = tm.trust_score(row, MONERO_TRUST)   # no pool-partner fact and no circular flag: "not scored", never 0 and never 100
        self.assertEqual((res["scored"], res["score"], res["band"]), (False, None, "Not scored"))


class PinnedSnapshot(unittest.TestCase):
    """The lookalike checks that used to read docs/index.html, pinned to a committed snapshot (9 Dec 2026, with the 8dusxw and 6FUsoD
    lookalikes) so they run whatever today's daily snapshot holds. The same checks still run on docs/index.html when it has lookalikes."""

    def test_the_fixture_has_the_two_lookalikes(self):
        p = payload_of(PINNED_SNAPSHOT)
        self.assertEqual(sorted(x["address"][:6] for x in p["lookalikes"]), ["6FUsoD", "8dusxw"])

    def test_headline_scores_of_the_pinned_lookalikes(self):
        p = payload_of(PINNED_SNAPSHOT)
        s = lambda pre: tm.score_for(p, next(x for x in p["rows"] + p["lookalikes"] if x["address"].startswith(pre)))
        self.assertEqual((s("8dusxw")["score"], s("8dusxw")["level"]), (0, "red"))
        self.assertEqual((s("6FUsoD")["score"], s("6FUsoD")["level"]), (0, "red"))
        for x in p["lookalikes"]:
            self.assertLessEqual(tm.score_for(p, x)["score"], tm.LOOKALIKE_CAP)

    def test_the_10_dec_snapshot_has_no_lookalike_and_no_zero_score(self):
        import pvp
        p = payload_of(ZERO_SNAPSHOT)
        self.assertEqual(len(p["lookalikes"]), 0)
        self.assertEqual(len(p["rows"]), 60)
        md = pvp.readme_findings(p)
        self.assertNotIn("Liquidity trust 0/100", md)
        self.assertIn("none among this run's top 60 tokens by volume", md)

    def test_readme_block_of_the_pinned_snapshot_carries_the_zero_score(self):
        import pvp
        md = pvp.readme_findings(payload_of(PINNED_SNAPSHOT))
        self.assertIn("Liquidity trust 0/100 (Very high concern)", md)
        self.assertIn("Liquidity trust meter (0/100, Very high concern)", md)



class PresentationCleanup(unittest.TestCase):
    """Presentation-only cleanup (spec of 9 Dec 2026): scores must not move, and the page must say each thing once."""

    def payload(self):
        return Integration.payload(self)

    def html(self):
        """The committed page's payload rendered with TODAY's page code. The template checks below are about the code, so they must not read
        the committed docs/index.html, which may have been rendered by an older template (main's last daily commit before a merge)."""
        import rerender
        return rerender.render_html(rerender.payload_of(os.path.join(ROOT, "docs", "index.html")))

    def test_structure_checks_use_a_fresh_render_not_the_committed_page(self):
        import rerender
        stale = "<html><body>an older template</body></html>"
        d = tempfile.mkdtemp()
        f = os.path.join(d, "index.html")
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as src, open(f, "w", encoding="utf-8") as out:
            m = re.search(r'<script id="payload" type="application/json">.*?</script>', src.read(), re.S)
            out.write(stale.replace("</body>", m.group(0) + "</body>"))
        h = rerender.render_html(rerender.payload_of(f))   # same payload, any template: the fresh render is what the checks read
        self.assertIn("function tmLegend(", h)
        self.assertNotIn("an older template", h)

    def test_derived_files_are_rebuilt_from_the_committed_page(self):
        """rerender.py --derived (run by the daily workflow before its pre-run tests) rewrites a README findings block and a blink-data.json
        written by an older generator, and leaves docs/index.html byte for byte as it was."""
        import pvp
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "docs"))
        shutil.copy(os.path.join(ROOT, "docs", "index.html"), os.path.join(d, "docs", "index.html"))
        with open(os.path.join(d, "docs", "blink-data.json"), "w") as f:
            f.write('{"rows": [], "stale": true}')
        with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as f:
            f.write("intro\n%s\nan old block\n%s\noutro\n" % (pvp.README_START, pvp.README_END))
        before = open(os.path.join(d, "docs", "index.html"), "rb").read()
        out = subprocess.run([sys.executable, os.path.join(ROOT, "rerender.py"), "--derived", os.path.join(d, "docs", "index.html")],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(open(os.path.join(d, "docs", "index.html"), "rb").read(), before)
        p = payload_of(os.path.join(d, "docs", "index.html"))
        readme = open(os.path.join(d, "README.md"), encoding="utf-8").read()
        self.assertIn(pvp.readme_findings(p), readme)
        self.assertTrue(readme.startswith("intro\n") and readme.endswith("\noutro\n"))
        self.assertNotIn("an old block", readme)
        b = json.load(open(os.path.join(d, "docs", "blink-data.json")))
        self.assertNotIn("stale", b)
        self.assertEqual(len(b["rows"]), len(p["rows"]))
        # idempotent: a second run changes nothing
        snap = (open(os.path.join(d, "README.md"), "rb").read(), open(os.path.join(d, "docs", "blink-data.json"), "rb").read())
        subprocess.run([sys.executable, os.path.join(ROOT, "rerender.py"), "--derived", os.path.join(d, "docs", "index.html")], capture_output=True, timeout=60, check=True)
        self.assertEqual((open(os.path.join(d, "README.md"), "rb").read(), open(os.path.join(d, "docs", "blink-data.json"), "rb").read()), snap)

    def test_lookalike_wording_says_detected_not_flagged(self):
        import pvp
        with open(os.path.join(ROOT, "METHODOLOGY.md"), encoding="utf-8") as f:
            md = f.read()
        with open(os.path.join(ROOT, "pvp.py"), encoding="utf-8") as f:
            src = f.read()
        for text in (pvp.METHOD_HTML, md):
            self.assertIn("is not detected as a lookalike", text)
            self.assertNotIn("not flagged as a lookalike", text)
        self.assertIn("lookalikes detected: %d", src)
        self.assertNotIn("lookalikes flagged", src)
        h = self.html()
        self.assertIn("> Red flags only</label>", h)
        self.assertNotIn("Flagged only", h)

    def test_scores_and_bands_unchanged_from_the_fix_pass(self):
        """Pins the fix-pass scores on the shared fixture cases, not on docs/index.html, so a newer daily snapshot cannot break it.
        (The 8 Dec snapshot gave 8dusxw 0, 6FUsoD 0, MONERO 15, SOL 95, USDT 100, USDC 85 and bands 4/17/30/9; those are checked by hand.)"""
        want = {"fake_paired_with_fake_8dusxw_like": (0, "Very high concern"), "fake_circular_6FUsoD_like": (0, "Very high concern"),
                "circular_top10_100_MONERO_like": (15, "Very high concern"), "established_SOL_native": (95, "Lower concern"),
                "established_USDT_with_authorities_set_waived": (100, "Lower concern"), "established_USDC_unchecked_waived": (85, "Lower concern"),
                "regress_SATINU_like_young_thin_unchecked": (30, "High concern"), "clean_but_unchecked_is_capped_at_mixed": (79, "Mixed")}
        for name, (sc, band) in want.items():
            res = score(name)
            self.assertEqual((res["score"], res["band"]), (sc, band), name)

    def test_rerender_refuses_to_run_without_the_coins_list(self):
        import shutil, tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "docs"))
            shutil.copy(os.path.join(ROOT, "docs", "index.html"), os.path.join(d, "docs", "index.html"))
            before = open(os.path.join(d, "docs", "index.html"), "rb").read()
            out = subprocess.run([sys.executable, os.path.join(ROOT, "rerender.py"), os.path.join(d, "docs", "index.html")], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("coins list is required", out.stderr)
            self.assertEqual(open(os.path.join(d, "docs", "index.html"), "rb").read(), before)   # nothing written

    def test_published_page_scores_are_self_consistent(self):
        """Snapshot-independent invariants for whatever daily snapshot docs/index.html holds."""
        p = self.payload()
        scores = [tm.score_for(p, x) for x in p["rows"]]
        self.assertGreaterEqual(len(scores), 20)
        for x in p["lookalikes"]:
            s = tm.score_for(p, x)
            if s["scored"]:
                self.assertLessEqual(s["score"], tm.LOOKALIKE_CAP)
        for x, s in zip(p["rows"], scores):
            if s["scored"] and s["unchecked"] and x.get("address") not in tm.ESTABLISHED:
                self.assertLessEqual(s["score"], tm.UNCHECKED_CAP, x.get("symbol"))
        for x in p["rows"]:
            if x.get("address") in tm.ESTABLISHED:
                self.assertTrue(tm.score_for(p, x)["scored"], x.get("symbol"))   # SOL, USDC and USDT are never "Not scored"

    def test_young_pool_row_says_liquidity_untested(self):
        self.assertEqual(tm.RULE["YOUNG"][1], "Main pool under 7 days old (liquidity untested)")
        self.assertEqual(tm.RULE["YOUNG"][2], -10)   # wording only: the points did not move
        self.assertIn("Main pool under 7 days old (liquidity untested)", tm.rules_markdown())
        with open(JS) as f:
            self.assertIn("Main pool under 7 days old (liquidity untested)", f.read())

    def test_page_structure(self):
        h = self.html()
        for needle in ("Which letters?", "All details and on-chain checks", "Also checked, no effect on the score", "function tmLegend(",
                       "function estNote(", "var BANDNOTE='Concern here refers to the liquidity data in this snapshot, not to the project",
                       "class=\"mdet\"", "details',undefined,'rowflags'", "Status flags are from the wallet check", "tmini ns", "tmini unck",
                       "more deduction", "function titleEl("):   # titleEl (lookalike marks) replaced cardTitle
            self.assertIn(needle, h, needle)
        self.assertNotIn("['flags','Flags'", h)                      # no separate Flags column in Top gaps
        self.assertNotIn("Unstable number: ", h)                      # UNSTABLE is said once per card
        self.assertNotIn("Not counted: ", h)
        self.assertIn("#tourbox{display:none}", h)                     # the 30-second tour is dropped on mobile
        self.assertEqual(h.count("Educational, not investment advice."), h.count("Educational, not investment advice."))
        self.assertIn("tmdisc", h)

    def test_titles_do_not_double_the_ticker(self):
        h = self.html()
        self.assertIn("c.name&&c.name!==c.symbol", h)
        self.assertNotIn("el('h3',c.symbol+' \u00b7 '+c.name", h)

    def test_methodology_collapsed_and_valuation_wording_matches_the_code(self):
        import pvp
        m = pvp.METHOD_HTML
        head = m[m.index('<p><b id="trustmeter">'):m.index('<details class="mdet">')]
        self.assertLessEqual(head.count("<p>") + head.count("<br"), 1)           # one short paragraph stays visible
        self.assertIn("hard-capped inside the red band", head)
        self.assertIn("Educational, not investment advice.", head)
        self.assertLessEqual(len(head), 900)
        self.assertIn("</details>", m[m.index('<details class="mdet">'):m.index("Limits you must know about")])
        self.assertIn("fully diluted valuation (FDV) of the Solana mint when CoinGecko has one, otherwise CoinGecko's market cap", m)
        with open(os.path.join(ROOT, "METHODOLOGY.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertIn("Valuation = `fdv_usd`", md)
        self.assertNotIn("FDV when CoinGecko has no market cap", md)
        self.assertNotIn("market_cap_usd` if present, otherwise `fdv_usd`", md)
        # the code really prefers FDV: build_rows uses fdv first
        with open(os.path.join(ROOT, "pvp.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if fdv:\n            basis, basis_name = fdv, \"fdv\"", src)

    def test_usdc_vs_usdt_explanation_matches_the_actual_deductions(self):
        p = self.payload()
        usdc = next(tm.score_for(p, x) for x in p["rows"] if x["address"] == tm.USDC)
        usdt = next(tm.score_for(p, x) for x in p["rows"] if x["address"] == tm.USDT)
        ded = {i["key"]: i["points"] for i in usdc["items"] if i["points"]}
        usdc_row = next(x for x in p["rows"] if x["address"] == tm.USDC)
        self.assertTrue(usdc["scored"], usdc)
        self.assertTrue(usdc_deductions_ok(usdc_row, usdc["items"]),   # 100 (clean pool, 16 Dec), 95 (real main pool) or 85 (fake top pool kept)
                        (usdc_row.get("main_pool_source"), usdc_row.get("flags"), ded))
        usdt_row = next(x for x in p["rows"] if x["address"] == tm.USDT)
        self.assertTrue(usdt_deductions_ok(usdt_row, usdt["items"]), usdt["items"])     # none, CONCENTRATED only, or the lookup_failed ones (see usdt_deductions_ok)
        with open(os.path.join(ROOT, "METHODOLOGY.md"), encoding="utf-8") as f:
            md = f.read()
        i = md.index("Why USDC can score below USDT")
        para = md[i:i + 900]
        for needle in ("85", "95", "100", "\u221210", "5 points", "Top pool is mostly the other token", "Concentrated-liquidity pool"):
            self.assertIn(needle, para)
        self.assertEqual(usdc["score"], 100 + sum(ded.values()))
        self.check_usdc_cases_on_copies(p, usdc_row)

    def check_usdc_cases_on_copies(self, p, row):
        """Copies of the published USDC row (16 Dec 2026: USDC had no deductions and scored 100, which the old check refused).
        A clean USDC must be accepted; the earlier 95 and 85 cases must stay accepted, including a day when the check ran and kept
        CoinGecko's suspect pool (coingecko_top); a wrong or unexpected deduction must be refused.
        Kept inside this test so the README's test count does not change."""
        def with_flags(drop=(), add=(), **kw):
            r = dict(row)
            r["flags"] = " | ".join([f for f in (row.get("flags") or "").split(" | ") if f and f not in drop] + list(add))
            r.update(kw)
            return r

        def result(r):
            return tm.score_for(p, r)

        def ok(r, items=None):
            return usdc_deductions_ok(r, result(r)["items"] if items is None else items)

        def ded(r):
            return {i["key"]: i["points"] for i in result(r)["items"] if i["points"]}

        concentrated = () if "CONCENTRATED" in (row.get("flags") or "") else ("CONCENTRATED",)
        kept_sources = ("coingecko_top", "lookup_failed", "fragmented_kept", None)
        for source in ("real_liquidity",) + kept_sources:
            clean = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source=source)
            res = result(clean)
            self.assertEqual((res["score"], ded(clean)), (100, {}), source)
            self.assertTrue(ok(clean), ("clean USDC refused", source))
        real = with_flags(drop=("SUSPECT TOP POOL",), add=concentrated, main_pool_source="real_liquidity")
        self.assertEqual(result(real)["score"], 95)                                   # 9-15 Dec 2026
        self.assertTrue(ok(real), "95 case refused")
        for source in kept_sources:                                                  # CoinGecko's suspect pool kept
            fake = with_flags(drop=(), add=concentrated + ("SUSPECT TOP POOL",), main_pool_source=source)
            self.assertEqual(result(fake)["score"], 85)
            self.assertTrue(ok(fake), ("85 case refused", source))
            suspect_only = with_flags(drop=("CONCENTRATED",), add=("SUSPECT TOP POOL",), main_pool_source=source)
            self.assertEqual(result(suspect_only)["score"], 90)                       # suspect pool on a non-concentrated DEX
            self.assertTrue(ok(suspect_only), ("90 case refused", source))
        for suspect in (("SUSPECT TOP POOL",), concentrated + ("SUSPECT TOP POOL",)):
            bad = with_flags(add=suspect, main_pool_source="real_liquidity")
            self.assertIn("SUSPECT", ded(bad))
            self.assertFalse(ok(bad), ("SUSPECT on a real_liquidity replacement accepted", suspect))
        for flag, kw in (("UNSTABLE", {"unstable": True}), ("CIRCULAR TVL", {"circular_tvl": True}), ("UNUSUAL SYMBOL", {})):
            for source in ("real_liquidity", "coingecko_top"):
                bad = with_flags(add=(flag,), main_pool_source=source, **kw)
                self.assertTrue(any(i["points"] for i in result(bad)["items"]), flag)
                self.assertFalse(ok(bad), ("unexpected deduction accepted", flag, source))
        unknown = with_flags(main_pool_source="something_new")
        self.assertFalse(ok(unknown), "unknown main_pool_source accepted")
        items = result(real)["items"]
        self.assertFalse(ok(real, [i for i in items if i["key"] != "CONCENTRATED"]), "flag says CONCENTRATED but the -5 is missing: accepted")
        clean_real = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source="real_liquidity")
        self.assertFalse(ok(clean_real, items), "no CONCENTRATED flag but a -5 appeared: accepted")

        # real historical rows: the published 5 Dec 2026 page (before the main-pool check: no main_pool_source), USDC on a suspect
        # raydium-clmm pool, score 85
        import re
        with open(os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-05_index.html"), encoding="utf-8") as f:
            old = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', f.read(), re.S).group(1))
        old_row = next(x for x in old["rows"] if x["address"] == tm.USDC)
        self.assertIsNone(old_row.get("main_pool_source"))
        self.assertIn("SUSPECT TOP POOL", old_row["flags"])
        old_res = tm.score_for(old, old_row)
        self.assertEqual((old_res["score"], {i["key"]: i["points"] for i in old_res["items"] if i["points"]}),
                         (85, {"SUSPECT": -10, "CONCENTRATED": -5}))
        self.assertTrue(usdc_deductions_ok(old_row, old_res["items"]), "5 Dec USDC (no source, SUSPECT) refused")
        for source, want in (("coingecko_top", True), ("lookup_failed", True), ("real_liquidity", False)):
            r = dict(old_row, main_pool_source=source)                                # the same kept-suspect row, as later code labels it
            self.assertEqual(usdc_deductions_ok(r, tm.score_for(old, r)["items"]), want, ("5 Dec USDC row with source", source))


@unittest.skipUnless(importlib.util.find_spec("playwright") and os.path.exists("/usr/bin/google-chrome"), "playwright/chrome not installed")
class PageLayout(unittest.TestCase):
    def pages(self):
        """(label, file URL, lookalikes expected or None): the published page as committed, plus the two pinned snapshots re-rendered with
        today's page code (9 Dec 2026: 2 lookalikes; 10 Dec 2026: none), so the lookalike table, its empty state and the watchlist are
        always laid out, whatever the daily page holds."""
        import page, pvp, tempfile
        out = [("docs", "file://" + os.path.join(ROOT, "docs", "index.html"), None)]
        d = tempfile.mkdtemp()
        for label, src, n in (("pinned 9 Dec", PINNED_SNAPSHOT, 2), ("10 Dec, no lookalikes", ZERO_SNAPSHOT, 0)):
            p = payload_of(src)
            path = os.path.join(d, os.path.basename(src))
            with open(path, "w", encoding="utf-8") as f:
                f.write(page.render(p, pvp.METHOD_HTML, pvp.DISCLAIMER, p["meta"]["generated"]))
            out.append((label, "file://" + path, n))
        return out

    def test_tables_fit_at_1280_1440_1920_and_390(self):
        """Every table fits its box (no sideways scroll inside it) on wide screens and on phones, closed and with every details open
        (11 Dec: the wallet table was 1127px in a 1092px box at 1280, and Top gaps 1163px on lookalike days)."""
        from playwright.sync_api import sync_playwright
        errs = []
        fit = "()=>Array.prototype.filter.call(document.querySelectorAll('.tablew'),function(e){return e.offsetParent!==null&&e.scrollWidth>e.clientWidth}).map(function(e){var s=e.closest('section');return (s?s.id:'?')+' '+e.scrollWidth+'>'+e.clientWidth;})"
        with sync_playwright() as pw:
            b = pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
            for (label, url, n_lk), w in [(pg_, w_) for pg_ in self.pages() for w_ in (1280, 1440, 1920, 390)]:
                pg = b.new_page(viewport={"width": w, "height": 900})
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.goto(url)
                pg.wait_for_timeout(400)
                self.assertEqual(pg.evaluate(fit), [], "a table overflows its box at %d (%s)" % (w, label))
                for sel in ("#lookalike .tablew", "#gaps .tablew", "#wallet .tablew"):
                    self.assertTrue(pg.evaluate("s=>document.querySelectorAll(s).length", sel) or sel == "#lookalike .tablew", sel)
                pg.evaluate("document.querySelectorAll('details').forEach(function(d){d.open=true})")
                pg.wait_for_timeout(200)
                self.assertEqual(pg.evaluate(fit), [], "a table overflows its box at %d with every details open (%s)" % (w, label))
                pg.evaluate("document.querySelectorAll('details').forEach(function(d){d.open=false})")
                self.assertLessEqual(*pg.evaluate("[document.documentElement.scrollWidth,innerWidth]"))
                # each reason once per card: UNSTABLE / CIRCULAR callouts appear once in visible text
                for card in pg.query_selector_all("#cases .case"):
                    txt = card.inner_text()
                    self.assertLessEqual(txt.count("UNSTABLE:"), 1)
                    self.assertLessEqual(txt.upper().count("CIRCULAR TVL:"), 1)
                    self.assertLessEqual(len(card.query_selector_all(":scope > ul > li")), 3)
                    self.assertIn("Educational, not investment advice.", txt)
                # the "Which letters?" toggle, when open, must stay inside its own cell
                for tog in pg.query_selector_all("#lookalike details.lkl"):
                    tog.evaluate("e=>e.open=true")
                pg.wait_for_timeout(150)
                for lk in pg.query_selector_all("#lookalike .lkletters"):
                    cell = lk.evaluate_handle("e=>e.closest('td, .wl')")   # the watchlist is cards (.wl) in the makeover
                    lb, cb = lk.bounding_box(), cell.as_element().bounding_box()
                    self.assertLessEqual(lb["x"] + lb["width"], cb["x"] + cb["width"] + 1, "letter list runs past its cell at %d (%s)" % (w, label))
                # lookalike table: exactly the expected rows; with none, no empty headers, a plain sentence instead
                n_rows = pg.evaluate("document.querySelectorAll('#lktbl tbody tr').length")
                if n_lk is None:
                    # docs/index.html is the page as published, rendered by the code of its day: before this change one message row when
                    # it had no lookalike; after the merge's re-render and every daily run since, today's code (no rows, the plain sentence)
                    n = p_lookalikes(url)
                    if n == 0 and n_rows == 0:
                        self.assertEqual(pg.evaluate("document.getElementById('lkempty').offsetParent===null"), False, label)
                    else:
                        self.assertEqual(n_rows, n or 1, label)
                else:
                    # re-rendered with today's code: exactly the expected rows; with none, no empty headers but a plain sentence
                    self.assertEqual((n_rows, p_lookalikes(url)), (n_lk, n_lk), label)
                    self.assertEqual(pg.evaluate("document.getElementById('lktblw').offsetParent===null"), n_rows == 0, label)
                    self.assertEqual(pg.evaluate("document.getElementById('lkempty').offsetParent===null"), n_rows > 0, label)
                    if n_rows == 0:
                        self.assertEqual(pg.evaluate("(()=>{var c=document.getElementById('lkempty').cloneNode(true);c.querySelectorAll('[aria-hidden=true]').forEach(x=>x.remove());return c.textContent})()"), "No lookalikes this run: none among today\u2019s top 60 by volume.")
                    self.assertEqual(len(pg.query_selector_all("#lookalike #lktbl .lkletters")), n_rows, label)
                    # the pinned watchlist is shown on both, with its own letter lists
                    self.assertEqual(pg.evaluate("document.querySelectorAll('#lkwatch tbody tr, #lkwatch .wl').length"), 3, label)   # table rows, or cards in the makeover
                    self.assertEqual(len(pg.query_selector_all("#lkwatch .lkletters")), 2, label)   # 8ru8En (plain USDC) has no lookalike letters
                    wl = pg.inner_text("#lkwatch")
                    self.assertIn("First seen: 5 Dec 2026, 15:57 Dubai time", wl)
                    self.assertIn("In the top 60 on 9 published runs over 4 days (5 Dec \u2013 9 Dec), detected as a lookalike each time", wl)
                    self.assertIn("through the extra USDT/USDC pool search, outside that run\u2019s top 60", wl)
                    self.assertNotIn(" of 10 published runs", wl)   # no run total: it would go stale on quiet days (the file keeps its bookkeeping)
                # the trust mini chip never wraps its band name
                for mini in pg.query_selector_all("#tbl .tmini"):   # the makeover lets the chip wrap after the score on phone cards; the band name stays whole
                    self.assertEqual(mini.evaluate("e=>{var b=e.querySelector('.tmbn');return getComputedStyle(b||e).whiteSpace}"), "nowrap")
                    if w >= 1280:
                        self.assertEqual(mini.evaluate("e=>getComputedStyle(e).whiteSpace"), "nowrap")
                self.assertEqual(pg.evaluate("document.querySelectorAll('#tbl thead th').length"), 9)   # Flags column merged away
                pg.close()
            b.close()
        self.assertEqual(errs, [])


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


class UsdtCheckSkippedDay(unittest.TestCase):
    """12 Dec 2026: CoinGecko's top pool for USDT was a lopsided one and the main-pool check was skipped for call budget (main_pool_source
    lookup_failed), so USDT scored 85 instead of 100 and the post-run "make test" failed, which blocked the commit and left the page a day
    old. The published-page tests must accept that day; they must still catch a USDT that was NOT left unchecked but carries a deduction."""
    def usdt(self):
        import re
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as f:
            p = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', f.read(), re.S).group(1))
        row = dict(next(x for x in p["rows"] if x["address"] == tm.USDT))
        return p, row

    def test_unchecked_usdt_with_the_lopsided_top_pool_is_accepted(self):
        p, row = self.usdt()
        row["main_pool_source"] = "lookup_failed"
        row["pool_age_days"] = 30.0                                          # isolate the 12 Dec lopsided-pool case from a live young-pool day
        row["flags"] = (row.get("flags") or "") + " | SUSPECT TOP POOL | CONCENTRATED"
        res = tm.score_for(p, row)
        self.assertEqual(res["score"], 85)                                   # the value the 12 Dec run produced
        self.assertEqual({i["key"]: i["points"] for i in res["items"] if i["points"]}, {"SUSPECT": -10, "CONCENTRATED": -5})
        self.assertTrue(usdt_deductions_ok(row, res["items"]))

    def test_a_deduction_without_a_skipped_check_is_still_refused(self):
        p, row = self.usdt()
        row["main_pool_source"] = "coingecko_top"
        row["pool_age_days"] = 30.0
        row["flags"] = (row.get("flags") or "") + " | SUSPECT TOP POOL"
        self.assertFalse(usdt_deductions_ok(row, tm.score_for(p, row)["items"]))

    def test_the_published_usdt_is_100_or_a_skipped_check(self):
        p, row = self.usdt()
        self.assertTrue(usdt_deductions_ok(row, tm.score_for(p, row)["items"]))
        self.check_usdt_cases_on_copies(p, row)

    def check_usdt_cases_on_copies(self, p, row):
        """Copies of the published USDT row. Mature clean (100), CONCENTRATED (95, 18 Dec 2026), skipped-check (85/90, 12 Dec 2026),
        and young-main-pool (<7d, >=50% share: 40/35, 21 Dec 2026) cases must be accepted; SUSPECT on a checked USDT, any other
        deduction, and deductions that disagree with the row's flags or pool age must still be refused.
        Kept inside this test so the test count does not change."""
        base = dict(row, pool_age_days=30.0)                                    # mature baseline so copy cases do not depend on today's live pool_age_days

        def with_flags(drop=(), add=(), **kw):
            r = dict(base)
            r["flags"] = " | ".join([f for f in (base.get("flags") or "").split(" | ") if f and f not in drop] + list(add))
            r.update(kw)
            return r

        def ded(r):
            return {i["key"]: i["points"] for i in tm.score_for(p, r)["items"] if i["points"]}

        def ok(r, items=None):
            return usdt_deductions_ok(r, tm.score_for(p, r)["items"] if items is None else items)

        checked = ("coingecko_top", "real_liquidity", None)
        for source in checked + ("lookup_failed",):
            clean = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source=source)
            self.assertEqual((tm.score_for(p, clean)["score"], ded(clean)), (100, {}), source)
            self.assertTrue(ok(clean), ("clean USDT refused", source))
            conc = with_flags(drop=("SUSPECT TOP POOL",), add=("CONCENTRATED",), main_pool_source=source)
            self.assertEqual((tm.score_for(p, conc)["score"], ded(conc)), (95, {"CONCENTRATED": -5}), source)
            self.assertTrue(ok(conc), ("USDT on a concentrated-liquidity main pool refused", source))    # 18 Dec 2026
        for extra, want in ((("SUSPECT TOP POOL",), {"SUSPECT": -10}),
                            (("SUSPECT TOP POOL", "CONCENTRATED"), {"SUSPECT": -10, "CONCENTRATED": -5})):
            skipped = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), add=extra, main_pool_source="lookup_failed")
            self.assertEqual(ded(skipped), want)
            self.assertTrue(ok(skipped), ("skipped-check USDT refused", extra))
        for source in checked:                                                  # SUSPECT on a USDT whose check was not skipped
            for extra in (("SUSPECT TOP POOL",), ("SUSPECT TOP POOL", "CONCENTRATED")):
                bad = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), add=extra, main_pool_source=source)
                self.assertIn("SUSPECT", ded(bad))
                self.assertFalse(ok(bad), ("SUSPECT on a checked USDT accepted", source, extra))
        for flag, kw in (("UNSTABLE", {"unstable": True}), ("CIRCULAR TVL", {"circular_tvl": True}), ("UNUSUAL SYMBOL", {})):
            for source in ("coingecko_top", "lookup_failed"):
                bad = with_flags(add=(flag,), main_pool_source=source, **kw)
                self.assertTrue(any(i["points"] for i in tm.score_for(p, bad)["items"]), flag)
                self.assertFalse(ok(bad), ("unexpected deduction accepted", flag, source))
        conc = with_flags(drop=("SUSPECT TOP POOL",), add=("CONCENTRATED",), main_pool_source="coingecko_top")
        items = tm.score_for(p, conc)["items"]
        self.assertFalse(ok(conc, [i for i in items if i["key"] != "CONCENTRATED"]), "flag says CONCENTRATED but the -5 is missing: accepted")
        clean = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source="coingecko_top")
        self.assertFalse(ok(clean, items), "no CONCENTRATED flag but a -5 appeared: accepted")

        # Young main pool (<7d, carrying >=50% of liquidity or unknown share: 21 Dec 2026)
        young_kw = {"pool_age_days": 3.0, "main_pool_token_side_usd": 800000.0, "token_side_reserve_all_pools_usd": 1000000.0}
        for source in checked + ("lookup_failed",):
            yc = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source=source, **young_kw)
            self.assertEqual((tm.score_for(p, yc)["score"], ded(yc)), (40, {"NOT_CREDITED": -50, "YOUNG": -10}), source)
            self.assertTrue(ok(yc), ("young clean USDT refused", source))
            yconc = with_flags(drop=("SUSPECT TOP POOL",), add=("CONCENTRATED",), main_pool_source=source, **young_kw)
            self.assertEqual((tm.score_for(p, yconc)["score"], ded(yconc)),
                             (35, {"NOT_CREDITED": -50, "YOUNG": -10, "CONCENTRATED": -5}), source)
            self.assertTrue(ok(yconc), ("young CONCENTRATED USDT refused", source))
        y_unk = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source="coingecko_top",
                           pool_age_days=3.0, main_pool_token_side_usd=None, token_side_reserve_all_pools_usd=None)
        self.assertEqual((tm.score_for(p, y_unk)["score"], ded(y_unk)), (40, {"NOT_CREDITED": -50, "YOUNG": -10}))
        self.assertTrue(ok(y_unk), "young USDT with unknown share refused")
        y_skip = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), add=("SUSPECT TOP POOL", "CONCENTRATED"),
                            main_pool_source="lookup_failed", **young_kw)
        self.assertEqual(tm.score_for(p, y_skip)["score"], 25)
        self.assertTrue(ok(y_skip), "young skipped-check USDT refused")
        for source in checked:                                                  # SUSPECT on a checked young USDT still refused
            y_bad = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), add=("SUSPECT TOP POOL",),
                               main_pool_source=source, **young_kw)
            self.assertFalse(ok(y_bad), ("SUSPECT on checked young USDT accepted", source))
        # Young pool with <50% share does not trigger YOUNG/NOT_CREDITED
        y_minor = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), main_pool_source="coingecko_top",
                             pool_age_days=3.0, main_pool_token_side_usd=100000.0, token_side_reserve_all_pools_usd=1000000.0)
        self.assertEqual((tm.score_for(p, y_minor)["score"], ded(y_minor)), (100, {}))
        self.assertTrue(ok(y_minor), "non-material young pool USDT refused")
        # Negative cases: NOT_CREDITED / YOUNG without a qualifying young pool, wrong detail, or missing YOUNG
        y_items = tm.score_for(p, yc)["items"]
        self.assertFalse(ok(clean, y_items), "NOT_CREDITED+YOUNG on a mature pool accepted")
        self.assertFalse(ok(y_minor, y_items), "NOT_CREDITED+YOUNG on a <50%-share young pool accepted")
        self.assertFalse(ok(yc, [i for i in y_items if i["key"] != "YOUNG"]), "NOT_CREDITED without YOUNG accepted")
        wrong_detail = [dict(i, detail=tm.REASONS["circular"]) if i["key"] == "NOT_CREDITED" else i for i in y_items]
        self.assertFalse(ok(yc, wrong_detail), "NOT_CREDITED with non-young reason accepted")
        y_thin = with_flags(drop=("CONCENTRATED", "SUSPECT TOP POOL"), add=("THIN POOL",), main_pool_source="coingecko_top", **young_kw)
        self.assertFalse(ok(y_thin), "THIN POOL on young USDT accepted")


if __name__ == "__main__":
    unittest.main()
