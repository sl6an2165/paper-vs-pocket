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
import poolfees  # noqa: E402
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

    def test_fee_is_included(self):
        base, with_fee = pr.slippage(10_000, 1_000_000), pr.slippage(10_000, 1_000_000, 0.25)
        self.assertAlmostEqual(with_fee, 1.2351790886, places=8)
        self.assertGreater(with_fee, base + 0.24)                       # about the fee itself plus the price move on the smaller amount
        self.assertEqual(pr.slippage(10_000, 1_000_000, 0), base)
        self.assertAlmostEqual(pr.slippage(10_000, 1_000_000, 100), 100.0)   # a 100% fee loses everything
        self.assertAlmostEqual(pr.slippage(10_000, 1_000_000, -5), base)     # a nonsense fee is ignored, not rewarded

    def test_fee_comes_from_the_pool_name_or_the_documented_default(self):
        self.assertEqual(pr.fee_of("USDC / USDT 0.01%"), (0.01, "from the pool's name"))
        self.assertEqual(pr.fee_of("SOL / USDC 0.04%")[0], 0.04)
        self.assertEqual(pr.fee_of("SOL / USDC"), (pr.DEFAULT_FEE_PCT, "assumed 0.25%"))
        self.assertEqual(pr.fee_of(None)[0], pr.DEFAULT_FEE_PCT)
        self.assertEqual(pr.fee_of("100% / X")[0], pr.DEFAULT_FEE_PCT)    # a percent in the middle of a name is not a fee tier
        self.assertEqual(pr.DEFAULT_FEE_PCT, 0.25)

    def test_pool_records_carry_the_fee_and_use_it(self):
        t = analyse([pool("p1", USDC, 2_000_000, name="TOK / USDC 0.01%"), pool("p2", USDC, 2_000_000, name="TOK / USDC")])
        p = {x["address"]: x for x in t["pools"]}
        self.assertEqual((p["p1"]["fee_pct"], p["p1"]["fee_src"]), (0.01, "from the pool's name"))
        self.assertEqual((p["p2"]["fee_pct"], p["p2"]["fee_src"]), (0.25, "assumed 0.25%"))
        self.assertAlmostEqual(p["p1"]["slip"]["10000"], pr.slippage(10_000, p["p1"]["side"], 0.01))
        self.assertLess(p["p1"]["slip"]["10000"], p["p2"]["slip"]["10000"])
        self.assertEqual(t["best"]["10000"]["address"], "p1")             # same depth: the cheaper fee wins
        self.assertIn("fee included", t["best"]["10000"]["reason"])
        self.assertIn("if sold into this one pool", t["best"]["10000"]["reason"])

    def test_fee_note_says_assumed_only_when_the_fee_was_assumed(self):
        self.assertEqual(pr.fee_note({"fee_src": "from the pool's name", "fee_pct": 0.01}), "(fee included)")
        self.assertEqual(pr.fee_note({"fee_src": "assumed 0.25%", "fee_pct": 0.25}), "(incl. an assumed 0.25% fee)")
        self.assertEqual(pr.fee_note({}), "(incl. an assumed 0.25% fee)")                 # no source recorded: never claim a measured fee
        self.assertEqual(pr.fee_note({"fee_src": "from the Orca pool account on Solana", "fee_pct": 0.04, "fee_kind": "fixed"}), "(fee included)")
        self.assertEqual(pr.fee_note({"fee_src": "from the Orca pool account on Solana", "fee_pct": 0.16, "fee_kind": "adaptive"}), "(fee included: base fee, can be higher)")
        self.assertEqual(pr.fee_note({"fee_src": "assumed 0.25%", "fee_pct": 0.25, "fee_kind": "adaptive"}), "(incl. an assumed 0.25% fee)")   # an assumption is never "read"
        assumed = analyse([pool("a", USDC, 2_000_000, name="TOK / USDC")])
        self.assertIn("(incl. an assumed 0.25% fee)", assumed["best"]["10000"]["reason"])
        self.assertNotIn("fee included", assumed["best"]["10000"]["reason"])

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
var out={slip:[],band:[],share:[],fee:[],fresh:[],note:[]};
var S=%s,R=%s;
S.forEach(function(s){R.forEach(function(r){out.slip.push(pmSlip(s,r));});});
[0,0.5,0.999,1,1.001,2.999,3,9.999,10,10.001,70].forEach(function(p){out.band.push(pmBand(p).key);});
S.forEach(function(s){R.forEach(function(r){[0,0.01,0.25,1,30].forEach(function(f){out.fee.push(pmSlip(s,r,f));});});});
[{fee_src:"from the pool's name",fee_pct:0.01},{fee_src:"assumed 0.25%%",fee_pct:0.25},{},null,{fee_src:"from the Orca pool account on Solana",fee_pct:0.04,fee_kind:"fixed"},{fee_src:"from the Orca pool account on Solana",fee_pct:0.16,fee_kind:"adaptive"},{fee_src:"assumed 0.25%%",fee_pct:0.25,fee_kind:"adaptive"}].forEach(function(p){out.note.push(pmFeeNote(p));});
out.routed=[[2.24,0.29],[1.32,0.03],[7.52,-0.04],[1.72,1.7],[0.93,0.75],[1.9,0.5],[2.0,1.0],[3,0.9],[0.5,0.01],[null,1],[1,null]].map(function(x){return pmRouted(x[0],x[1],1,2);});
var N=Date.parse('2026-12-10T12:00:00Z');
['2026-12-10 11:00','2026-12-08 12:00','2026-12-08 11:59','2026-12-03 12:00','2026-12-03 11:59','junk',''].forEach(function(g){out.fresh.push(pmFresh(g,N,48,7));});
out.share=[pmShare(10000,2500000),pmShare(10000,0),pmShare(10000,null)];
var pools=[{address:'a',eligible:true,side:1e6,tvl:5},{address:'b',eligible:true,side:2e6,tvl:4},{address:'c',eligible:false,side:9e9,tvl:9},{address:'d',eligible:true,side:2e6,tvl:8}];
out.best=pmBest(pools,10000).address;out.none=pmBest([{eligible:false,side:1e6,tvl:1}],1000);
console.log(JSON.stringify(out));""" % (json.dumps(sizes), json.dumps(sides))
        res = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        py = [pr.slippage(s, r) for s in sizes for r in sides]
        for a, b in zip(res["slip"], py):
            self.assertTrue((a is None and b is None) or abs(a - b) < 1e-9, (a, b))
        feepy = [pr.slippage(s, r, f) for s in sizes for r in sides for f in (0, 0.01, 0.25, 1, 30)]
        for a, b in zip(res["fee"], feepy):
            self.assertTrue((a is None and b is None) or abs(a - b) < 1e-9, (a, b))
        now = pr.datetime(2026, 12, 10, 12, 0, tzinfo=pr.timezone.utc)
        pyfresh = [pr.freshness(g, now) for g in ("2026-12-10 11:00", "2026-12-08 12:00", "2026-12-08 11:59", "2026-12-03 12:00", "2026-12-03 11:59", "junk", "")]
        self.assertEqual(res["fresh"], pyfresh)
        self.assertEqual(res["note"], [pr.fee_note(p) for p in ({"fee_src": "from the pool's name", "fee_pct": 0.01}, {"fee_src": "assumed 0.25%", "fee_pct": 0.25}, {}, None,
                                                                  {"fee_src": "from the Orca pool account on Solana", "fee_pct": 0.04, "fee_kind": "fixed"},
                                                                  {"fee_src": "from the Orca pool account on Solana", "fee_pct": 0.16, "fee_kind": "adaptive"},
                                                                  {"fee_src": "assumed 0.25%", "fee_pct": 0.25, "fee_kind": "adaptive"})])
        pairs_in = [(2.24, 0.29), (1.32, 0.03), (7.52, -0.04), (1.72, 1.7), (0.93, 0.75), (1.9, 0.5), (2.0, 1.0), (3, 0.9), (0.5, 0.01), (None, 1), (1, None)]
        self.assertEqual(res["routed"], [pr.routed_gap(a, b) for a, b in pairs_in])
        self.assertEqual(res["routed"], [True, True, True, False, False, True, True, True, False, False, False])
        self.assertEqual(pyfresh, ["fresh", "fresh", "stale", "stale", "hidden", "hidden", "hidden"])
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


class WashVolume(unittest.TestCase):
    def test_threshold_is_one_hundred_times_the_pool(self):
        self.assertEqual(pr.WASH_VOLUME_RATIO, 100.0)
        t = analyse([pool("ok", USDC, 100_000, vol=9_900_000), pool("edge", USDC, 100_000, vol=10_000_000), pool("wash", USDC, 171_000, vol=28_000_000)])
        flags = {p["address"]: p["flags"] for p in t["pools"]}
        self.assertNotIn("VOLUME FAR ABOVE POOL", flags["ok"])
        self.assertNotIn("VOLUME FAR ABOVE POOL", flags["edge"])          # exactly 100x is not "above"
        self.assertIn("VOLUME FAR ABOVE POOL", flags["wash"])             # the ACR case: $28M on a $171k pool
        self.assertIn("VOLUME FAR ABOVE POOL", pr.FLAG_HELP)
        self.assertIn("unreliable", pr.FLAG_HELP["VOLUME FAR ABOVE POOL"])

    def test_dust_pools_do_not_trigger_the_warning(self):
        t = analyse([pool("dust", SOL, 0.02, vol=24_000_000), pool("ok", USDC, 100_000, vol=50_000)])
        self.assertNotIn("VOLUME FAR ABOVE POOL", [f for p in t["pools"] for f in p["flags"]])
        self.assertIsNone(t["volume_warning"])
        self.assertEqual(pr.WASH_MIN_POOL_USD, 1000.0)

    def test_the_card_gets_a_warning_for_the_biggest_pool(self):
        t = analyse([pool("wash", USDC, 171_000, vol=28_000_000), pool("fine", USDC, 100_000, vol=50_000)])
        vw = t["volume_warning"]
        self.assertEqual((vw["address"], round(vw["ratio"])), ("wash", 164))
        self.assertIsNone(analyse([pool("fine", USDC, 100_000, vol=50_000)])["volume_warning"])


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

    def test_one_entry_per_ticker(self):
        real, copy1, copy2 = "R" * 40, "C" * 40, "D" * 40
        rows = [{"address": copy1, "symbol": "STRN", "price_usd": 1, "volume_24h_usd": 9e6, "main_pool_tvl_usd": 5e4, "flags": ""},
                {"address": real, "symbol": "strn", "price_usd": 1, "volume_24h_usd": 3e6, "main_pool_tvl_usd": 4e6, "flags": ""},
                {"address": copy2, "symbol": "STRN", "price_usd": 1, "volume_24h_usd": 1e6, "main_pool_tvl_usd": 1e3, "flags": ""},
                {"address": "S" * 40, "symbol": "OTHER", "price_usd": 1, "volume_24h_usd": 1e6, "main_pool_tvl_usd": 1e6, "flags": ""}]
        got = pr.pick_tokens(rows, [], top=10)
        self.assertEqual([t["address"] for t in got if t["symbol"].upper() == "STRN"], [real])      # most money in its pool, not most volume
        hidden = [x for t in got if t["address"] == real for x in t["same_ticker_hidden"]]
        self.assertEqual(sorted(x["address"] for x in hidden), sorted([copy1, copy2]))
        self.assertEqual(len({t["symbol"].upper() for t in got}), len(got))
        core = [{"address": SOL, "symbol": "SOL", "volume_24h_usd": 1, "main_pool_tvl_usd": 1, "flags": ""},
                {"address": "F" * 40, "symbol": "SOL", "volume_24h_usd": 9e9, "main_pool_tvl_usd": 9e9, "flags": ""}]
        self.assertEqual(pr.pick_tokens(core, [], top=5)[0]["address"], SOL)                       # the real mint beats a bigger fake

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
        api = self.api_for(rows, max_calls=5)                      # 5 calls = 3 pool lists + the 2 kept back for the composition check
        out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None)
        self.assertEqual(len(out["tokens"]), 3)
        self.assertEqual(len(out["not_fetched"]), 3)
        self.assertLessEqual(api.calls_this_run, 5)
        self.assertEqual(api.max_calls, 5)                         # the cap is restored after the lists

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


class JupiterSmallQuote(unittest.TestCase):
    def test_compared_with_its_own_small_quote_not_coingecko(self):
        def fetch(url, **k):
            amt = int(url.split("amount=")[1].split("&")[0])
            usd = amt / 1e6 * 2.0                                       # the token is $2; Jupiter returns 99.5% of $100, 99% of $1k, 98% of $10k
            frac = 0.995 if usd <= 100 else 0.99 if usd <= 1000 else 0.98
            return {"outAmount": str(int(usd * frac * 1e6)), "routePlan": [{"swapInfo": {"label": "Orca"}}]}
        # CoinGecko says $2.20, which would read as a 9% LOSS if used as the reference; the $100 quote from Jupiter's Metis Swap API says 1.5% and 0.5%
        toks = [{"address": TOK, "price_usd": 2.2}]
        st = pr.add_jupiter(toks, {TOK: 6}, outside.Cache(tempfile.mkdtemp()), fetch, lambda s: None)
        j = toks[0]["jupiter"]
        self.assertTrue(st["ok"])
        self.assertAlmostEqual(j["1000"]["vs_small_pct"], 100 * (1 - 0.99 / 0.995), places=3)
        self.assertAlmostEqual(j["10000"]["vs_small_pct"], 100 * (1 - 0.98 / 0.995), places=3)
        self.assertAlmostEqual(j["1000"]["small_out_usd"], 100 / 2.2 * 2.0 * 0.995, places=3)   # the reference quote is stored beside the figure
        self.assertEqual(pr.JUP_REF_USD, 100)

    def test_unusable_small_quote_means_no_numbers(self):
        toks = [{"address": TOK, "price_usd": 2.0}]
        pr.add_jupiter(toks, {TOK: 6}, outside.Cache(tempfile.mkdtemp()), lambda u, **k: {"outAmount": "1", "routePlan": []}, lambda s: None)
        self.assertEqual(toks[0]["jupiter"], {"unusable": True})

    def test_quote_budget_covers_the_run(self):
        self.assertGreaterEqual(pr.JUP_MAX_QUOTES, pr.TOP_TOKENS * 3)    # 20 tokens x ($100 reference + $1k + $10k)


def _onchain_feed():
    """An rpc(method, params) stand-in for Solana getMultipleAccounts that answers with REAL account bytes captured on 10 Dec 2026
    (tests/fixtures_poolfees_accounts.json): orcaA = an Orca adaptive pool (0.16%), rayB = a Raydium CLMM pool (0.04%, fixed) with its real config,
    metC = a Meteora DLMM pool (0.1%, base fee). Every call is recorded in .calls."""
    import base64
    fx = json.load(open(os.path.join(HERE, "fixtures_poolfees_accounts.json")))
    pools = {p["address"]: p for p in fx["pools"]}
    orca = [a for a, p in pools.items() if p["dex"] == "orca" and p["old_api_kind"] == "adaptive"][0]
    ray = [a for a, p in pools.items() if p["owner"] == poolfees.CLMM_PROGRAM and p["old_api_kind"] == "fixed"][0]
    met = [a for a, p in pools.items() if p["owner"] == poolfees.DLMM_PROGRAM and p["old_api_fee_pct"] == 0.1][0]
    acc = {"orcaA": pools[orca], "rayB": pools[ray], "metC": pools[met]}
    acc.update({c["address"]: c for c in fx["configs"]})
    def rpc(method, params):
        rpc.calls.append(params[0])
        return {"context": {"slot": 1}, "value": [{"owner": acc[a]["owner"], "data": [acc[a]["data_base64"], "base64"]} if a in acc else None for a in params[0]]}
    rpc.calls = []
    return rpc


class RealFees(unittest.TestCase):
    """pool fees read on-chain from each pool's own account (poolfees.py) and what they do to the choice"""
    def lists(self):
        return [pool("orcaA", USDC, 2_000_000, dex="orca", name="TOK / USDC"), pool("rayB", USDC, 2_000_000, dex="raydium-clmm", name="TOK / USDC"),
                pool("metC", USDC, 2_000_000, dex="meteora", name="TOK / USDC"), pool("pumpD", USDC, 2_000_000, dex="pumpswap", name="TOK / USDC")]

    def feed(self):
        return _onchain_feed()

    def test_fees_are_read_attached_and_change_the_choice(self):
        t = analyse(self.lists())
        self.assertTrue(all(p["fee_src"] == "assumed 0.25%" for p in t["pools"]))
        out = [t]
        cov = pr.attach_fees(out, None, NOW, self.feed(), lambda s: None, log=lambda *a: None)
        p = {x["address"]: x for x in out[0]["pools"]}
        self.assertEqual((p["orcaA"]["fee_pct"], p["orcaA"]["fee_kind"], p["orcaA"]["fee_src"]), (0.16, "adaptive", "from the Orca pool account on Solana"))
        self.assertEqual((p["rayB"]["fee_pct"], p["rayB"]["fee_kind"], p["rayB"]["fee_src"]), (0.04, "fixed", "from the Raydium pool account on Solana"))
        self.assertEqual((p["metC"]["fee_pct"], p["metC"]["fee_kind"], p["metC"]["fee_src"]), (0.1, "adaptive", "from the Meteora DLMM pool account on Solana"))
        self.assertEqual((p["pumpD"]["fee_pct"], p["pumpD"]["fee_src"]), (0.25, "assumed 0.25%"))      # no on-chain fee source here: stays assumed
        self.assertEqual(out[0]["best"]["10000"]["address"], "rayB")           # the 0.04% pool now wins the tie the assumption made
        self.assertIn("(fee included)", out[0]["best"]["10000"]["reason"])
        self.assertAlmostEqual(p["orcaA"]["slip"]["10000"], pr.slippage(10_000, p["orcaA"]["side"], 0.16))
        self.assertEqual((cov["rows"], cov["from_chain"], cov["assumed"], cov["adaptive"]), (4, 3, 1, 2))
        self.assertEqual(cov["by_source"], {"orca": 1, "raydium": 1, "meteora": 1})
        self.assertEqual(cov["calls"], 2)                                      # Solana RPC: the pools, then the Raydium config
        self.assertIn("not CoinGecko", cov["via"])

    def test_a_failing_rpc_leaves_the_pools_on_the_assumption(self):
        good = self.feed()
        def fake(method, params):
            if fake.n == 1:
                raise OSError("HTTP 429")
            fake.n += 1
            return good(method, params)
        fake.n = 0
        out = [analyse(self.lists())]
        cov = pr.attach_fees(out, None, NOW, fake, lambda s: None, log=lambda *a: None)
        p = {x["address"]: x for x in out[0]["pools"]}
        self.assertEqual(p["orcaA"]["fee_src"], "from the Orca pool account on Solana")      # read in the first call
        self.assertEqual(p["rayB"]["fee_src"], "assumed 0.25%")                              # its config call failed
        self.assertEqual(cov["sources"]["raydium"]["error"], "HTTP 429")
        self.assertEqual(cov["from_chain"], 2)

    def test_everything_failing_never_raises(self):
        def boom(method, params):
            raise OSError("down")
        out = [analyse(self.lists())]
        cov = pr.attach_fees(out, None, NOW, boom, lambda s: None, log=lambda *a: None)
        self.assertEqual((cov["from_chain"], cov["assumed"]), (0, 4))
        self.assertEqual(out[0]["best"]["10000"]["address"], "metC")        # unchanged assumed-fee choice (ties go to more TVL, then the first)

    def test_a_name_fee_is_kept_when_nothing_is_read(self):
        out = [analyse([pool("x", USDC, 2_000_000, dex="pumpswap", name="TOK / USDC 0.3%")])]
        pr.attach_fees(out, None, NOW, lambda m, p: {"value": []}, lambda s: None, log=lambda *a: None)
        self.assertEqual((out[0]["pools"][0]["fee_pct"], out[0]["pools"][0]["fee_src"]), (0.3, "from the pool's name"))

    def test_the_snapshot_is_the_cache(self):
        out = [analyse(self.lists())]
        pr.attach_fees(out, None, NOW, self.feed(), lambda s: None, log=lambda *a: None)
        prior = {"tokens": out}
        again = [analyse(self.lists())]
        def never(method, params):
            raise AssertionError("a fresh fee must not be asked for again: %r" % (params,))
        cov = pr.attach_fees(again, prior, NOW + 86400, never, lambda s: None, log=lambda *a: None)
        self.assertEqual((cov["calls"], cov["from_chain"]), (0, 3))
        self.assertEqual(again[0]["best"]["10000"]["address"], "rayB")

    def test_snapshot_payload_keeps_fee_fields(self):
        out = [analyse(self.lists())]
        pr.attach_fees(out, None, NOW, self.feed(), lambda s: None, log=lambda *a: None)
        for p in out[0]["pools"]:
            self.assertIn("fee_kind", p)
            self.assertIn("fee_at", p)
        json.dumps(out, allow_nan=False)

    def test_run_reports_fee_coverage_and_never_exceeds_the_cap(self):
        rows = Run.rows(None, 3)
        for r in rows:
            r["_x"] = 1
        api = FakeApi({r["address"]: [pool("pool-" + r["symbol"], USDC, 2_000_000, token=r["address"], price=r["price_usd"], dex="orca")] for r in rows})
        feed = self.feed()
        def fake(method, params):
            fake.seen.append(params[0])
            res = feed(method, [["orcaA"] * len(params[0]), params[1]])     # every pool answers with the real Orca account
            return res
        fake.seen = []
        out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=lambda *a: None, fee_fetch=fake, sleep=lambda s: None)
        self.assertEqual(out["fees"]["from_chain"], 4)
        self.assertEqual(out["calls"]["pool_fees"], 1)
        self.assertEqual(len(fake.seen), 1)
        self.assertLessEqual(api.calls_this_run, 25)
        self.assertEqual(out["calls"]["coingecko"], api.calls_this_run)        # the RPC calls are not CoinGecko calls
        nofee = pr.run(FakeApi({r["address"]: [pool("pool-" + r["symbol"], USDC, 2_000_000, token=r["address"], dex="orca")] for r in rows}), rows, [], {}, jupiter=False, now=NOW,
                       log=lambda *a: None, fees=False)
        self.assertIsNone(nofee["fees"])
        self.assertEqual(nofee["calls"]["pool_fees"], 0)


