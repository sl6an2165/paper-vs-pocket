"""Best pair tab and slippage meter (pairs.py + pairmath.js): the percentage maths, the colour bands, the best-pair choice, the
price-out-of-line threshold, the weak-pairing flags, the capped fetch and every fallback.
Run: python3 tests/test_pairs.py (no key, no network: the API, Jupiter and the clock are injected). Needs `node` for the JS twin test (skipped without)."""
import json, os, shutil, subprocess, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import mainpool  # noqa: E402
import outside  # noqa: E402
import pairs as pr  # noqa: E402
import pvp  # noqa: E402

SOL, USDC, USDT = mainpool.SOL, mainpool.USDC, mainpool.USDT
TOK = "TokenAAAA1111111111111111111111111111111111"
OTHER = "OtherBBBB1111111111111111111111111111111111"
FAKE = "FakeCCCC1111111111111111111111111111111111"
NOW = 1_800_000_000.0
OLD = "2025-01-01T00:00:00Z"


def pool(addr, partner, tvl, vol=500_000, price=1.0, dex="orca", created=OLD, own=None, token=TOK, name=None):
    """A CoinGecko pool object in the tokens/{mint}/pools shape (composition only when `own` is given)."""
    a = {"address": addr, "name": name or "TOK / X", "reserve_in_usd": str(tvl), "volume_usd": {"h24": str(vol)},
         "base_token_price_usd": str(price), "quote_token_price_usd": "1", "pool_created_at": created}
    if own is not None:
        a["base_token_liquidity_usd"], a["quote_token_liquidity_usd"] = str(own), str(max(0.0, tvl - own))
    return {"attributes": a, "relationships": {"base_token": {"data": {"id": "solana_" + token}}, "quote_token": {"data": {"id": "solana_" + partner}},
                                               "dex": {"data": {"id": dex}}}}


META = {"address": TOK, "symbol": "TOK", "name": "Token", "price_usd": 1.0, "volume_24h_usd": 5e6}


def analyse(pools, lookalikes=(), listed=None):
    return pr.analyse_token(META, pools, NOW, lookalikes, listed)


class FakeApi:
    """Stands in for LiveApi: serves pool lists and pools/multi, counts calls, honours a cap."""
    def __init__(self, lists=None, composition=None, max_calls=25, fail_multi=False):
        self.lists, self.comp, self.max_calls, self.calls_this_run, self.paths, self.fail_multi = lists or {}, composition or {}, max_calls, 0, [], fail_multi

    def get(self, path, params=None, ttl=None):
        if self.calls_this_run >= self.max_calls:
            raise pvp.PvpError("Stopped: this run reached its call limit (%d)." % self.max_calls)
        self.calls_this_run += 1
        self.paths.append(path)
        if "/pools/multi/" in path:
            if self.fail_multi:
                raise pvp.PvpError("boom")
            want = path.rsplit("/", 1)[1].split(",")
            return {"data": [self.comp[a] for a in want if a in self.comp]}
        mint = path.split("/tokens/")[1].split("/")[0]
        if mint not in self.lists:
            raise pvp.PvpError("no list")
        return {"data": self.lists[mint]}


