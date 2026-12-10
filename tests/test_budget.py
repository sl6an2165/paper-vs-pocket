"""The combined daily CoinGecko budget: main run (own limit 40) + Best pair run (own cap 25) stay within 57 calls.
Run: python3 tests/test_budget.py (no key, no network)"""
import io, json, os, sys, tempfile, unittest, urllib.error
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import pvp  # noqa: E402
import pairs as pairs_mod  # noqa: E402


class Budget(unittest.TestCase):
    def test_the_budget_is_one_constant_of_57(self):
        self.assertEqual(pvp.DAILY_COINGECKO_BUDGET, 57)
        self.assertEqual(pvp.DEFAULT_MAX_CALLS_PER_RUN, 40)          # the main run keeps its own limit

    def test_a_normal_day(self):
        # the main run used 32 calls (10 Dec 2026): the Best pair run keeps its own cap of 25, and 32 + 25 = 57
        self.assertEqual(pvp.pairs_call_budget(32, 25), 25)
        self.assertLessEqual(32 + pvp.pairs_call_budget(32, 25), 57)
        self.assertEqual(pvp.pairs_call_budget(0, 25), 25)

    def test_a_day_when_the_main_run_hits_its_limit(self):
        # the main run used all 40 of its calls: the Best pair run gets 57 - 40 = 17, so it is not starved to nothing
        self.assertEqual(pvp.pairs_call_budget(40, 25), 17)
        self.assertEqual(40 + pvp.pairs_call_budget(40, 25), 57)

    def test_a_budget_left_at_zero(self):
        self.assertEqual(pvp.pairs_call_budget(57, 25), 0)
        self.assertEqual(pvp.pairs_call_budget(80, 25), 0)            # never negative

    def test_the_main_run_is_held_to_the_budget_too(self):
        # fix 4 (11 Dec 2026): --max-calls 80 cannot take the day over 57
        self.assertEqual(pvp.main_call_limit(80), 57)
        self.assertEqual(pvp.main_call_limit(40), 40)
        self.assertEqual(pvp.main_call_limit(57), 57)
        self.assertEqual(pvp.main_call_limit(-3), 0)
        for asked in (40, 57, 80, 500):
            m = pvp.main_call_limit(asked)
            self.assertLessEqual(m + pvp.pairs_call_budget(m, 25), 57)    # even if the main run spends its whole limit

    def test_a_lower_pairs_cap_is_kept(self):
        self.assertEqual(pvp.pairs_call_budget(5, 10), 10)


class Retries(unittest.TestCase):
    def test_a_retry_does_not_go_past_the_call_limit(self):
        calls = []

        def flaky(req, timeout=30):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b""))
        with tempfile.TemporaryDirectory() as d:
            api = pvp.LiveApi("k", d, max_calls=1, opener=flaky, sleep=lambda s: None, throttle=0)
            with self.assertRaises(pvp.PvpError):
                api.get("/x")
        self.assertEqual(len(calls), 1)


