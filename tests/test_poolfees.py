"""Real pool fees (poolfees.py): how each DEX's keyless API answer is read, the batching, the call cap, the timeout / failure fallbacks and the
reuse of fees kept in the pairs snapshot. Run: python3 tests/test_poolfees.py (no key, no network: every HTTP call is injected)."""
import json, os, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import poolfees as pf  # noqa: E402

NOW = 1_800_000_000.0                 # 2027-01-15 08:00 UTC
DAY = "2027-01-15"

# trimmed copies of real answers read on 10 Dec 2026
ORCA_SOL_USDC = {"address": "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE", "feeRate": 400, "protocolFeeRate": 1300, "adaptiveFeeEnabled": False, "adaptiveFee": None, "poolType": "whirlpool"}
ORCA_ADAPTIVE = {"address": "GTHKH8s82ZR8GTSFZ1dUu6wfdxhy59wpMShxzG5zjiPm", "feeRate": 1600, "adaptiveFeeEnabled": True, "adaptiveFee": {"currentRate": 94, "maxRate": 100000}}
RAY_AMM = {"type": "Standard", "id": "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2", "feeRate": 0.0025, "config": None}
RAY_CPMM = {"type": "Standard", "id": "cpmm1", "feeRate": 0.0125, "config": {"tradeFeeRate": 2500, "creatorFeeRate": 10000}}      # 0.25% trade + 1% creator fee, all paid by the trader
RAY_CLMM_DYN = {"type": "Concentrated", "id": "clmm1", "feeRate": 0.0001, "hasDynamicFee": True, "config": {"tradeFeeRate": 100}}
RAY_CLMM = {"type": "Concentrated", "id": "clmm2", "feeRate": 0.0004, "hasDynamicFee": False}
MET_DLMM = {"address": "BGm1tav58oGcsQJehL9WXBFXF7D27vZsKefj4xJKD5Y", "name": "SOL-USDC", "pool_config": {"bin_step": 10, "base_fee_pct": 0.1, "max_fee_pct": 0.0}, "dynamic_fee_pct": 0.0}


class Parsers(unittest.TestCase):
    def test_orca_fee_is_hundredths_of_a_basis_point(self):
        self.assertEqual(pf.parse_orca(ORCA_SOL_USDC), {"fee_pct": 0.04, "kind": "fixed"})      # SOL/USDC on Orca is 0.04%, not the assumed 0.25%
        self.assertEqual(pf.parse_orca(ORCA_ADAPTIVE), {"fee_pct": 0.16, "kind": "adaptive"})
        self.assertEqual(pf.parse_orca({"feeRate": 30000, "adaptiveFeeEnabled": False})["fee_pct"], 3.0)

    def test_raydium_fee_is_a_fraction_that_already_includes_the_creator_fee(self):
        self.assertEqual(pf.parse_raydium(RAY_AMM), {"fee_pct": 0.25, "kind": "fixed"})
        self.assertEqual(pf.parse_raydium(RAY_CPMM), {"fee_pct": 1.25, "kind": "fixed"})
        self.assertEqual(pf.parse_raydium(RAY_CLMM_DYN), {"fee_pct": 0.01, "kind": "adaptive"})
        self.assertEqual(pf.parse_raydium(RAY_CLMM), {"fee_pct": 0.04, "kind": "fixed"})

    def test_meteora_dlmm_is_always_a_base_fee(self):
        self.assertEqual(pf.parse_meteora(MET_DLMM), {"fee_pct": 0.1, "kind": "adaptive"})
        quiet = dict(MET_DLMM, dynamic_fee_pct=0.0)
        busy = dict(MET_DLMM, dynamic_fee_pct=0.0019)
        self.assertEqual(pf.parse_meteora(quiet)["kind"], pf.parse_meteora(busy)["kind"])      # the API cannot tell a quiet pool from one with the variable fee off

    def test_nonsense_is_never_a_fee(self):
        for bad in (None, {}, [], "x", {"feeRate": None}, {"feeRate": "abc"}, {"feeRate": -1}, {"feeRate": float("nan")}, {"feeRate": 1e9}):
            self.assertIsNone(pf.parse_orca(bad), bad)
        for bad in (None, {}, {"feeRate": -0.001}, {"feeRate": 0.5}, {"feeRate": "nan"}, {"feeRate": 10}):
            self.assertIsNone(pf.parse_raydium(bad), bad)
        for bad in (None, {}, {"pool_config": None}, {"pool_config": {"base_fee_pct": 12}}, {"pool_config": {"base_fee_pct": -1}}, {"pool_config": {"base_fee_pct": "?"}}):
            self.assertIsNone(pf.parse_meteora(bad), bad)
        self.assertEqual(pf.parse_orca({"feeRate": "400"})["fee_pct"], 0.04)                   # a numeric string is accepted
        self.assertEqual(pf.parse_orca({"feeRate": 0})["fee_pct"], 0.0)                         # a zero fee is a real answer