class Maths(unittest.TestCase):
    def test_slippage_percent(self):
        self.assertAlmostEqual(pr.slippage(10_000, 1_000_000), 100 * 10_000 / 1_010_000, places=9)   # 0.990099...
        self.assertAlmostEqual(pr.slippage(1_000, 1_000_000), 0.0999000999, places=8)
        self.assertAlmostEqual(pr.slippage(100_000, 1_000_000), 9.0909090909, places=8)
        self.assertAlmostEqual(pr.slippage(10_000, 10_000), 50.0)                                      # selling as much as the pool holds on its side
        self.assertIsNone(pr.slippage(10_000, 0.5))                                                    # no usable liquidity
        self.assertIsNone(pr.slippage(10_000, None))
        # it is exactly the loss the rest of the page reports
        for size, side in ((1_000, 80_000), (10_000, 80_000), (10_000, 3e6)):
            self.assertAlmostEqual(pr.slippage(size, side), pvp.sell_loss(size, side)[1], places=12)

    def test_bands_at_the_boundaries(self):
        cases = [(0, "low"), (0.999, "low"), (1.0, "moderate"), (2.999, "moderate"), (3.0, "high"), (9.999, "high"), (10.0, "very-high"), (55, "very-high")]
        for pct, key in cases:
            self.assertEqual(pr.band(pct)[0], key, pct)
        self.assertEqual([b[2] for b in pr.BANDS], ["Low", "Moderate", "High", "Very high"])
        self.assertEqual([b[0] for b in pr.BANDS][:3], [1.0, 3.0, 10.0])

    def test_share_of_volume(self):
        self.assertAlmostEqual(pr.share_of_volume(10_000, 2_500_000), 0.4)
        self.assertIsNone(pr.share_of_volume(10_000, 0))
        self.assertIsNone(pr.share_of_volume(10_000, None))

    def test_weighted_median(self):
        self.assertEqual(pr.weighted_median([(1.0, 1), (2.0, 1), (3.0, 1)]), 2.0)
        self.assertEqual(pr.weighted_median([(1.0, 1), (9.0, 100)]), 9.0)       # one big pool outweighs a small one
        self.assertEqual(pr.weighted_median([(1.0, 1), (2.0, 1)]), 1.0)        # exact tie: the lower value
        self.assertIsNone(pr.weighted_median([]))
        self.assertIsNone(pr.weighted_median([(1.0, 0)]))

    def test_deviation(self):
        self.assertAlmostEqual(pr.deviation_pct(1.02, 1.0), 2.0)
        self.assertAlmostEqual(pr.deviation_pct(0.97, 1.0), -3.0)
        self.assertIsNone(pr.deviation_pct(None, 1.0))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_js_twin_matches_python(self):
        sizes = [100, 1_000, 10_000, 100_000, 1_000_000]
        sides = [0.5, 1, 500, 40_000, 1e6, 5e8]
        js = open(os.path.join(ROOT, "pairmath.js")).read() + """
var out={slip:[],band:[],share:[]};
var S=%s,R=%s;
S.forEach(function(s){R.forEach(function(r){out.slip.push(pmSlip(s,r));});});
[0,0.5,0.999,1,1.001,2.999,3,9.999,10,10.001,70].forEach(function(p){out.band.push(pmBand(p).key);});
out.share=[pmShare(10000,2500000),pmShare(10000,0),pmShare(10000,null)];
var pools=[{address:'a',eligible:true,side:1e6,tvl:5},{address:'b',eligible:true,side:2e6,tvl:4},{address:'c',eligible:false,side:9e9,tvl:9},{address:'d',eligible:true,side:2e6,tvl:8}];
out.best=pmBest(pools,10000).address;out.none=pmBest([{eligible:false,side:1e6,tvl:1}],1000);
console.log(JSON.stringify(out));""" % (json.dumps(sizes), json.dumps(sides))
        res = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        py = [pr.slippage(s, r) for s in sizes for r in sides]
        for a, b in zip(res["slip"], py):
            self.assertTrue((a is None and b is None) or abs(a - b) < 1e-9, (a, b))
        self.assertEqual(res["band"], [pr.band(p)[0] for p in (0, 0.5, 0.999, 1, 1.001, 2.999, 3, 9.999, 10, 10.001, 70)])
        self.assertAlmostEqual(res["share"][0], pr.share_of_volume(10000, 2500000))
        self.assertEqual(res["share"][1:], [None, None])
        self.assertEqual((res["best"], res["none"]), ("d", None))     # ineligible c is skipped; the tie between b and d goes to more TVL


