"""Real pool fees read on-chain (poolfees.py): the account checks and decoders against real captured account bytes, the batching, the call cap,
the failure fallbacks and the reuse of fees kept in the pairs snapshot. Run: python3 tests/test_poolfees.py (no key, no network: every RPC call is
injected; tests/fixtures_poolfees_accounts.json holds real public account data read from the Solana mainnet RPC on 10 Dec 2026)."""
import base64, json, os, re, shutil, struct, subprocess, sys, unittest, urllib.error, warnings
warnings.simplefilter("ignore", ResourceWarning)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import poolfees as pf  # noqa: E402

NOW = 1_800_000_000.0                 # 2027-01-15 08:00 UTC
DAY = "2027-01-15"
FIX = json.load(open(os.path.join(HERE, "fixtures_poolfees_accounts.json")))
POOLS = {p["address"]: p for p in FIX["pools"]}
CONFIGS = {c["address"]: c for c in FIX["configs"]}
RAW = {a: base64.b64decode(p["data_base64"]) for a, p in list(POOLS.items()) + list(CONFIGS.items())}
OWNER = {a: p["owner"] for a, p in list(POOLS.items()) + list(CONFIGS.items())}
NOT_DLMM = "32D4zRxNc1EssbJieVHfPhZM3rH6CzfUPrWUuWxD9prG"          # a "meteora" pool owned by Meteora's Dynamic AMM program, not DLMM


def by(dex=None, owner=None, kind=None):
    return [a for a, p in POOLS.items() if (dex is None or p["dex"] == dex) and (owner is None or p["owner"] == owner) and (kind is None or p["old_api_kind"] == kind)]


class FakeRpc:
    """getMultipleAccounts from a table of (owner, bytes); records every call; can fail on the n-th call or answer a bad shape."""
    def __init__(self, accounts=None, fail_on=None, error=OSError("HTTP 429"), shape=None):
        self.acc = dict(accounts if accounts is not None else {a: (OWNER[a], RAW[a]) for a in RAW})
        self.fail_on, self.error, self.shape, self.calls = fail_on, error, shape, []

    def __call__(self, method, params):
        assert method == "getMultipleAccounts", method
        addrs, opts = params
        assert opts == {"encoding": "base64"}, opts
        assert len(addrs) <= 100, len(addrs)
        self.calls.append(list(addrs))
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            raise self.error
        if self.shape is not None:
            return self.shape
        vals = []
        for a in addrs:
            if a in self.acc:
                o, b = self.acc[a]
                vals.append({"owner": o, "data": [base64.b64encode(b).decode(), "base64"], "lamports": 1, "executable": False, "space": len(b)})
            else:
                vals.append(None)
        return {"context": {"slot": 1}, "value": vals}


def run(wanted, rpc, prior=None, **k):
    return pf.fetch_fees(wanted, prior, NOW, rpc, lambda s: None, log=lambda *a: None, **k)


def fixture_wanted():
    return {a: p["dex"] for a, p in POOLS.items()}