class Fake:
    """An HTTP stand-in: answers per host from tables, records every URL, can fail a host."""
    def __init__(self, orca=(), raydium=(), meteora=(), fail=()):
        self.orca, self.ray, self.met, self.fail, self.urls = {x["address"]: x for x in orca}, {x["id"]: x for x in raydium}, {x["address"]: x for x in meteora}, set(fail), []

    def __call__(self, url):
        self.urls.append(url)
        if url.startswith(pf.ORCA_URL):
            if "orca" in self.fail:
                raise OSError("timed out")
            ids = url.split("addresses=")[1].split("&")[0].split(",")
            return {"data": [self.orca[a] for a in ids if a in self.orca], "meta": {"next": None}}
        if url.startswith(pf.RAYDIUM_URL):
            if "raydium" in self.fail:
                raise OSError("HTTP 429")
            ids = url.split("ids=")[1].split(",")
            return {"id": "x", "success": True, "data": [self.ray.get(a) for a in ids]}      # Raydium answers null for an unknown id
        if url.startswith(pf.METEORA_URL):
            if "meteora" in self.fail:
                raise ValueError("bad json")
            from urllib.parse import unquote
            ids = [x.split("=")[1] for x in unquote(url.split("filter_by=")[1]).split(" || ")]
            return {"total": 0, "data": [self.met[a] for a in ids if a in self.met]}
        raise AssertionError("unexpected URL " + url)

    def calls(self, host):
        return [u for u in self.urls if u.startswith(host)]


def wanted(n_orca=2, n_ray=2, n_met=2):
    w = {}
    for i in range(n_orca):
        w["O%d" % i] = "orca"
    for i in range(n_ray):
        w["R%d" % i] = "raydium-clmm"
    for i in range(n_met):
        w["M%d" % i] = "meteora"
    w["P0"] = "pumpswap"
    w["H0"] = "humidifi"
    w["D0"] = "meteora-dlmm-pro"
    return w


def fake_for(n_orca=2, n_ray=2, n_met=2, **k):
    return Fake([dict(ORCA_SOL_USDC, address="O%d" % i) for i in range(n_orca)], [dict(RAY_CLMM, id="R%d" % i) for i in range(n_ray)],
                [dict(MET_DLMM, address="M%d" % i) for i in range(n_met)], **k)