class PropAmm(unittest.TestCase):
    def test_known_market_maker_venues_are_recognised(self):
        for d in ("humidifi", "HumidiFi", "solfi", "solfi-v2", "zerofi", "tessera-v", "TesseraV", "goonfi", "bisonfi", "scorch", "hadron", "obric-v2"):
            self.assertTrue(pr.is_prop_amm(d), d)
        for d in ("orca", "raydium", "raydium-clmm", "meteora", "pumpswap", "manifest", "byreal", "", None):
            self.assertFalse(pr.is_prop_amm(d), d)

    def test_high_turnover_on_a_market_maker_venue_gets_the_soft_flag_not_the_wash_warning(self):
        t = analyse([pool("hum", USDC, 500_000, vol=64_000_000, dex="humidifi"), pool("pump", USDC, 171_000, vol=28_000_000, dex="pumpswap"), pool("orca", USDC, 900_000, vol=50_000, dex="orca")])
        f = {p["address"]: p["flags"] for p in t["pools"]}
        self.assertIn("HIGH TURNOVER", f["hum"])
        self.assertNotIn("VOLUME FAR ABOVE POOL", f["hum"])
        self.assertIn("VOLUME FAR ABOVE POOL", f["pump"])                  # any other venue keeps the wash-trading warning
        self.assertNotIn("HIGH TURNOVER", f["pump"])
        self.assertIn("High turnover, typical of market-maker venues", pr.FLAG_HELP["HIGH TURNOVER"])
        self.assertNotIn("wash", pr.FLAG_HELP["HIGH TURNOVER"].replace("not by itself a sign of wash trading", ""))

    def test_the_card_note_is_soft_for_a_market_maker_pool(self):
        t = analyse([pool("hum", USDC, 500_000, vol=64_000_000, dex="humidifi")])
        self.assertEqual((t["volume_warning"]["kind"], t["volume_warning"]["dex"]), ("turnover", "humidifi"))
        w = analyse([pool("pump", USDC, 171_000, vol=28_000_000, dex="pumpswap")])
        self.assertEqual(w["volume_warning"]["kind"], "wash")

    def test_the_soft_flag_changes_no_choice(self):
        hot, calm = analyse([pool("hum", USDC, 2_000_000, vol=900_000_000, dex="humidifi")]), analyse([pool("hum", USDC, 2_000_000, vol=50_000, dex="humidifi")])
        self.assertEqual(hot["best"]["10000"]["address"], calm["best"]["10000"]["address"])
        self.assertTrue(hot["pools"][0]["eligible"])
        self.assertNotIn("HIGH TURNOVER", pr.BLOCKING)

    def test_the_documented_list_matches_the_code(self):
        doc = open(os.path.join(ROOT, "METHODOLOGY.md")).read().lower()
        for name in ("humidifi", "solfi", "zerofi", "tessera", "goonfi", "bisonfi", "scorch", "whalestreet", "hadron", "quantum", "quay", "alphaq", "aquifer", "obric"):
            self.assertIn(name, doc)
            self.assertIn(name, pr.PROP_AMM_KEYS | {"tessera"})