class Choice(unittest.TestCase):
    def test_groups_and_best_by_quote(self):
        t = analyse([pool("p1", USDC, 4_000_000), pool("p2", USDT, 9_000_000), pool("p3", SOL, 1_000_000)])
        self.assertEqual({p["address"]: p["group"] for p in t["pools"]}, {"p1": "USDC", "p2": "USDT", "p3": "SOL"})
        self.assertEqual(t["best"]["10000"]["group"], "USDT")                  # the deepest pool wins at $10k
        self.assertEqual(set(t["group_best_10k"]), {"USDC", "USDT", "SOL"})
        self.assertIn("USDT pool", t["best"]["10000"]["reason"])
        self.assertIn("best USDC pool", t["best"]["10000"]["reason"])

    def test_usdt_can_beat_usdc_and_the_winner_changes_with_size(self):
        # a deep USDC pool and a smaller USDT pool: at $1k both are Low and USDC wins; the order flips only if USDT is deeper
        t = analyse([pool("c", USDC, 200_000), pool("t", USDT, 600_000)])
        self.assertEqual(t["best"]["1000"]["group"], "USDT")
        self.assertEqual(t["best"]["100000"]["group"], "USDT")
        t = analyse([pool("c", USDC, 600_000), pool("t", USDT, 200_000)])
        self.assertEqual(t["best"]["100000"]["group"], "USDC")

    def test_ties_go_to_more_tvl_and_order_is_stable(self):
        a = analyse([pool("x1", USDC, 1_000_000), pool("x2", USDC, 1_000_000)])
        b = analyse([pool("x2", USDC, 1_000_000), pool("x1", USDC, 1_000_000)])
        self.assertEqual(a["best"]["10000"]["address"], b["best"]["10000"]["address"])

    def test_other_quote_pools_are_shown_but_never_win(self):
        t = analyse([pool("deep", OTHER, 50_000_000, name="TOK / ZZZ"), pool("usdc", USDC, 500_000)], listed={OTHER})
        deep = [p for p in t["pools"] if p["address"] == "deep"][0]
        self.assertIn("OTHER QUOTE", deep["flags"])
        self.assertFalse(deep["eligible"])
        self.assertEqual(t["best"]["10000"]["address"], "usdc")

    def test_unverified_other_quote_pool_gets_no_slippage_figure(self):
        t = analyse([pool("deep", OTHER, 800_000_000, name="TOK / ZZZ"), pool("usdc", USDC, 500_000)], listed={OTHER})
        deep = [p for p in t["pools"] if p["address"] == "deep"][0]
        self.assertFalse(deep["reliable"])
        self.assertEqual(deep["slip"], {"1000": None, "10000": None, "100000": None})     # an invented $800M pool must not read as "Low"
        ok = [p for p in t["pools"] if p["address"] == "usdc"][0]
        self.assertTrue(ok["reliable"])
        self.assertIsNotNone(ok["slip"]["10000"])
        # a pool whose composition was fetched is estimated from the reported token side
        deep["own"] = 60_000
        deep["side"], deep["side_src"] = pr.side_of(deep)
        t2 = pr.finish_token({k: t[k] for k in ("address", "symbol", "name", "price_usd", "volume_24h_usd")}, t["pools"])
        deep = [p for p in t2["pools"] if p["address"] == "deep"][0]
        self.assertTrue(deep["reliable"])
        self.assertGreater(deep["slip"]["10000"], 10)

    def test_blocked_pools_never_win(self):
        look = analyse([pool("fake", FAKE, 90_000_000), pool("real", USDC, 300_000)], lookalikes=[FAKE])
        self.assertIn("LOOKALIKE PARTNER", [p for p in look["pools"] if p["address"] == "fake"][0]["flags"])
        self.assertEqual(look["best"]["10000"]["address"], "real")
        nothing = analyse([pool("p", USDC, 300_000, vol=0)])
        self.assertIn("NO TRADING", nothing["pools"][0]["flags"])
        self.assertIsNone(nothing["best"]["10000"]["address"])
        self.assertIn("No pool qualified", nothing["best"]["10000"]["reason"])

    def test_flags_reuse_the_page_thresholds(self):
        young = (pr.datetime.fromtimestamp(NOW - 3 * 86400, pr.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t = analyse([pool("thin", USDC, pr.THIN_POOL_USD - 1), pool("edge", USDC, pr.THIN_POOL_USD), pool("new", USDC, 1_000_000, created=young)])
        f = {p["address"]: p["flags"] for p in t["pools"]}
        self.assertIn("THIN POOL", f["thin"])
        self.assertNotIn("THIN POOL", f["edge"])
        self.assertIn("NEW POOL", f["new"])
        self.assertEqual(pr.THIN_POOL_USD, pvp.THIN_POOL_USD)
        self.assertEqual(pr.YOUNG_DAYS, 7)

    def test_unknown_partner_needs_the_coin_list(self):
        t = analyse([pool("u", OTHER, 1_000_000)], listed={SOL})
        self.assertIn("UNKNOWN PARTNER", t["pools"][0]["flags"])
        t = analyse([pool("u", OTHER, 1_000_000)], listed=None)           # no list this run: do not guess
        self.assertNotIn("UNKNOWN PARTNER", t["pools"][0]["flags"])

    def test_dust_pools_are_left_out(self):
        t = analyse([pool("dust", USDC, 10, vol=5), pool("ok", USDC, 100_000)])
        self.assertEqual([p["address"] for p in t["pools"]], ["ok"])


class OutOfLine(unittest.TestCase):
    def pools(self, dev):
        base = [pool("a", USDC, 3_000_000), pool("b", USDT, 3_000_000), pool("c", SOL, 3_000_000)]
        base.append(pool("x", USDC, 500_000, price=1.0 + dev / 100.0))
        return analyse(base)

    def flags(self, t, a="x"):
        return [p for p in t["pools"] if p["address"] == a][0]["flags"]

    def test_threshold_is_two_percent(self):
        self.assertEqual(pr.OUT_OF_LINE_PCT, 2.0)
        self.assertNotIn("OUT OF LINE", self.flags(self.pools(1.9)))
        self.assertNotIn("OUT OF LINE", self.flags(self.pools(2.0)))        # exactly 2% is not "more than 2%"
        self.assertIn("OUT OF LINE", self.flags(self.pools(2.1)))
        self.assertIn("OUT OF LINE", self.flags(self.pools(-3.0)))          # below the median counts the same
        self.assertEqual(self.pools(2.1)["out_of_line"], ["x"])

    def test_far_off_is_kept_out_of_the_best_pair(self):
        t = self.pools(25.0)
        self.assertIn("FAR OFF PRICE", self.flags(t))
        self.assertFalse([p for p in t["pools"] if p["address"] == "x"][0]["eligible"])
        self.assertTrue([p for p in t["pools"] if p["address"] == "a"][0]["eligible"])

    def test_small_pools_do_not_set_or_get_compared(self):
        t = analyse([pool("a", USDC, 3_000_000), pool("b", USDT, 3_000_000), pool("tiny", USDC, pr.MIN_COMPARE_TVL - 1, price=1.5)])
        tiny = [p for p in t["pools"] if p["address"] == "tiny"][0]
        self.assertIsNone(tiny["dev_pct"])
        self.assertNotIn("OUT OF LINE", tiny["flags"])

    def test_no_comparison_with_fewer_than_two_reference_pools(self):
        t = analyse([pool("a", USDC, 3_000_000, price=1.5)])
        self.assertIsNone(t["median_price"])
        self.assertIsNone(t["pools"][0]["dev_pct"])

    def test_median_is_liquidity_weighted(self):
        t = analyse([pool("a", USDC, 9_000_000, price=1.0), pool("b", USDT, 100_000, price=1.5), pool("c", SOL, 100_000, price=1.5)])
        self.assertAlmostEqual(t["median_price"], 1.0)


class Verify(unittest.TestCase):
    def test_suspect_pool_drops_out_and_the_next_wins(self):
        # "big" looks deepest by headline value but its token side is 0.5% of the value
        lists = [pool("big", USDC, 20_000_000), pool("real", USDT, 2_000_000)]
        comp = {"big": pool("big", USDC, 20_000_000, own=100_000), "real": pool("real", USDT, 2_000_000, own=1_000_000)}
        api = FakeApi({TOK: lists}, comp)
        t = analyse(api.get("/onchain/networks/solana/tokens/%s/pools" % TOK)["data"])
        self.assertEqual(t["best"]["10000"]["address"], "big")             # before the check
        used = pr.verify_composition(api, [t], NOW, [], None, 10)
        self.assertGreaterEqual(used, 1)
        big = [p for p in t["pools"] if p["address"] == "big"][0]
        self.assertIn("SUSPECT POOL", big["flags"])
        self.assertEqual(big["side"], 100_000)                              # the reported (tiny) side is used for a suspect pool
        self.assertEqual(t["best"]["10000"]["address"], "real")

    def test_lopsided_pool_is_not_favoured(self):
        lists = [pool("a", USDC, 4_000_000), pool("b", USDT, 3_000_000)]
        comp = {"a": pool("a", USDC, 4_000_000, own=400_000), "b": pool("b", USDT, 3_000_000, own=2_900_000)}
        t = analyse(lists)
        pr.verify_composition(FakeApi({}, comp), [t], NOW, [], None, 10)
        a = [p for p in t["pools"] if p["address"] == "a"][0]
        b = [p for p in t["pools"] if p["address"] == "b"][0]
        self.assertEqual(a["side"], 400_000)                                # reported side below half: used
        self.assertEqual(b["side"], 1_500_000)                              # reported side above half: capped at half
        self.assertEqual(t["best"]["10000"]["address"], "b")

    def test_verification_respects_the_call_cap(self):
        lists = [pool("p%d" % i, USDC, 1_000_000 + i) for i in range(10)]
        comp = {"p%d" % i: pool("p%d" % i, USDC, 1_000_000 + i, own=500_000) for i in range(10)}
        t = analyse(lists)
        api = FakeApi({}, comp)
        self.assertEqual(pr.verify_composition(api, [t], NOW, [], None, 0), 0)
        self.assertEqual(api.calls_this_run, 0)
        self.assertLessEqual(pr.verify_composition(api, [t], NOW, [], None, 10), pr.VERIFY_CALLS)

    def test_failed_verification_keeps_the_estimate(self):
        t = analyse([pool("a", USDC, 4_000_000)])
        before = t["best"]["10000"]["slippage_pct"]
        pr.verify_composition(FakeApi({}, {}, fail_multi=True), [t], NOW, [], None, 10)
        self.assertEqual(t["best"]["10000"]["slippage_pct"], before)
        self.assertEqual(t["pools"][0]["side_src"], "half of pool value")


class Run(unittest.TestCase):
    def rows(self, n=3):
        rs = [{"address": SOL, "symbol": "SOL", "name": "Wrapped SOL", "price_usd": 80.0, "volume_24h_usd": 9e9, "flags": ""}]
        for i in range(n):
            rs.append({"address": "Tok%d" % i + "A" * 38, "symbol": "T%d" % i, "name": "Token %d" % i, "price_usd": 1.0, "volume_24h_usd": 1e6 * (n - i), "flags": ""})
        return rs

    def api_for(self, rows, **k):
        lists = {r["address"]: [pool("pool-" + r["symbol"], USDC, 2_000_000, token=r["address"], price=r["price_usd"])] for r in rows}
        return FakeApi(lists, **k)

    def test_pick_tokens(self):
        rows = self.rows(5) + [{"address": "L" * 40, "symbol": "FAKE", "price_usd": 1, "volume_24h_usd": 1e12, "flags": ""},
                               {"address": "Z" * 40, "symbol": "ZERO", "price_usd": 1, "volume_24h_usd": 1e11, "flags": "NO USABLE LIQUIDITY"}]
        got = pr.pick_tokens(rows, [{"address": "L" * 40}], top=3)
        syms = [t["symbol"] for t in got]
        self.assertEqual(len(got), 3)
        self.assertIn("SOL", syms)
        self.assertNotIn("FAKE", syms)
        self.assertNotIn("ZERO", syms)

    def test_call_math(self):
        rows = self.rows(3)
        api = self.api_for(rows)
        out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None)
        self.assertEqual(out["calls"]["pool_lists"], 4)
        self.assertEqual(api.calls_this_run, out["calls"]["coingecko"])
        self.assertLessEqual(api.calls_this_run, 4 + pr.VERIFY_CALLS)
        # worst case: 20 pool lists (SOL is one of the 20) + 4 composition checks = 24, inside the run's own cap of 25 and the 40-call daily cap
        self.assertEqual((pr.TOP_TOKENS, pr.VERIFY_CALLS, pr.DEFAULT_MAX_CALLS), (20, 4, 25))
        self.assertGreaterEqual(pr.DEFAULT_MAX_CALLS, pr.TOP_TOKENS + pr.VERIFY_CALLS)
        self.assertEqual(len(pr.pick_tokens(self.rows(30), [], top=pr.TOP_TOKENS)), pr.TOP_TOKENS)
        self.assertLess(pr.DEFAULT_MAX_CALLS, pvp.DEFAULT_MAX_CALLS_PER_RUN)

    def test_payload_is_json_safe(self):
        rows = self.rows(2)
        out = pr.run(self.api_for(rows), rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None)
        json.dumps(out, allow_nan=False)                                    # no inf / nan anywhere
        self.assertEqual(out["bands"][-1][0], None)

    def test_the_cap_stops_cleanly_and_reports_what_was_missed(self):
        rows = self.rows(5)
        api = self.api_for(rows, max_calls=3)
        out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None)
        self.assertEqual(len(out["tokens"]), 3)
        self.assertEqual(len(out["not_fetched"]), 3)
        self.assertLessEqual(api.calls_this_run, 3)

    def test_one_failing_token_does_not_stop_the_rest(self):
        rows = self.rows(3)
        api = self.api_for(rows)
        del api.lists[rows[2]["address"]]
        out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None)
        self.assertEqual(len(out["tokens"]), 3)
        self.assertEqual(out["not_fetched"], [rows[2]["symbol"]])

    def test_everything_failing_returns_none_and_never_raises(self):
        rows = self.rows(2)
        self.assertIsNone(pr.run(FakeApi({}), rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None))

    def test_jupiter_failure_keeps_the_tab(self):
        rows = self.rows(2)
        def boom(url, **k):
            raise OSError("down")
        out = pr.run(self.api_for(rows), rows, [], {r["address"]: {"attributes": {"decimals": 6}} for r in rows}, jupiter=True,
                     cache_dir=tempfile.mkdtemp(), fetch=boom, sleep=lambda s: None, now=NOW, log=lambda *a: None)
        self.assertFalse(out["jupiter"]["ok"])
        self.assertTrue(all(t["jupiter"] is None for t in out["tokens"]))
        self.assertGreater(len(out["tokens"]), 0)