class Fetching(unittest.TestCase):
    def run_it(self, fake, w=None, prior=None, **k):
        return pf.fetch_fees(w or wanted(), prior, NOW, fake, lambda s: None, log=lambda *a: None, **k)

    def test_reads_every_covered_pool_and_ignores_the_rest(self):
        fake = fake_for()
        fees, st = self.run_it(fake)
        self.assertEqual(sorted(fees), ["M0", "M1", "O0", "O1", "R0", "R1"])
        self.assertEqual(fees["O0"], {"fee_pct": 0.04, "fee_src": "from Orca's public API", "fee_kind": "fixed", "fee_at": DAY})
        self.assertEqual(fees["R0"]["fee_src"], "from Raydium's public API")
        self.assertEqual((fees["M0"]["fee_src"], fees["M0"]["fee_kind"]), ("from Meteora's public API", "adaptive"))
        self.assertEqual(st["calls"], 3)
        self.assertEqual({k: st[k]["found"] for k in ("orca", "raydium", "meteora")}, {"orca": 2, "raydium": 2, "meteora": 2})
        asked = " ".join(fake.urls)
        for not_asked in ("P0", "H0", "D0"):                               # PumpSwap, HumidiFi and Meteora DLMM Pro have no fee source here
            self.assertNotIn(not_asked, asked)

    def test_batches_stay_small_and_calls_are_capped(self):
        w = wanted(n_orca=65, n_ray=0, n_met=45)
        fake = fake_for(65, 0, 45)
        fees, st = self.run_it(fake, w)
        self.assertEqual(len(fake.calls(pf.ORCA_URL)), 3)                   # 30 + 30 + 5
        self.assertEqual(len(fake.calls(pf.METEORA_URL)), 3)                # 20 + 20 + 5
        self.assertEqual(st["calls"], 6)
        self.assertEqual(len(fees), 110)
        self.assertTrue(all(len(u) < 2200 for u in fake.urls), max(len(u) for u in fake.urls))
        capped_fake = fake_for(65, 0, 45)
        capped, st = self.run_it(capped_fake, w, max_calls=4)
        self.assertEqual(st["calls"], 4)
        self.assertEqual(len(capped_fake.urls), 4)                          # never one request over the cap
        self.assertEqual(st["meteora"]["error"], "call cap reached")
        self.assertLess(len(capped), 110)
        self.assertTrue(all(k.startswith(("O", "M")) for k in capped))

    def test_a_failure_ends_only_that_source_and_never_raises(self):
        for failing in ("orca", "raydium", "meteora"):
            fake = fake_for(fail=[failing])
            fees, st = self.run_it(fake)
            self.assertEqual(len(fees), 4, failing)
            self.assertTrue(st[failing]["error"], failing)
            self.assertEqual(st[failing]["found"], 0)
            self.assertEqual(len(fake.calls({"orca": pf.ORCA_URL, "raydium": pf.RAYDIUM_URL, "meteora": pf.METEORA_URL}[failing])), 1)
        everything = fake_for(fail=["orca", "raydium", "meteora"])
        fees, st = self.run_it(everything)
        self.assertEqual(fees, {})

    def test_one_failure_stops_further_requests_to_that_source(self):
        fake = fake_for(65, 0, 0, fail=["orca"])
        fees, st = self.run_it(fake, wanted(65, 0, 0))
        self.assertEqual(len(fake.calls(pf.ORCA_URL)), 1)                   # a 429 is not followed by two more requests

    def test_a_missing_pool_or_a_bad_figure_is_left_unknown(self):
        fake = Fake([ORCA_SOL_USDC | {"address": "O0"}, {"address": "O1", "feeRate": 5_000_000}], [], [])
        fees, st = self.run_it(fake, {"O0": "orca", "O1": "orca", "O2": "orca", "R0": "raydium"})
        self.assertEqual(sorted(fees), ["O0"])                              # O1 is absurd, O2 and R0 are unknown to their API
        self.assertEqual(st["orca"]["found"], 1)

    def test_an_unexpected_answer_shape_is_a_failure_not_a_crash(self):
        for body in ("nope", [], {"success": False}, {"data": "x"}, None):
            fees, st = pf.fetch_fees({"R0": "raydium", "M0": "meteora", "O0": "orca"}, None, NOW, lambda url, b=body: b, lambda s: None, log=lambda *a: None)
            self.assertEqual(fees, {}, body)

    def test_the_default_fetch_has_a_timeout(self):
        import outside
        seen = {}
        real = outside.http_get_json
        outside.http_get_json = lambda url, opener=None, timeout=20: seen.update(timeout=timeout) or {"data": []}
        try:
            pf.fetch_fees({"O0": "orca"}, None, NOW, None, lambda s: None, log=lambda *a: None)
        finally:
            outside.http_get_json = real
        self.assertEqual(seen["timeout"], pf.FEE_TIMEOUT_S)
        self.assertLessEqual(pf.FEE_TIMEOUT_S, 20)