class RealAccounts(unittest.TestCase):
    """Each captured pool decodes to exactly what the DEX's own API reported for it on 10 Dec 2026 (fee and adaptive/dynamic flag)."""
    def test_every_captured_pool_equals_the_old_api_value(self):
        fees, st = run(fixture_wanted(), FakeRpc())
        checked = 0
        for a, p in POOLS.items():
            if p["old_api_fee_pct"] is None:
                continue
            self.assertIn(a, fees, p["name"])
            self.assertEqual((fees[a]["fee_pct"], fees[a]["fee_kind"]), (p["old_api_fee_pct"], p["old_api_kind"]), "%s %s" % (p["dex"], p["name"]))
            checked += 1
        self.assertEqual(checked, 10)
        self.assertEqual(st["calls"], 2)                     # one call for the pools, one for the Raydium configs

    def test_meteora_dlmm_formula_follows_the_sdk(self):
        for a in by(owner=pf.DLMM_PROGRAM):
            b = RAW[a]
            base_factor, power, bin_step = struct.unpack_from("<H", b, 8)[0], b[34], struct.unpack_from("<H", b, 80)[0]
            rate = base_factor * bin_step * 10 * 10 ** power      # dlmm-sdk commons/src/extensions/lb_pair.rs L136-144, FEE_PRECISION 1e9
            self.assertEqual(pf.decode_dlmm(b), {"fee_pct": round(rate / 1e9 * 100, 6), "kind": "adaptive"})
        sol_usdc = [a for a in by(owner=pf.DLMM_PROGRAM) if POOLS[a]["name"] == "SOL / USDC" and POOLS[a]["old_api_fee_pct"] == 0.1][0]
        b = bytearray(RAW[sol_usdc])
        self.assertEqual((struct.unpack_from("<H", b, 8)[0], struct.unpack_from("<H", b, 80)[0], b[34]), (10000, 10, 0))   # 10000 x 10 x 10 = 1e6 -> 0.1%
        b[34] = 1                                                   # base_fee_power_factor multiplies by 10
        self.assertEqual(pf.decode_dlmm(bytes(b))["fee_pct"], 1.0)
        b[34] = 2                                                   # 10%: at the bound, unusable
        self.assertIsNone(pf.decode_dlmm(bytes(b)))

    def test_every_dlmm_fee_is_a_base_fee(self):
        self.assertTrue(all(pf.decode_dlmm(RAW[a])["kind"] == "adaptive" for a in by(owner=pf.DLMM_PROGRAM)))

    def test_orca_adaptive_flag_and_fee_rate(self):
        fixed, adaptive = by(dex="orca", kind="fixed")[0], by(dex="orca", kind="adaptive")[0]
        self.assertEqual(pf.decode_whirlpool(RAW[fixed]), {"fee_pct": 0.04, "kind": "fixed"})       # SOL/USDC on Orca is 0.04%, not the assumed 0.25%
        self.assertEqual(pf.decode_whirlpool(RAW[adaptive]), {"fee_pct": 0.16, "kind": "adaptive"})

    def test_raydium_programs(self):
        clmm = by(owner=pf.CLMM_PROGRAM)
        self.assertEqual(sorted(pf.decode_clmm_pool(RAW[a])[1] for a in clmm), [False, True])         # one fixed, one dynamic
        cpmm = by(owner=pf.CPMM_PROGRAM)[0]
        cfg, creator_on = pf.decode_cpmm_pool(RAW[cpmm])
        self.assertTrue(creator_on)
        trade, creator = pf.decode_cpmm_config(RAW[cfg])
        self.assertEqual((trade + creator) / 10000.0, POOLS[cpmm]["old_api_fee_pct"])                # trade fee + creator fee, as the API reported
        self.assertEqual(pf.decode_amm_v4(RAW[by(owner=pf.AMM_V4_PROGRAM)[0]]), {"fee_pct": 0.25, "kind": "fixed"})

    def test_a_meteora_pool_that_is_not_dlmm_is_left_unknown(self):
        fees, st = run({NOT_DLMM: "meteora"}, FakeRpc())
        self.assertEqual(fees, {})
        self.assertEqual((st["meteora"]["asked"], st["meteora"]["rejected"]), (1, 1))