class Backfill(unittest.TestCase):
    def rows(self, n):
        rs = [{"address": SOL, "symbol": "SOL", "name": "Wrapped SOL", "price_usd": 80.0, "volume_24h_usd": 9e9, "flags": ""}]
        for i in range(n):
            rs.append({"address": "Tok%02d" % i + "A" * 37, "symbol": "T%d" % i, "name": "Token %d" % i, "price_usd": 1.0, "volume_24h_usd": 1e8 - i * 1e6, "flags": ""})
        return rs

    def api(self, rows, dud):
        lists = {}
        for r in rows:
            if r["symbol"] in dud:
                lists[r["address"]] = [pool("d-" + r["symbol"], USDC, 0.0, vol=9e6, token=r["address"], price=1.0)]          # a pool with no usable liquidity
            else:
                lists[r["address"]] = [pool("p-" + r["symbol"], USDC, 2_000_000, token=r["address"], price=r["price_usd"])]
        return FakeApi(lists)

    def test_tokens_with_no_eligible_pool_are_replaced_by_the_next_by_volume(self):
        rows = self.rows(10)
        out = pr.run(self.api(rows, {"T0", "T2"}), rows, [], {}, top=5, jupiter=False, fees=False, now=NOW, log=lambda *a: None)
        syms = [t["symbol"] for t in out["tokens"]]
        self.assertEqual(len(syms), 5)
        self.assertNotIn("T0", syms)
        self.assertNotIn("T2", syms)
        self.assertEqual(syms.count("SOL"), 1)
        self.assertEqual(sorted(syms), sorted(["SOL", "T1", "T3", "T4", "T5"]))              # backfilled in volume order
        self.assertTrue(all(any(p["eligible"] for p in t["pools"]) for t in out["tokens"]))
        self.assertEqual([x["symbol"] for x in out["skipped"]], ["T0", "T2"])
        self.assertTrue(all(x["reason"] for x in out["skipped"]))
        self.assertEqual(out["calls"]["pool_lists"], 7)

    def test_backfill_stays_inside_the_call_cap_and_keeps_calls_for_the_check(self):
        rows = self.rows(40)
        api = self.api(rows, {"T%d" % i for i in range(30)})                                  # nearly everything is a dud
        api.max_calls = 10
        out = pr.run(api, rows, [], {}, top=5, jupiter=False, fees=False, now=NOW, log=lambda *a: None)
        self.assertLessEqual(api.calls_this_run, 10)
        self.assertLessEqual(out["calls"]["pool_lists"], 10 - pr.VERIFY_RESERVE)
        self.assertLess(len(out["tokens"]), 5)                                                # fewer than asked: said plainly, not padded with no-pool tokens
        self.assertTrue(all(any(p["eligible"] for p in t["pools"]) for t in out["tokens"]))

    def test_backfill_can_be_turned_off(self):
        rows = self.rows(6)
        out = pr.run(self.api(rows, {"T0"}), rows, [], {}, top=4, jupiter=False, fees=False, now=NOW, backfill=False, log=lambda *a: None)
        self.assertEqual(out["skipped"], [])
        self.assertEqual(len(out["tokens"]), 4)
        self.assertIn("T0", [t["symbol"] for t in out["tokens"]])

    def test_the_candidate_list_is_capped(self):
        self.assertEqual(len(pr.pick_tokens(self.rows(60), [], top=20, extra=pr.BACKFILL_EXTRA)), 20 + pr.BACKFILL_EXTRA)
        self.assertEqual(len(pr.pick_tokens(self.rows(60), [], top=20)), 20)

    def test_sol_is_never_dropped(self):
        rows = self.rows(3)
        api = self.api(rows, set())
        api.lists[SOL] = [pool("d-SOL", USDC, 0.0, vol=1e6, token=SOL, price=80.0)]
        out = pr.run(api, rows, [], {}, top=3, jupiter=False, fees=False, now=NOW, log=lambda *a: None)
        self.assertIn("SOL", [t["symbol"] for t in out["tokens"]])


