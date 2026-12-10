"""Run with:  python3 tests/test_pvp.py   (no key, no network)"""
import csv, io, json, os, shutil, sys, tempfile, unittest, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import pvp  # noqa: E402

FAKE_KEY = "CG-FAKE-KEY-FOR-TESTS-123456"


class FakeResp:
    def __init__(self, body): self.body = body
    def read(self): return json.dumps(self.body).encode()
    def __enter__(self): return self
    def __exit__(self, *a): return False


class MathTests(unittest.TestCase):
    def test_balanced_pool_examples(self):
        loss, pct, proceeds = pvp.sell_loss(1000, 50000, 50000)
        self.assertAlmostEqual(pct, 100 * 1000 / 51000, places=6)          # about 1.96%
        self.assertAlmostEqual(proceeds, 50000 * 1000 / 51000, places=6)
        self.assertAlmostEqual(pvp.sell_loss(10000, 50000, 50000)[1], 100 * 10000 / 60000, places=6)  # about 16.67%

    def test_unbalanced_and_bad_inputs(self):
        # Quote-side USD is ignored: proceeds always use R only, so a larger Q cannot
        # create a "gain". Live CoinGecko rows with Q > R used to go negative.
        r_only = pvp.sell_loss(1000, 10000, 20000)
        self.assertAlmostEqual(r_only[2], 10000 * 1000 / 11000, places=6)
        self.assertAlmostEqual(r_only[1], 100 * 1000 / 11000, places=6)
        huge_q = pvp.sell_loss(1000, 50000, 10_000_000)
        self.assertAlmostEqual(huge_q[1], 100 * 1000 / 51000, places=6)
        self.assertGreaterEqual(huge_q[1], 0)
        self.assertIsNone(pvp.sell_loss(1000, 0, 100))
        self.assertIsNone(pvp.sell_loss(1000, None, 100))
        self.assertIsNone(pvp.sell_loss(0, 100, 100))

    def test_bigger_sale_never_cheaper(self):
        for r in (1e3, 1e5, 1e7):
            self.assertLess(pvp.sell_loss(1000, r, r)[1], pvp.sell_loss(10000, r, r)[1])

    def test_fnum(self):
        self.assertIsNone(pvp.fnum(None)); self.assertIsNone(pvp.fnum("x")); self.assertEqual(pvp.fnum("1.5"), 1.5)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read_page(self):
        with open(os.path.join(self.tmp, "index.html"), encoding="utf-8") as fh:
            return fh.read()

    def run_test_mode(self):
        rc = pvp.main(["--test", "--out", self.tmp, "--snapshots", os.path.join(self.tmp, "snaps")])
        self.assertEqual(rc, 0)

    def test_test_mode_passes_and_writes_files(self):
        self.run_test_mode()
        with open(os.path.join(self.tmp, "results.csv"), encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 8)   # SOL/USDC pool skipped; 8 tokens of interest
        by = {r["name"]: r for r in rows}
        b = by["Sample Token B (thin)"]
        self.assertAlmostEqual(float(b["sell_10k_loss_pct_main"]), 100 * 10000 / 160000, places=3)
        self.assertAlmostEqual(float(b["gap_ratio"]), 20e6 / 150e3, places=3)
        self.assertIn("GAP>100x", b["flags"])
        d = by["Sample Token D (bonding curve)"]
        self.assertEqual(d["sell_10k_loss_pct_main"], "")
        self.assertIn("BONDING CURVE", d["flags"])
        f = by["Sample Token F (quote side)"]       # token of interest is the quote side of its pool
        self.assertAlmostEqual(float(f["sell_1k_loss_pct_main"]), 100 * 1000 / 801000, places=3)
        self.assertEqual(by["Sample Token E (no valuation)"]["gap_ratio"], "")
        self.assertIn("CONCENTRATED", by["Sample Token C (concentrated)"]["flags"])
        g = by["Sample Token G (no composition)"]   # falls back to a balanced pool at half the TVL
        self.assertAlmostEqual(float(g["main_pool_token_side_usd"]), 12500.0, places=3)

    def test_csv_formula_injection_and_html_escaping(self):
        self.run_test_mode()
        with open(os.path.join(self.tmp, "results.csv"), encoding="utf-8") as fh:
            csv_text = fh.read()
        self.assertIn("'=SAMH", csv_text)
        page = self.read_page()
        self.assertNotIn("<img src=x", page)         # hostile token name must not appear raw
        self.assertIn("\\u003cimg src=x", page)

    def test_html_has_required_text(self):
        self.run_test_mode()
        page = self.read_page()
        self.assertIn("not investment advice", page.lower())
        self.assertIn("Methodology and assumptions", page)
        self.assertIn("Data provided by", page)
        self.assertIn("https://www.coingecko.com/en/api", page)
        self.assertIn("SYNTHETIC", page)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))   # nothing loaded from elsewhere
        self.assertNotIn("<script src", page)
        self.assertEqual(page.count('id="payload"'), 1)
        payload = page.split('type="application/json">')[1].split("</script>")[0]
        json.loads(payload.replace("\\u003c", "<").replace("\\u003e", ">").replace("\\u0026", "&"))

    def test_dust_reserve_does_not_create_trillion_gap(self):
        # Live data had total_reserve_in_usd ~ 1e-7 and a huge FDV, which produced
        # gap ratios in the trillions. Dust must be treated as missing, and a
        # real main-pool book should be used as the fallback.
        token = {
            "attributes": {
                "address": "DustMint111", "name": "Dust", "symbol": "DUST",
                "price_usd": "1", "fdv_usd": "1000000", "market_cap_usd": None,
                "total_reserve_in_usd": "0.0000003", "volume_usd": {"h24": "10"},
            },
            "relationships": {"top_pools": {"data": [{"id": "solana_DustPool", "type": "pool"}]}},
        }
        pool = {
            "id": "solana_DustPool", "type": "pool",
            "attributes": {
                "address": "DustPool", "reserve_in_usd": "200000",
                "base_token_liquidity_usd": "100000", "quote_token_liquidity_usd": "100000",
                "pool_created_at": "2026-01-01T00:00:00Z",
                "volume_usd": {"h24": "10"}, "transactions": {"h24": {"buys": 1, "sells": 1}},
            },
            "relationships": {
                "base_token": {"data": {"id": "solana_DustMint111", "type": "token"}},
                "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112", "type": "token"}},
                "dex": {"data": {"id": "raydium", "type": "dex"}},
            },
        }
        rows = pvp.build_rows({"DustMint111": token}, {"solana_DustPool": pool})
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertAlmostEqual(r["token_side_reserve_all_pools_usd"], 100000.0, places=3)
        self.assertAlmostEqual(r["gap_ratio"], 1000000 / 100000, places=3)
        self.assertGreater(r["sell_10k_loss_pct_main"], 0)
        self.assertLess(r["sell_10k_loss_pct_main"], 20)

    def test_zero_book_has_no_gap(self):
        token = {
            "attributes": {
                "address": "EmptyMint", "name": "Empty", "symbol": "EMPTY",
                "price_usd": "1", "fdv_usd": "500000", "market_cap_usd": None,
                "total_reserve_in_usd": "0.0", "volume_usd": {"h24": "999999"},
            },
            "relationships": {"top_pools": {"data": [{"id": "solana_EmptyPool", "type": "pool"}]}},
        }
        pool = {
            "id": "solana_EmptyPool", "type": "pool",
            "attributes": {
                "address": "EmptyPool", "reserve_in_usd": "0.000001",
                "base_token_liquidity_usd": "0.0", "quote_token_liquidity_usd": "0.0",
                "pool_created_at": "2026-01-01T00:00:00Z",
                "volume_usd": {"h24": "999999"}, "transactions": {"h24": {"buys": 1, "sells": 1}},
            },
            "relationships": {
                "base_token": {"data": {"id": "solana_EmptyMint", "type": "token"}},
                "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112", "type": "token"}},
                "dex": {"data": {"id": "pumpswap", "type": "dex"}},
            },
        }
        r = pvp.build_rows({"EmptyMint": token}, {"solana_EmptyPool": pool})[0]
        self.assertIsNone(r["gap_ratio"])
        self.assertIsNone(r["sell_10k_loss_pct_main"])
        self.assertIn("NO USABLE LIQUIDITY", r["flags"])

    def test_launchpad_tag_with_real_pool_is_scored(self):
        # PUMP-like: API says completed=False but the AMM book is large.
        token = {
            "attributes": {
                "address": "PumpMint", "name": "Pump", "symbol": "PUMP",
                "price_usd": "0.003", "fdv_usd": "1800000000", "market_cap_usd": "700000000",
                "total_reserve_in_usd": "13000000", "volume_usd": {"h24": "10000000"},
                "launchpad_details": {"completed": False, "graduation_percentage": None},
            },
            "relationships": {"top_pools": {"data": [{"id": "solana_PumpPool", "type": "pool"}]}},
        }
        pool = {
            "id": "solana_PumpPool", "type": "pool",
            "attributes": {
                "address": "PumpPool", "reserve_in_usd": "17000000",
                "base_token_liquidity_usd": "8500000", "quote_token_liquidity_usd": "8500000",
                "pool_created_at": "2026-01-01T00:00:00Z",
                "volume_usd": {"h24": "10000000"}, "transactions": {"h24": {"buys": 10, "sells": 10}},
            },
            "relationships": {
                "base_token": {"data": {"id": "solana_PumpMint", "type": "token"}},
                "quote_token": {"data": {"id": "solana_EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "type": "token"}},
                "dex": {"data": {"id": "pumpswap", "type": "dex"}},
            },
        }
        r = pvp.build_rows({"PumpMint": token}, {"solana_PumpPool": pool})[0]
        self.assertIsNotNone(r["sell_10k_loss_pct_main"])
        self.assertNotIn("BONDING CURVE", r["flags"])
        self.assertEqual(r["valuation_basis"], "fdv")  # FDV preferred over a smaller or any MC
        self.assertAlmostEqual(r["sell_10k_loss_pct_main"], 100 * 10000 / (13000000 + 10000), places=4)

    def test_missing_key_fails_politely(self):
        old = os.environ.pop(pvp.KEY_ENV, None)
        try:
            self.assertEqual(pvp.main(["--live", "--out", self.tmp, "--cache-dir", self.tmp]), 2)
        finally:
            if old is not None: os.environ[pvp.KEY_ENV] = old


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.requests = []
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def opener(self, req, timeout=30):
        self.requests.append(req)
        return FakeResp({"data": [], "included": []})

    def api(self, **kw):
        return pvp.LiveApi(FAKE_KEY, self.tmp, opener=self.opener, sleep=lambda s: None, throttle=0, **kw)

    def test_key_sent_in_header_only_and_never_stored(self):
        api = self.api()
        api.get("/onchain/networks/solana/pools", {"page": 1})
        req = self.requests[0]
        self.assertEqual(req.get_header("X-cg-demo-api-key"), FAKE_KEY)
        self.assertTrue(req.full_url.startswith("https://api.coingecko.com/api/v3/onchain/networks/solana/pools"))
        self.assertNotIn(FAKE_KEY, req.full_url)
        for name in os.listdir(self.tmp):
            with open(os.path.join(self.tmp, name)) as fh:
                self.assertNotIn(FAKE_KEY, fh.read())

    def test_cache_prevents_second_call(self):
        api = self.api()
        api.get("/x", {"page": 1}); api.get("/x", {"page": 1})
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(api.cache_hits, 1)
        self.assertEqual(api.month_calls(), 1)
        self.api(refresh=True).get("/x", {"page": 1})
        self.assertEqual(len(self.requests), 2)

    def test_per_run_and_monthly_limits(self):
        api = self.api(max_calls=2)
        api.get("/a"); api.get("/b")
        with self.assertRaises(pvp.PvpError): api.get("/c")
        with self.assertRaises(pvp.PvpError): self.api(monthly_cap=1, max_calls=10).get("/d")

    def test_error_text_never_contains_key(self):
        def bad(req, timeout=30):
            raise urllib.error.HTTPError(req.full_url, 401, "nope", {}, io.BytesIO(("bad key " + FAKE_KEY).encode()))
        api = pvp.LiveApi(FAKE_KEY, self.tmp, opener=bad, sleep=lambda s: None, throttle=0)
        with self.assertRaises(pvp.PvpError) as cm:
            api.get("/z")
        self.assertNotIn(FAKE_KEY, str(cm.exception))

    def test_empty_page_stops_paging(self):
        api = self.api(max_calls=100)
        pvp.discover_tokens(api, 10, False, False, 10)
        self.assertEqual(len(self.requests), 1)

    def test_full_live_flow_with_fake_network(self):
        """Runs main(--live) end to end, but the 'network' is the saved sample. Checks URLs, header, cache, snapshot."""
        import urllib.parse
        fx = pvp.FixtureApi(os.path.join(ROOT, "fixtures"))
        seen = []
        def routed(req, timeout=30):
            u = urllib.parse.urlparse(req.full_url)
            seen.append((u.path, dict(urllib.parse.parse_qsl(u.query)), req.get_header("X-cg-demo-api-key")))
            path = u.path.replace("/api/v3", "", 1)
            return FakeResp(fx.get(path, dict(urllib.parse.parse_qsl(u.query))))
        orig = pvp.LiveApi.__init__
        def patched(self_, *a, **k):
            k["opener"] = routed; k["sleep"] = lambda s: None; k["throttle"] = 0
            orig(self_, *a, **k)
        pvp.LiveApi.__init__ = patched
        os.environ[pvp.KEY_ENV] = FAKE_KEY
        try:
            argv = ["--live", "--no-pairs", "--pages", "2", "--out", self.tmp, "--cache-dir", os.path.join(self.tmp, "c"),   # --no-pairs: this test is about the main run's cache; the Best pair tab has its own run
                    "--snapshots", os.path.join(self.tmp, "s"), "--site", os.path.join(self.tmp, "site"),
                    "--history", os.path.join(self.tmp, "h"), "--wallets-dir", os.path.join(self.tmp, "w"), "--no-trust"]
            self.assertEqual(pvp.main(argv), 0)
            n_first = len(seen)
            self.assertEqual(pvp.main(argv), 0)           # second run must be served from the cache
            self.assertEqual(len(seen), n_first)
        finally:
            pvp.LiveApi.__init__ = orig
            os.environ.pop(pvp.KEY_ENV, None)
        self.assertTrue(all(k == FAKE_KEY for _, _, k in seen))
        paths = [p for p, _, _ in seen]
        self.assertTrue(any(p.endswith("/onchain/networks/solana/pools") for p in paths))
        multi = [(p, q) for p, q, _ in seen if "/tokens/multi/" in p]
        self.assertEqual(len(multi), 1)
        self.assertEqual(multi[0][1], {"include": "top_pools", "include_composition": "true"})
        self.assertTrue(any(f.endswith(".json") for f in os.listdir(os.path.join(self.tmp, "s"))))
        self.assertTrue(any(f.endswith(".csv") for f in os.listdir(os.path.join(self.tmp, "h"))))   # daily history
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "site", "index.html")))               # Pages copy
        for root, _, files in os.walk(self.tmp):
            for f in files:
                self.assertNotIn(FAKE_KEY, open(os.path.join(root, f), encoding="utf-8").read())