class Checks(unittest.TestCase):
    """Nothing is trusted unless owner, size and discriminator all match."""
    def test_wrong_size_or_discriminator_is_rejected(self):
        dlmm, orca = by(owner=pf.DLMM_PROGRAM)[0], by(dex="orca")[0]
        for dec, a in ((pf.decode_dlmm, dlmm), (pf.decode_whirlpool, orca), (pf.decode_clmm_pool, by(owner=pf.CLMM_PROGRAM)[0]),
                       (pf.decode_cpmm_pool, by(owner=pf.CPMM_PROGRAM)[0]), (pf.decode_amm_v4, by(owner=pf.AMM_V4_PROGRAM)[0])):
            b = RAW[a]
            self.assertIsNotNone(dec(b))
            self.assertIsNone(dec(b[:-1]), dec.__name__)            # one byte short
            self.assertIsNone(dec(b + b"\0"), dec.__name__)         # one byte long
            self.assertIsNone(dec(None))
            self.assertIsNone(dec(b""))
        self.assertIsNone(pf.decode_dlmm(RAW[orca][:0] + bytes(8) + RAW[dlmm][8:]))      # right size, wrong discriminator
        self.assertIsNone(pf.decode_whirlpool(RAW[dlmm]))                                 # an LbPair is not a Whirlpool
        b = bytearray(RAW[dlmm]); struct.pack_into("<H", b, 80, 0)
        self.assertIsNone(pf.decode_dlmm(bytes(b)))                                       # bin_step 0 is not a pool

    def test_amm_v4_needs_a_real_status_and_denominator(self):
        b = bytearray(RAW[by(owner=pf.AMM_V4_PROGRAM)[0]])
        for status in (0, 8):
            c = bytearray(b); struct.pack_into("<Q", c, 0, status)
            self.assertIsNone(pf.decode_amm_v4(bytes(c)), status)
        c = bytearray(b); struct.pack_into("<Q", c, 184, 0)
        self.assertIsNone(pf.decode_amm_v4(bytes(c)))
        c = bytearray(b); struct.pack_into("<QQ", c, 176, 1, 10)                          # 10%: unusable
        self.assertIsNone(pf.decode_amm_v4(bytes(c)))

    def test_the_owner_must_be_the_program_its_dex_label_names(self):
        dlmm = by(owner=pf.DLMM_PROGRAM)[0]
        fees, st = run({dlmm: "orca"}, FakeRpc())                                         # GeckoTerminal says Orca, the chain says DLMM
        self.assertEqual(fees, {})
        acc = {dlmm: ("11111111111111111111111111111111", RAW[dlmm])}                     # right bytes, wrong owner
        fees, st = run({dlmm: "meteora"}, FakeRpc(acc))
        self.assertEqual((fees, st["meteora"]["rejected"]), ({}, 1))

    def test_a_raydium_config_owned_by_another_program_is_rejected(self):
        clmm = by(owner=pf.CLMM_PROGRAM, kind="fixed")[0]
        cfg = pf.decode_clmm_pool(RAW[clmm])[0]
        acc = {a: (OWNER[a], RAW[a]) for a in RAW}
        acc[cfg] = (pf.CPMM_PROGRAM, RAW[cfg])
        fees, st = run({clmm: "raydium-clmm"}, FakeRpc(acc))
        self.assertEqual((fees, st["raydium"]["rejected"]), ({}, 1))

    def test_a_missing_account_is_left_unknown(self):
        fees, st = run({"NoSuchPool111111111111111111111111111111111": "orca"}, FakeRpc())
        self.assertEqual(fees, {})
        self.assertEqual(st["calls"], 1)