class Wording(unittest.TestCase):
    def files(self):
        return [f for f in ("page.py", "pairs.py", "pvp.py", "pairmath.js", "README.md", "METHODOLOGY.md", "OUTSIDE-LISTS.md",
                            "fixtures/pairs/pairs.json", "fixtures/outside/snapshot.json") if os.path.exists(os.path.join(ROOT, f))]

    def test_jupiter_quote_is_always_named_as_the_metis_swap_api(self):
        for f in self.files():
            s = open(os.path.join(ROOT, f)).read().lower().replace("\u2019", "\u2019")
            for bad in ("routed quote", "own small quote", "own $100 quote", "own small-size quote", "jupiter\u2019s own", "jupiter's own"):
                self.assertNotIn(bad, s, "%s: %r" % (f, bad))
        src = open(os.path.join(ROOT, "page.py")).read()
        # the box is titled exactly "Jupiter check · Metis Swap API (Powered by Jupiter)" (licence clause 2.3)
        self.assertIn("'Jupiter check \\u00b7 Metis Swap API ('", src)
        self.assertNotIn("'Jupiter check ('", src)
        self.assertIn("Metis Swap API \\u00b7 '", src)
        self.assertIn("'Powered by Jupiter'", src)

    def test_the_recorded_pairs_reasons_use_the_fee_note(self):
        d = json.load(open(os.path.join(ROOT, "fixtures", "pairs", "pairs.json")))
        for t_ in d["tokens"]:
            for s, b in t_["best"].items():
                if b["address"]:
                    p = [x for x in t_["pools"] if x["address"] == b["address"]][0]
                    self.assertIn("lost %s if sold" % pr.fee_note(p), b["reason"])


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
                    self.assertAlmostEqual(b["slippage_pct"], pr.pool_slip(p, int(s)), places=9)
                    others = [pr.pool_slip(x, int(s)) for x in t["pools"] if x["eligible"] and x["side"]]
                    self.assertLessEqual(b["slippage_pct"], min(others) + 1e-12)
            for p in t["pools"]:
                if "OUT OF LINE" in p["flags"]:
                    self.assertGreater(abs(p["dev_pct"]), pr.OUT_OF_LINE_PCT)
                self.assertEqual(p["eligible"], pr.eligible(p))
        syms = [t["symbol"].upper() for t in d["tokens"]]
        self.assertEqual(len(syms), len(set(syms)))                      # one entry per ticker
        self.assertTrue(all("fee_pct" in p and "fee_src" in p for t in d["tokens"] for p in t["pools"]))
        for t in d["tokens"]:
            for k, q in (t.get("jupiter") or {}).items():
                if isinstance(q, dict) and "vs_small_pct" in q:
                    self.assertIn("small_out_usd", q)

    def test_the_payload_dates_itself_for_the_staleness_check(self):
        d = json.load(open(os.path.join(ROOT, "fixtures", "pairs", "pairs.json")))
        self.assertRegex(d["generated"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertEqual((d["stale_hours"], d["hide_days"], d["default_fee_pct"]), (48, 7, 0.25))



class LikeForLike(unittest.TestCase):
    """Fix 1 (11 Dec 2026): the single pool and Jupiter's route are both measured against a $100 sale, fees left out."""

    def test_single_pool_impact_against_a_100_dollar_sale(self):
        self.assertAlmostEqual(pr.impact_vs_ref(10_000, 1e6), 100 * 9_900 / 1_010_000)
        self.assertIsNone(pr.impact_vs_ref(100, 1e6))          # the reference size itself
        self.assertIsNone(pr.impact_vs_ref(10_000, 0))
        self.assertIsNone(pr.impact_vs_ref(10_000, None))

    def test_js_twin(self):
        js = open(os.path.join(ROOT, "pairmath.js")).read() + """
var out={imp:[pmImpact(10000,1e6,100),pmImpact(1000,5e4,100),pmImpact(100,1e6,100),pmImpact(1000,0,100)],
 r:[pmRouted(3,0.5,1,2,1),pmRouted(3,0.5,1,2,2),pmRouted(3,-0.5,1,2,3),pmRouted(13.3,14.0,1,2,1)]};console.log(JSON.stringify(out));"""
        res = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        py = [pr.impact_vs_ref(10000, 1e6), pr.impact_vs_ref(1000, 5e4), pr.impact_vs_ref(100, 1e6), pr.impact_vs_ref(1000, 0)]
        for a, b in zip(res["imp"], py):
            self.assertTrue((a is None and b is None) or abs(a - b) < 1e-9, (a, b))
        self.assertEqual(res["r"], [pr.routed_gap(3, 0.5, 1), pr.routed_gap(3, 0.5, 2), pr.routed_gap(3, -0.5, 3), pr.routed_gap(13.3, 14.0, 1)])
        self.assertEqual(res["r"], [False, True, True, False])

    def test_split_pools_counts_only_pools_that_sell_the_token(self):
        def body(legs):
            return {"outAmount": "9950000000", "routePlan": [{"swapInfo": {"label": l, "ammKey": k, "inputMint": i}} for l, k, i in legs]}
        cache = outside.Cache(tempfile.mkdtemp())
        seq = body([("Pump.fun Amm", "P1", TOK), ("BisonFi", "P2", "So11111111111111111111111111111111111111112")])   # two hops in a row
        q = pr.jup_quote_for({"address": TOK, "price_usd": 2.0}, 6, 10_000, cache, lambda u, **k: seq, lambda s: None, outside.Budget(5, 0))
        self.assertEqual((q["split_pools"], q["route_pools"]), (1, 2))
        cache = outside.Cache(tempfile.mkdtemp())
        split = body([("Whirlpool", "W1", TOK), ("Raydium CLMM", "R1", TOK), ("BisonFi", "B1", "So11111111111111111111111111111111111111112")])
        q = pr.jup_quote_for({"address": TOK, "price_usd": 2.0}, 6, 10_000, cache, lambda u, **k: split, lambda s: None, outside.Budget(5, 0))
        self.assertEqual((q["split_pools"], q["route_pools"]), (2, 3))

    def test_recorded_fixture_no_longer_shows_the_known_errors(self):
        p = json.load(open(os.path.join(ROOT, "fixtures", "pairs", "pairs.json")))
        by = {t["symbol"]: t for t in p["tokens"]}
        def figs(sym):
            t = by[sym]
            b = t["best"]["10000"]
            pool = next(x for x in t["pools"] if x["address"] == b["address"])
            q = t["jupiter"]["10000"]
            return pr.impact_vs_ref(10_000, pool["side"]), q["vs_small_pct"], q["split_pools"]
        s, r, n = figs("GTA 7 VII")          # one pool sells the token (then a second hop): no "splits" sentence; the route is not cheaper
        self.assertEqual(n, 1)
        self.assertAlmostEqual(r, 14.0, delta=0.05)
        self.assertFalse(pr.routed_gap(s, r, n))
        s, r, n = figs("SOL")                # about 0.02%, shown as it is, not as "<0.01%"
        self.assertAlmostEqual(r, 0.023, delta=0.002)
        s, r, n = figs("USDC")               # no longer -0.34% (that came from CoinGecko's USDT price)
        self.assertGreaterEqual(r, 0)
        self.assertLess(r, 0.01)
        s, r, n = figs("WBTC")               # sold through 2 pools at once and much cheaper than one pool: the sentence is right here
        self.assertGreater(n, 1)
        self.assertTrue(pr.routed_gap(s, r, n))



class Breaker(Run):
    """Fix 2 (11 Dec 2026): after 3 pool-list failures in a row the run stops asking, and the payload says how short it is."""

    def test_three_failures_in_a_row_stop_the_pool_lists(self):
        rows = self.rows(8)
        api = self.api_for(rows)
        for r in rows[1:4]:                                     # T0, T1, T2 fail one after the other (SOL comes first and works)
            del api.lists[r["address"]]
        out = pr.run(api, rows, [], {}, jupiter=False, fees=False, now=NOW, log=lambda *a: None)
        self.assertEqual(pr.POOL_LIST_BREAKER, 3)
        self.assertEqual(api.calls_this_run, 4 + out["calls"]["verification"])   # SOL + 3 failures, then nothing more
        self.assertEqual([t["symbol"] for t in out["tokens"]], ["SOL"])
        self.assertEqual(out["stopped"], "3 failures in a row")
        self.assertEqual(out["not_fetched"], ["T0", "T1", "T2", "T3", "T4", "T5", "T6", "T7"])
        self.assertEqual(out["not_asked"], 5)                   # T3..T7 were never asked; T0..T2 got no answer
        self.assertFalse(out["complete"])
        self.assertEqual(out["target"], pr.TOP_TOKENS)

    def test_failures_that_are_not_in_a_row_do_not_trip_it(self):
        rows = self.rows(6)
        api = self.api_for(rows)
        for i in (1, 3, 5):
            del api.lists[rows[i]["address"]]
        out = pr.run(api, rows, [], {}, top=7, jupiter=False, fees=False, now=NOW, log=lambda *a: None)
        self.assertIsNone(out["stopped"])
        self.assertEqual(len(out["tokens"]), 4)
        self.assertEqual(out["target"], 7)
        self.assertEqual(out["not_asked"], 0)
        self.assertEqual(len(out["tokens"]) + len(out["skipped"]) + len(out["not_fetched"]), 7)   # every candidate accounted for (SOL + T0..T5)


class ShortList(unittest.TestCase):
    """A short pairs run does not overwrite a full snapshot that is still shown."""
    NOWT = 1765411200.0     # 2025-12-11 00:00 UTC

    def snap(self, n, generated):
        return {"generated": generated, "tokens": [{"symbol": "T%d" % i} for i in range(n)], "target": 20}

    def test_short_run_keeps_a_full_prior(self):
        prior, new = self.snap(20, "2025-12-10 00:00"), self.snap(7, "2025-12-11 00:00")
        logs = []
        self.assertIs(pvp.choose_pairs_snapshot(new, prior, 20, now=self.NOWT, log=logs.append), prior)
        self.assertIn("only 7 of 20", logs[0])

    def test_full_run_replaces_the_prior(self):
        prior, new = self.snap(20, "2025-12-10 00:00"), self.snap(20, "2025-12-11 00:00")
        self.assertIs(pvp.choose_pairs_snapshot(new, prior, 20, now=self.NOWT, log=lambda *a: None), new)

    def test_short_run_replaces_a_prior_that_is_short_or_too_old(self):
        new = self.snap(7, "2025-12-11 00:00")
        self.assertIs(pvp.choose_pairs_snapshot(new, self.snap(5, "2025-12-10 00:00"), 20, now=self.NOWT, log=lambda *a: None), new)
        self.assertIs(pvp.choose_pairs_snapshot(new, self.snap(20, "2025-12-03 00:00"), 20, now=self.NOWT, log=lambda *a: None), new)   # 8 days: hidden
        self.assertIs(pvp.choose_pairs_snapshot(new, None, 20, now=self.NOWT, log=lambda *a: None), new)

    def test_page_says_short_list(self):
        src = open(os.path.join(ROOT, "page.py")).read()
        self.assertIn("Short list: ", src)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_short_list_note_accounts_for_every_missing_token(self):
        """The note names a reason for every candidate that is not listed (11 Dec: "14 of 20 (CoinGecko did not answer for 3)" left 3 unexplained)."""
        import re
        src = open(os.path.join(ROOT, "page.py"), encoding="utf-8").read()
        fn = re.search(r"function shortListText\(P\)\{.*?\n function ", src, re.S).group(0)[:-len("\n function ")]
        tok = lambda n: [{"symbol": "T%d" % i} for i in range(n)]
        cases = [
            {"tokens": tok(14), "target": 20, "skipped": [], "not_fetched": ["a", "b", "c"]},
            {"tokens": tok(14), "target": 20, "skipped": [{"symbol": "X", "reason": "no pool above the dust bar"}] * 9, "not_fetched": ["a", "b", "c"]},
            {"tokens": tok(17), "target": 20, "skipped": [], "not_fetched": []},
            {"tokens": tok(1), "target": 20, "skipped": [], "not_fetched": ["a", "b", "c", "d", "e"], "stopped": "3 failures in a row", "not_asked": 2},
            {"tokens": tok(1), "target": 20, "skipped": [], "not_fetched": ["a", "b"], "stopped": "call limit"},
        ]
        js = "function short(a){return String(a).slice(0,4);}\n" + fn + "\nconsole.log(JSON.stringify(%s.map(shortListText)));" % json.dumps(cases)
        got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        tail = " (candidates are today\u2019s top tokens by 24h volume, without lookalikes, bonding curves, same-asset pools or repeated tickers)."
        self.assertEqual(got[0], "14 of 20 tokens this time. All 17 candidates were tried: 14 listed, 3 got no answer from CoinGecko; none were left to fill the list" + tail)
        self.assertEqual(got[1], "14 of 20 tokens this time. All 26 candidates were tried: 14 listed, 9 had no eligible pool (" +
                         "; ".join(["X: no pool above the dust bar"] * 9) + "), 3 got no answer from CoinGecko; none were left to fill the list" + tail)
        self.assertEqual(got[2], "17 of 20 tokens this time. Only 17 tokens qualified as candidates" + tail)
        self.assertEqual(got[3], "1 of 20 tokens this time. The run stopped asking CoinGecko for pool lists (3 failures in a row): 3 got no answer from CoinGecko and 2 were not asked.")
        self.assertEqual(got[4], "1 of 20 tokens this time. The run stopped asking CoinGecko for pool lists (call limit): 2 got no answer from CoinGecko.")
        for g, c in zip(got, cases):
            self.assertNotIn("undefined", g)
            self.assertNotIn("NaN", g)


class DustPoolsAndFailedSteps(unittest.TestCase):
    """12 Dec 2026: "Best pair: the pairs run failed (TypeError)" after 18 CoinGecko calls (the log held only the type). A pool worth $1-$2 with some
    volume has a token side under $1: side_of keeps it (side not None) but pool_slip is None, and sorting None against a float raised in
    verify_composition. One odd pool must not cost the whole tab, and an optional step failing must not either."""
    def dusty(self):
        return [pool("big", USDC, 2_000_000), pool("dust", USDC, 1.5, vol=5_000), pool("mid", USDT, 900_000)]

    def test_dust_pool_has_a_side_but_no_slippage(self):
        t = analyse(self.dusty())
        dust = next(p for p in t["pools"] if p["address"] == "dust")
        self.assertIsNotNone(dust["side"])
        self.assertIsNone(pr.pool_slip(dust, pr.DEFAULT_SIZE))

    def test_verify_composition_sorts_a_none_slippage_last(self):
        t = analyse(self.dusty())
        comp = {a: pool(a, USDC, tvl, own=tvl / 2) for a, tvl in (("big", 2_000_000), ("mid", 900_000), ("dust", 1.5))}
        used = pr.verify_composition(FakeApi({}, comp), [t], NOW, [], None, 10)       # raised TypeError before the fix
        self.assertGreaterEqual(used, 1)
        self.assertEqual(t["best"]["10000"]["address"], "big")

    def test_run_with_a_dust_pool_builds_the_tab(self):
        rows = Run().rows(2)
        lists = {}
        for r in rows:
            lists[r["address"]] = [pool("big-" + r["symbol"], USDC, 2_000_000, token=r["address"]),
                                   pool("dust-" + r["symbol"], USDC, 1.5, vol=5_000, token=r["address"]),
                                   pool("mid-" + r["symbol"], USDT, 900_000, token=r["address"])]
        logs = []
        out = pr.run(FakeApi(lists), rows, [], {}, jupiter=False, now=NOW, log=logs.append)
        self.assertIsNotNone(out)
        self.assertEqual(len(out["tokens"]), 3)
        self.assertFalse([l for l in logs if "failed" in str(l)], logs)

    def test_a_failing_composition_step_keeps_the_tab(self):
        rows = Run().rows(2)
        api = Run().api_for(rows)
        logs, real = [], pr.verify_composition
        def boom(*a, **k):
            raise TypeError("boom: https://rpc.example/?api-key=SECRET")
        pr.verify_composition = boom
        try:
            out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=logs.append)
        finally:
            pr.verify_composition = real
        self.assertEqual(len(out["tokens"]), 3)
        self.assertEqual(out["calls"]["verification"], 0)
        text = " ".join(str(l) for l in logs)
        self.assertIn("the composition check failed (TypeError at test_pairs.py:", text)
        self.assertNotIn("SECRET", text)                                    # the message is never logged, only the type and the place

    def test_a_failing_fee_step_keeps_the_tab(self):
        rows = Run().rows(2)
        api = Run().api_for(rows)
        logs, real = [], pr.attach_fees
        def boom(*a, **k):
            raise TypeError("x")
        pr.attach_fees = boom
        try:
            out = pr.run(api, rows, [], {}, jupiter=False, now=NOW, log=logs.append)
        finally:
            pr.attach_fees = real
        self.assertEqual(len(out["tokens"]), 3)
        self.assertIsNone(out["fees"])
        self.assertTrue(any("the pool fee step failed (TypeError at" in str(l) for l in logs), logs)

    def test_where_failed_names_the_type_and_the_place(self):
        w = ""
        try:
            pr.pool_record({}, TOK, NOW)
        except Exception as e:  # noqa: BLE001
            w = pr.where_failed(e)
        self.assertRegex(w, r"^\w+ at \w+\.py:\d+ in \w+$")

    def test_random_odd_pools_never_break_a_run(self):
        import random
        rnd = random.Random(12122026)
        tvls = [0, 0.4, 1, 1.2, 1.9, 2, 5, 999, 1000, 1500, 25_000, 3e6, 4e9]
        vols = [0, 1, 999, 1000, 5e4, 1e9]
        for case in range(250):
            rows = Run().rows(3)
            lists, comp = {}, {}
            for r in rows:
                ps = []
                for i in range(rnd.randint(1, 8)):
                    tvl, vol = rnd.choice(tvls), rnd.choice(vols)
                    partner = rnd.choice([USDC, USDT, SOL, "Other" + "Z" * 38])
                    addr = "%s-%d" % (r["symbol"], i)
                    own = rnd.choice([None, 0, 0.3, 1, tvl / 2, tvl, tvl * 2])
                    ps.append(pool(addr, partner, tvl, vol=vol, price=rnd.choice([0, 1.0, 1.01, 50]), token=r["address"], own=own,
                                   dex=rnd.choice(["orca", "raydium", "meteora", "humidifi", "x"]),
                                   created=rnd.choice([OLD, "2026-12-11T00:00:00Z", None])))
                    comp[addr] = pool(addr, partner, tvl, vol=vol, token=r["address"], own=rnd.choice([None, 0, 0.3, 1, tvl / 2, tvl]))
                lists[r["address"]] = ps
            logs = []
            out = pr.run(FakeApi(lists, comp), rows, [], {}, jupiter=False, fees=False, now=NOW, log=logs.append)
            self.assertFalse([l for l in logs if "failed (" in str(l)], (case, logs))
            if out is not None:
                json.dumps(out, allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