class EndToEnd(unittest.TestCase):
    """Runs main(--live) with a fake CoinGecko and a stubbed Best pair run that spends exactly the cap it is given."""

    def run_live(self, main_calls, old_snapshot=True, max_calls="40", stub_budget=True, old_tokens=0, new_tokens=0):
        tmp = tempfile.mkdtemp()
        site = os.path.join(tmp, "site")
        os.makedirs(site)
        if old_snapshot:
            with open(os.path.join(site, "pairs.json"), "w") as f:
                from datetime import datetime, timedelta, timezone
                when = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M") if old_tokens else "2026-12-01 00:00"
                json.dump({"generated": when, "tokens": [{"symbol": "O%d" % i} for i in range(old_tokens)], "marker": "old"}, f)
        seen = {"pairs_cap": None, "pairs_ran": False}
        fx = pvp.FixtureApi(os.path.join(ROOT, "fixtures"))

        def routed(req, timeout=30):
            import urllib.parse
            u = urllib.parse.urlparse(req.full_url)
            path = u.path.replace("/api/v3", "", 1)
            return FakeResp(fx.get(path, dict(urllib.parse.parse_qsl(u.query))))

        orig_init = pvp.LiveApi.__init__
        seen["apis"] = []

        def patched(self_, *a, **k):
            k["opener"] = routed; k["sleep"] = lambda s: None; k["throttle"] = 0
            orig_init(self_, *a, **k)
            seen["apis"].append(self_)
        orig_run = pairs_mod.run

        def fake_run(api, *a, **k):
            seen["pairs_ran"] = True
            seen["pairs_cap"] = api.max_calls
            api.calls_this_run += api.max_calls          # the stub spends its whole cap
            return {"generated": "2026-12-10 12:00", "tokens": [{"symbol": "N%d" % i} for i in range(new_tokens)], "marker": "new", "target": 20}
        pvp.LiveApi.__init__ = patched
        pairs_mod.run = fake_run
        os.environ[pvp.KEY_ENV] = "fake"
        out = io.StringIO()
        try:
            argv = ["--live", "--pages", "2", "--out", os.path.join(tmp, "out"), "--cache-dir", os.path.join(tmp, "c"),
                    "--snapshots", os.path.join(tmp, "s"), "--site", site, "--history", os.path.join(tmp, "h"),
                    "--wallets-dir", os.path.join(tmp, "w"), "--no-trust", "--max-calls", max_calls]
            # pretend the main run already spent `main_calls`: raise the counter of the main api right before the pairs step
            orig_budget = pvp.pairs_call_budget
            if stub_budget:
                pvp.pairs_call_budget = lambda mc, cap=25, daily_budget=pvp.DAILY_COINGECKO_BUDGET: orig_budget(main_calls, cap, daily_budget)
            with redirect_stdout(out):
                rc = pvp.main(argv)
        finally:
            pvp.LiveApi.__init__ = orig_init
            pairs_mod.run = orig_run
            pvp.pairs_call_budget = orig_budget
            os.environ.pop(pvp.KEY_ENV, None)
        with open(os.path.join(site, "pairs.json")) as f:
            stored = json.load(f)
        return rc, seen, stored, out.getvalue()

    def test_normal_day_pairs_gets_25(self):
        rc, seen, stored, log = self.run_live(32)
        self.assertEqual(rc, 0)
        self.assertTrue(seen["pairs_ran"])
        self.assertEqual(seen["pairs_cap"], 25)
        self.assertEqual(stored["marker"], "new")

    def test_main_run_at_its_limit_pairs_gets_17(self):
        rc, seen, stored, log = self.run_live(40)
        self.assertEqual(rc, 0)
        self.assertTrue(seen["pairs_ran"])
        self.assertEqual(seen["pairs_cap"], 17)
        self.assertIn("lowered from 25 to 17", log)

    def test_budget_left_at_zero_skips_pairs_and_keeps_the_last_snapshot(self):
        rc, seen, stored, log = self.run_live(57)
        self.assertEqual(rc, 0)
        self.assertFalse(seen["pairs_ran"])
        self.assertEqual(stored["marker"], "old")
        self.assertIn("skipped", log)

    def test_max_calls_80_is_held_to_57(self):
        rc, seen, stored, log = self.run_live(None, max_calls="80", stub_budget=False)
        self.assertEqual(rc, 0)
        main_api = seen["apis"][0]
        self.assertEqual(main_api.max_calls, 57)
        self.assertIn("the main run is held to 57", log)
        self.assertLessEqual(main_api.calls_this_run + seen["pairs_cap"], 57)      # the stub spent its whole cap

    def test_a_short_run_does_not_overwrite_a_full_snapshot(self):
        rc, seen, stored, log = self.run_live(32, old_tokens=20, new_tokens=7)
        self.assertEqual(rc, 0)
        self.assertTrue(seen["pairs_ran"])
        self.assertEqual(stored["marker"], "old")
        self.assertIn("only 7 of 20 tokens", log)

    def test_a_full_run_replaces_the_snapshot(self):
        rc, seen, stored, log = self.run_live(32, old_tokens=20, new_tokens=20)
        self.assertEqual(stored["marker"], "new")


class FakeResp:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


if __name__ == "__main__":
    unittest.main(verbosity=1)