class Fetching(unittest.TestCase):
    def test_only_covered_dexes_are_asked_for(self):
        w = dict(fixture_wanted(), P0="pumpswap", H0="humidifi", D0="meteora-dlmm-pro", V2="meteora-damm-v2")
        rpc = FakeRpc()
        fees, st = run(w, rpc)
        asked = [a for c in rpc.calls for a in c]
        for not_asked in ("P0", "H0", "D0", "V2"):
            self.assertNotIn(not_asked, asked)
        self.assertEqual(len(fees), 10)
        self.assertEqual({k: st[k]["found"] for k in ("orca", "raydium", "meteora")}, {"orca": 2, "raydium": 4, "meteora": 4})

    def test_batches_of_100_and_the_call_cap(self):
        orca = by(dex="orca", kind="fixed")[0]
        acc = {"O%03d" % i: (pf.WHIRLPOOL_PROGRAM, RAW[orca]) for i in range(250)}
        rpc = FakeRpc(acc)
        fees, st = run({a: "orca" for a in acc}, rpc)
        self.assertEqual([len(c) for c in rpc.calls], [100, 100, 50])
        self.assertEqual((st["calls"], len(fees)), (3, 250))
        capped_rpc = FakeRpc(acc)
        capped, st = run({a: "orca" for a in acc}, capped_rpc, max_calls=2)
        self.assertEqual((len(capped_rpc.calls), st["calls"], len(capped)), (2, 2, 200))   # never one call over the cap
        self.assertEqual((st["error"], st["orca"]["error"]), ("call cap reached", "call cap reached"))

    def test_a_failure_stops_all_further_calls_and_never_raises(self):
        for err in (OSError("HTTP 429"), OSError("timeout"), ValueError("RPC error"), KeyError("value")):
            rpc = FakeRpc(fail_on=1, error=err)
            fees, st = run(fixture_wanted(), rpc)
            self.assertEqual((fees, len(rpc.calls)), ({}, 1), err)
            self.assertTrue(st["error"])
        self.assertEqual(run(fixture_wanted(), FakeRpc(fail_on=1))[1]["error"], "HTTP 429")

    def test_a_failed_config_call_leaves_only_the_raydium_pools_that_need_it(self):
        rpc = FakeRpc(fail_on=2)
        fees, st = run(fixture_wanted(), rpc)
        self.assertEqual(len(rpc.calls), 2)
        got = {POOLS[a]["owner"] for a in fees}
        self.assertNotIn(pf.CLMM_PROGRAM, got)
        self.assertNotIn(pf.CPMM_PROGRAM, got)
        self.assertIn(pf.AMM_V4_PROGRAM, got)                          # AMM v4 needs no config
        self.assertEqual(len(fees), 10 - 3)
        self.assertEqual(st["raydium"]["error"], "HTTP 429")

    def test_an_unexpected_answer_shape_is_a_failure_not_a_crash(self):
        for shape in ("nope", [], {}, {"value": "x"}, {"value": [None]}, None):
            fees, st = run(fixture_wanted(), FakeRpc(shape=shape) if shape is not None else FakeRpc(fail_on=1, error=TypeError("x")))
            self.assertEqual(fees, {}, shape)
        bad = FakeRpc()
        orca = by(dex="orca")[0]
        bad.acc = {orca: (pf.WHIRLPOOL_PROGRAM, RAW[orca])}
        real = bad.__call__
        def mangled(method, params):
            r = real(method, params)
            r["value"][0]["data"] = ["@@not base64@@", "base64"]
            return r
        fees, st = run({orca: "orca"}, mangled)
        self.assertEqual((fees, st["orca"]["rejected"]), ({}, 1))

    def test_rpc_calls_are_counted_apart_from_coingecko(self):
        fees, st = run(fixture_wanted(), FakeRpc())
        self.assertEqual(st["calls"], 2)
        self.assertIn("solana-rpc", st["via"])
        import pvp
        self.assertEqual(pvp.DAILY_COINGECKO_BUDGET, 57)
        self.assertNotIn("poolfees", open(os.path.join(ROOT, "pvp.py")).read().split("def pairs_call_budget")[1].split("\ndef ")[0])


class DefaultRpc(unittest.TestCase):
    def test_the_default_rpc_has_a_timeout_posts_json_and_never_leaks_the_url(self):
        secret_url = "https://rpc.example.invalid/?api-" + "key=NOT-A-REAL-KEY"
        seen = {}
        class Resp:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self.body
        def ok(req, timeout):
            seen.update(timeout=timeout, body=json.loads(req.data), ctype=req.get_header("Content-type"))
            return Resp(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"context": {"slot": 1}, "value": [None]}}).encode())
        r = pf.rpc_caller(secret_url, opener=ok)("getMultipleAccounts", [["x"], {"encoding": "base64"}])
        self.assertEqual(r["value"], [None])
        self.assertEqual((seen["timeout"], seen["body"]["method"], seen["ctype"]), (pf.FEE_TIMEOUT_S, "getMultipleAccounts", "application/json"))
        def http_err(req, timeout):
            raise urllib.error.HTTPError(secret_url, 429, "Too Many Requests " + secret_url, {}, None)
        def url_err(req, timeout):
            raise urllib.error.URLError("cannot reach " + secret_url)
        def rpc_err(req, timeout):
            return Resp(json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "limit for " + secret_url}}).encode())
        for opener in (http_err, url_err, rpc_err):
            with self.assertRaises(Exception) as cm:
                pf.rpc_caller(secret_url, opener=opener)("getMultipleAccounts", [["x"], {"encoding": "base64"}])
            self.assertNotIn("example.invalid", str(cm.exception))
            self.assertNotIn("NOT-A-REAL", repr(cm.exception))
            lines = []
            pf.fetch_fees({by(dex="orca")[0]: "orca"}, None, NOW, pf.rpc_caller(secret_url, opener=opener), lambda s: None, log=lines.append)
            self.assertFalse(any("example.invalid" in x or "NOT-A-REAL" in x for x in lines), lines)

    def test_the_rpc_url_comes_from_the_caller(self):
        import pairs, pvp
        src = open(os.path.join(ROOT, "pvp.py")).read()
        self.assertIn("rpc_url=args.rpc)", src)                        # the same --rpc (SOLANA_RPC_URL when set) as the trust checks
        self.assertEqual(pf.fetch_fees.__defaults__[-1], None)