class ReadmeCounts(unittest.TestCase):
    """The README's test counts are the real ones: every Python test file `make test` runs (10 Dec 2026: it said 211 when there were 308),
    and the Worker's `npm test`. Counted without running anything (TestLoader.countTestCases includes tests that skip on a machine without
    node, Playwright or gitleaks)."""

    def test_readme_states_the_real_test_counts(self):
        import re
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        with open(os.path.join(ROOT, "Makefile"), encoding="utf-8") as f:
            mk = f.read()
        block = mk[mk.index("\ntest:"):]
        block = block[:block.index("\n\n")]
        files = list(dict.fromkeys(re.findall(r"tests/(test_\w+\.py)", block)))
        total = sum(unittest.TestLoader().discover(HERE, pattern=f, top_level_dir=HERE).countTestCases() for f in files)
        m = re.search(r"# (\d+) Python unit tests", readme)
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), total, "README 'Python unit tests' is out of date: make test has %d" % total)
        wdir = os.path.join(ROOT, "worker", "test")
        worker = 0
        for f in sorted(os.listdir(wdir)):
            if f.endswith(".test.js"):
                with open(os.path.join(wdir, f), encoding="utf-8") as fh:
                    worker += len(re.findall(r"^test\(", fh.read(), re.M))
        w = re.search(r"cd worker && npm test: (\d+) more", readme)
        self.assertIsNotNone(w)
        self.assertEqual(int(w.group(1)), worker, "README Worker test count is out of date: worker/test has %d" % worker)

if __name__ == "__main__":
    unittest.main(verbosity=2)