class Jupiter(unittest.TestCase):
    def quote(self, out_raw, meta=None, fetch=None, qp=None, size=10_000, cache=None, bud=None):
        meta = meta or {"address": TOK, "price_usd": 2.0}
        calls = []
        def f(url, **k):
            calls.append(url)
            return {"outAmount": str(out_raw), "routePlan": [{"swapInfo": {"label": "Orca"}}, {"swapInfo": {"label": "Raydium"}}, {"swapInfo": {"label": "Orca"}}]}
        cache = cache or outside.Cache(tempfile.mkdtemp())
        q = pr.jup_quote_for(meta, 6, size, cache, fetch or f, lambda s: None, bud or outside.Budget(5, 0), qp)
        return q, calls

    def test_amount_and_loss(self):
        q, calls = self.quote(9_950_000_000)                               # $9,950 of USDC back for $10k
        self.assertIn("amount=5000000000", calls[0])                       # 10,000 / $2 = 5,000 tokens at 6 decimals
        self.assertAlmostEqual(q["loss_pct"], 0.5)
        self.assertEqual(q["venues"], ["Orca", "Raydium"])
        self.assertEqual(q["quote_asset"], "USDC")

    def test_quote_asset_price_is_applied(self):
        q, _ = self.quote(10_000_000_000, qp={USDC: 0.999})
        self.assertAlmostEqual(q["out_usd"], 9_990.0)
        self.assertAlmostEqual(q["loss_pct"], 0.1)

    def test_usdc_is_quoted_into_usdt(self):
        q, calls = self.quote(10_000_000_000, meta={"address": USDC, "price_usd": 1.0})
        self.assertIn("outputMint=" + USDT, calls[0])
        self.assertEqual(q["quote_asset"], "USDT")

    def test_better_than_coingecko_price_is_kept_as_a_negative_loss(self):
        q, _ = self.quote(10_020_000_000)
        self.assertAlmostEqual(q["loss_pct"], -0.2)

    def test_a_near_zero_quote_is_marked_unusable(self):
        q, _ = self.quote(3)
        self.assertTrue(q["unusable"])
        self.assertIsNone(q["loss_pct"])

    def test_missing_price_or_decimals_means_no_quote(self):
        cache = outside.Cache(tempfile.mkdtemp())
        self.assertIsNone(pr.jup_quote_for({"address": TOK, "price_usd": None}, 6, 1000, cache, lambda u, **k: {}, lambda s: None, outside.Budget(5, 0)))
        self.assertIsNone(pr.jup_quote_for({"address": TOK, "price_usd": 1.0}, None, 1000, cache, lambda u, **k: {}, lambda s: None, outside.Budget(5, 0)))

    def test_cached_and_capped_and_failing(self):
        cache = outside.Cache(tempfile.mkdtemp())
        q1, c1 = self.quote(9_950_000_000, cache=cache)
        q2, c2 = self.quote(1, cache=cache)                                # cached: the new answer is never fetched
        self.assertEqual((len(c1), len(c2), q1["loss_pct"], q2["loss_pct"]), (1, 0, q2["loss_pct"], q2["loss_pct"]))
        spent = outside.Budget(0, 0)
        q3, c3 = self.quote(9_950_000_000, size=1_000, bud=spent)          # cap of zero calls: no request, no quote
        self.assertEqual((q3, c3), (None, []))
        def bad(url, **k):
            raise OSError("no route")
        q4, _ = self.quote(0, fetch=bad, size=2_000)
        self.assertIsNone(q4)

    def test_add_jupiter_stops_after_repeated_failures(self):
        toks = [{"address": "T%d" % i, "price_usd": 1.0} for i in range(10)]
        n = []
        def bad(url, **k):
            n.append(url)
            raise OSError("down")
        st = pr.add_jupiter(toks, {t["address"]: 6 for t in toks}, outside.Cache(tempfile.mkdtemp()), bad, lambda s: None)
        self.assertFalse(st["ok"])
        self.assertEqual(len(n), 3)
        self.assertTrue(all(t["jupiter"] is None for t in toks))


class Fixtures(unittest.TestCase):
    def test_recorded_real_payload_is_consistent(self):
        d = json.load(open(os.path.join(ROOT, "fixtures", "pairs", "pairs.json")))
        self.assertGreaterEqual(len(d["tokens"]), 10)
        json.dumps(d, allow_nan=False)
        for t in d["tokens"]:
            for s in ("1000", "10000", "100000"):
                b = t["best"][s]
                if b["address"]:
                    p = [x for x in t["pools"] if x["address"] == b["address"]][0]
                    self.assertTrue(p["eligible"])
                    self.assertAlmostEqual(b["slippage_pct"], pr.slippage(int(s), p["side"]), places=9)
                    others = [pr.slippage(int(s), x["side"]) for x in t["pools"] if x["eligible"] and x["side"]]
                    self.assertLessEqual(b["slippage_pct"], min(others) + 1e-12)
            for p in t["pools"]:
                if "OUT OF LINE" in p["flags"]:
                    self.assertGreater(abs(p["dev_pct"]), pr.OUT_OF_LINE_PCT)
                self.assertEqual(p["eligible"], pr.eligible(p))


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