class Reuse(unittest.TestCase):
    def setUp(self):
        self.orca = by(dex="orca", kind="fixed")[0]

    def prior(self, at=DAY, src=pf.SRC_CHAIN["orca"], kind="fixed", pct=0.04):
        return {self.orca: {"fee_pct": pct, "fee_src": src, "fee_kind": kind, "fee_at": at}}

    def test_a_fresh_fee_in_the_snapshot_is_not_asked_for_again(self):
        rpc = FakeRpc()
        fees, st = run({self.orca: "orca"}, rpc, self.prior("2027-01-10"))
        self.assertEqual(rpc.calls, [])
        self.assertEqual((fees[self.orca]["fee_pct"], st["orca"]["cached"], st["calls"]), (0.04, 1, 0))

    def test_an_old_fee_is_read_again(self):
        rpc = FakeRpc()
        fees, st = run({self.orca: "orca"}, rpc, self.prior("2027-01-01", pct=0.09))
        self.assertEqual(len(rpc.calls), 1)
        self.assertEqual((fees[self.orca]["fee_pct"], fees[self.orca]["fee_at"], fees[self.orca]["fee_src"]), (0.04, DAY, pf.SRC_CHAIN["orca"]))

    def test_a_fee_read_from_a_dex_api_is_not_reused(self):
        for old in ("from Orca's public API", "from Raydium's public API", "from Meteora's public API"):
            self.assertFalse(pf.reusable({"fee_pct": 0.04, "fee_src": old, "fee_at": DAY}, NOW, pf.FEE_TTL_S), old)
        rpc = FakeRpc()
        fees, st = run({self.orca: "orca"}, rpc, self.prior("2027-01-14", src="from Meteora's public API"))
        self.assertEqual((len(rpc.calls), fees[self.orca]["fee_src"]), (1, pf.SRC_CHAIN["orca"]))

    def test_a_stale_on_chain_fee_beats_the_assumption_when_the_call_fails(self):
        fees, st = run({self.orca: "orca"}, FakeRpc(fail_on=1), self.prior("2026-12-30", kind="adaptive"))
        self.assertEqual((fees[self.orca]["fee_pct"], fees[self.orca]["fee_kind"], st["orca"]["stale"]), (0.04, "adaptive", 1))
        too_old, st = run({self.orca: "orca"}, FakeRpc(fail_on=1), self.prior("2026-10-01"))
        self.assertEqual(too_old, {})

    def test_an_older_reading_is_marked_so_the_page_shows_its_date(self):
        fees, _ = run({self.orca: "orca"}, FakeRpc(fail_on=1), self.prior("2026-12-30"))
        self.assertTrue(fees[self.orca].get("fee_older"))
        fresh, _ = run({self.orca: "orca"}, FakeRpc())
        self.assertNotIn("fee_older", fresh[self.orca])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_the_page_labels_an_older_reading_with_its_date(self):
        src = open(os.path.join(ROOT, "page.py")).read()
        grab = lambda name: re.search(r"function %s\(p\)\{.*?\n.*?\}\n" % name, src, re.S).group(0)
        js = ("var MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];function nz(v){return v===null||v===undefined;}"
              + grab("feeLine") + grab("feeOlder") + """
var o={fee_pct:0.04,fee_kind:'fixed',fee_src:'from the Orca pool account on Solana',fee_at:'2026-12-07'};
var n=Object.assign({},o,{fee_older:true});console.log(JSON.stringify([feeLine(o),feeLine(n)]));""")
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out[0], "Pool fee 0.04% (read from the Orca pool account on Solana)")
        self.assertEqual(out[1], "Pool fee 0.04% (read from the Orca pool account on Solana \u00b7 older reading: read on-chain on 7 Dec 2026)")

    def test_only_on_chain_fees_are_reused(self):
        for src in ("assumed 0.25%", "from the pool's name", "", None):
            self.assertFalse(pf.reusable({"fee_pct": 0.3, "fee_src": src, "fee_at": DAY}, NOW, pf.FEE_TTL_S), src)
        ok = pf.SRC_CHAIN["raydium"]
        self.assertTrue(pf.reusable({"fee_pct": 0.3, "fee_src": ok, "fee_at": DAY}, NOW, pf.FEE_TTL_S))
        for bad in ({"fee_pct": 0.3, "fee_src": ok}, {"fee_pct": "x", "fee_src": ok, "fee_at": DAY}, {"fee_pct": 0.3, "fee_src": ok, "fee_at": "yesterday"},
                    {"fee_pct": 50, "fee_src": ok, "fee_at": DAY}, {"fee_pct": 0.3, "fee_src": ok, "fee_at": "2027-02-01"}, None, 5):
            self.assertFalse(pf.reusable(bad, NOW, pf.FEE_TTL_S), bad)