class Reuse(unittest.TestCase):
    def prior(self, at=DAY, src="from Orca's public API", kind="fixed", pct=0.04):
        return {"O0": {"fee_pct": pct, "fee_src": src, "fee_kind": kind, "fee_at": at}}

    def test_a_fresh_fee_in_the_snapshot_is_not_asked_for_again(self):
        fake = fake_for(1, 0, 0)
        fees, st = pf.fetch_fees({"O0": "orca"}, self.prior("2027-01-10"), NOW, fake, lambda s: None, log=lambda *a: None)
        self.assertEqual(fake.urls, [])
        self.assertEqual((fees["O0"]["fee_pct"], st["orca"]["cached"], st["calls"]), (0.04, 1, 0))

    def test_an_old_fee_is_asked_for_again(self):
        fake = fake_for(1, 0, 0)
        fees, st = pf.fetch_fees({"O0": "orca"}, self.prior("2027-01-01", pct=9.0 / 100), NOW, fake, lambda s: None, log=lambda *a: None)
        self.assertEqual(len(fake.urls), 1)
        self.assertEqual((fees["O0"]["fee_pct"], fees["O0"]["fee_at"]), (0.04, DAY))

    def test_a_stale_fee_beats_the_assumption_when_the_call_fails(self):
        fees, st = pf.fetch_fees({"O0": "orca"}, self.prior("2026-12-30", kind="adaptive"), NOW, fake_for(1, 0, 0, fail=["orca"]), lambda s: None, log=lambda *a: None)
        self.assertEqual((fees["O0"]["fee_pct"], fees["O0"]["fee_kind"], st["orca"]["stale"]), (0.04, "adaptive", 1))
        too_old, st = pf.fetch_fees({"O0": "orca"}, self.prior("2026-10-01"), NOW, fake_for(1, 0, 0, fail=["orca"]), lambda s: None, log=lambda *a: None)
        self.assertEqual(too_old, {})

    def test_only_fees_read_from_an_api_are_reused(self):
        for src in ("assumed 0.25%", "from the pool's name", "", None):
            self.assertFalse(pf.reusable({"fee_pct": 0.3, "fee_src": src, "fee_at": DAY}, NOW, pf.FEE_TTL_S), src)
        self.assertTrue(pf.reusable({"fee_pct": 0.3, "fee_src": "from Raydium's public API", "fee_at": DAY}, NOW, pf.FEE_TTL_S))
        for bad in ({"fee_pct": 0.3, "fee_src": "from Raydium's public API"}, {"fee_pct": "x", "fee_src": "from Raydium's public API", "fee_at": DAY},
                    {"fee_pct": 0.3, "fee_src": "from Raydium's public API", "fee_at": "yesterday"}, {"fee_pct": 50, "fee_src": "from Raydium's public API", "fee_at": DAY},
                    {"fee_pct": 0.3, "fee_src": "from Raydium's public API", "fee_at": "2027-02-01"}, None, 5):
            self.assertFalse(pf.reusable(bad, NOW, pf.FEE_TTL_S), bad)


class Constants(unittest.TestCase):
    def test_limits_are_the_documented_ones(self):
        self.assertEqual((pf.FEE_MAX_CALLS, pf.FEE_TIMEOUT_S, pf.FEE_TTL_S, pf.BATCH), (12, 15, 7 * 86400, {"orca": 30, "raydium": 50, "meteora": 20}))
        self.assertEqual(sorted(set(pf.DEX_SOURCE.values())), ["meteora", "orca", "raydium"])
        self.assertNotIn("meteora-dlmm-pro", pf.DEX_SOURCE)
        self.assertNotIn("meteora-damm-v2", pf.DEX_SOURCE)

    def test_endpoints_are_the_public_keyless_ones(self):
        for u in (pf.ORCA_URL, pf.RAYDIUM_URL, pf.METEORA_URL):
            self.assertTrue(u.startswith("https://"))
        self.assertEqual(pf.ORCA_URL, "https://api.orca.so/v2/solana/pools")
        self.assertEqual(pf.RAYDIUM_URL, "https://api-v3.raydium.io/pools/info/ids")
        self.assertEqual(pf.METEORA_URL, "https://dlmm.datapi.meteora.ag/pools")
        src = open(os.path.join(ROOT, "poolfees.py")).read().lower()
        for secret in ("api-key", "apikey", "authorization", "bearer", "x-cg-"):
            self.assertNotIn(secret, src)


class PairsOnByDefault(unittest.TestCase):
    def test_the_daily_run_builds_the_pairs_tab_unless_turned_off(self):
        import pvp
        mk = open(os.path.join(ROOT, "Makefile")).read()
        live = [l for l in mk.splitlines() if l.startswith("\t") and "--live" in l and "$(PVP_FLAGS)" in l]
        self.assertEqual(len(live), 1)
        self.assertNotIn("--pairs", live[0])                      # the recipe adds nothing: pvp.py's own default decides
        src = open(os.path.join(ROOT, "pvp.py")).read()
        self.assertIn('ap.add_argument("--pairs", action=argparse.BooleanOptionalAction, default=True', src)   # ON by default, --no-pairs turns it off


class PairsFailureKeepsTheDailyPage(unittest.TestCase):
    def test_an_exception_in_the_pairs_run_is_caught_and_the_last_snapshot_is_carried_forward(self):
        src = open(os.path.join(ROOT, "pvp.py")).read()
        i = src.index("pairs_data = pairs_mod.run(")
        self.assertIn("try:\n            pairs_data = pairs_mod.run(", src)
        tail = src[i:i + 1500]
        self.assertIn("the last pairs snapshot is carried forward", tail)
        # the carry-forward of the previous docs/pairs.json follows
        self.assertIn("if modename == \"live\" and pairs_data is None and pairs_store:", src)


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