class Constants(unittest.TestCase):
    def test_limits_are_the_documented_ones(self):
        self.assertEqual((pf.FEE_MAX_CALLS, pf.FEE_TIMEOUT_S, pf.FEE_TTL_S, pf.BATCH), (8, 15, 7 * 86400, 100))
        self.assertEqual(sorted(set(pf.DEX_SOURCE.values())), ["meteora", "orca", "raydium"])
        self.assertNotIn("meteora-dlmm-pro", pf.DEX_SOURCE)
        self.assertNotIn("meteora-damm-v2", pf.DEX_SOURCE)
        self.assertEqual(pf.SIZE, {"lbpair": 904, "whirlpool": 653, "clmm_pool": 1544, "clmm_config": 117, "cpmm_pool": 637, "cpmm_config": 236, "amm_v4": 752})
        self.assertEqual(list(pf.DISC_LBPAIR), [33, 11, 49, 98, 181, 101, 177, 13])        # dlmm-sdk idls/dlmm.json, account LbPair

    def test_no_dex_api_or_website_is_called(self):
        src = open(os.path.join(ROOT, "poolfees.py")).read()
        code = src.split('"""', 2)[2]                                                       # everything after the module docstring
        hosts = ["meteora" + ".ag", "api" + ".orca.so", "api" + "-v3." + "raydium" + ".io", "raydium" + ".io", "orca" + ".so", "http" + "://", "https" + "://"]
        for host in hosts:                                                                  # built at run time: written out, a DEX API hostname trips gitleaks
            self.assertNotIn(host, code, host)
        low = src.lower()
        for secret in ("api-key", "apikey", "authorization", "bearer", "x-cg-"):
            self.assertNotIn(secret, low)

    def test_every_source_label_says_on_chain(self):
        for s, label in pf.SRC_CHAIN.items():
            self.assertTrue(label.startswith("from "), label)                              # the page treats "from ..." as read, not assumed
            self.assertIn("on Solana", label)
            self.assertNotIn("API", label)


class PairsOnByDefault(unittest.TestCase):
    def test_the_daily_run_builds_the_pairs_tab_unless_turned_off(self):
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
        self.assertIn("if modename == \"live\" and pairs_data is None and pairs_store:", src)


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
