"""Main pool by real liquidity (mainpool.py): the selection rule, the fake-API integration, and what it does to the trust score.
Run: python3 tests/test_mainpool.py (no key, no network). Fixtures are real pool lists captured 9 Dec 2026 (tests/mainpool_fixtures.json)."""
import copy, json, os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mainpool as mp  # noqa: E402
import pvp  # noqa: E402
import trustmeter  # noqa: E402

with open(os.path.join(HERE, "mainpool_fixtures.json")) as f:
    FX = json.load(f)["tokens"]
SOL, USDC, USDT = mp.SOL, mp.USDC, mp.USDT
MINT = {"SOL": SOL, "USDC": USDC, "USDT": USDT, "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "8dusxw": "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv",
        "6FUsoD": "6FUsoDDeG9gUY5taoYoMdhU8hDR2BdDS6oy5GogAuJjD", "MONERO2HeA": "2HeAfXbSTiEhbW4ENtScdwYonXzf1CMt3NJQv4ZVtUg7"}


def run(name, cands=True):
    d = FX[name]
    by = {p["address"]: p for p in d["pools"]}
    cur = by[d["current_top"]]
    others = [p for a, p in by.items() if a != d["current_top"]] if cands else None
    return mp.select_main_pool(MINT[name], cur, others)


def view(addr, tvl, own, other, other_mint, name="x", dex="clmm"):
    return dict(address=addr, tvl=tvl, own=own, other=other, other_mint=other_mint, name=name, dex=dex, created=None, has_composition=True)


def pool_obj(v, token):
    """A CoinGecko-shaped pool object (as returned by pools/multi?include_composition=true) for a view."""
    mid = lambda m: {"data": {"id": "solana_" + m, "type": "token"}}
    return {"id": "solana_" + v["address"], "type": "pool",
            "attributes": {"address": v["address"], "name": v["name"], "reserve_in_usd": str(v["tvl"]),
                           "base_token_liquidity_usd": str(v["own"]), "quote_token_liquidity_usd": str(v["other"]),
                           "pool_created_at": v.get("created") or "2026-01-01T00:00:00Z"},
            "relationships": {"base_token": mid(token), "quote_token": mid(v["other_mint"]),
                              "dex": {"data": {"id": v["dex"], "type": "dex"}}}}


def token_obj(addr, symbol, top_id, fdv=1e9, reserve=1e6):
    return {"id": "solana_" + addr, "type": "token",
            "attributes": {"address": addr, "symbol": symbol, "name": symbol, "fdv_usd": str(fdv), "price_usd": "1",
                           "total_reserve_in_usd": str(reserve), "volume_usd": {"h24": "1000"}},
            "relationships": {"top_pools": {"data": [{"id": top_id, "type": "pool"}]}}}


class FakeApi:
    """Answers the three main-pool endpoints from a pool list; counts calls like LiveApi does."""
    def __init__(self, by_token, fail=None, max_calls=40, calls_used=0):
        self.by_token, self.fail, self.max_calls, self.calls_this_run, self.paths = by_token, fail, max_calls, calls_used, []

    def get(self, path, params=None):
        if self.calls_this_run >= self.max_calls:
            raise pvp.PvpError("Stopped: this run reached its call limit")
        self.calls_this_run += 1
        self.paths.append((path, dict(params or {})))
        if self.fail:
            raise self.fail
        if "/pools/multi/" in path:
            addrs = path.rsplit("/", 1)[1].split(",")
            allp = {p["attributes"]["address"]: p for objs in self.by_token.values() for p in objs}
            return {"data": [allp[a] for a in addrs if a in allp]}
        tok = path.split("/tokens/")[1].split("/")[0]
        return {"data": [{"attributes": {"address": p["attributes"]["address"]}} for p in self.by_token.get(tok, [])]}


def cohort(names):
    """tokens/pools dicts as fetch_token_batches returns them (one top pool per token) plus the fake API's pool lists."""
    tokens, pools, by_token = {}, {}, {}
    for n in names:
        d = FX[n]
        tok = MINT[n]
        objs = [pool_obj(p, tok) for p in d["pools"]]
        by_token[tok] = objs
        top = next(o for o in objs if o["attributes"]["address"] == d["current_top"])
        pools[top["id"]] = copy.deepcopy(top)
        tokens[tok] = token_obj(tok, n[:6], top["id"])
    return tokens, pools, by_token


class Selection(unittest.TestCase):
    def test_sol_overrides_fake_monero_pool(self):
        v, src, info = run("SOL")
        self.assertEqual(src, "real_liquidity")
        self.assertTrue(v["address"].startswith("Czfq3x") and v["dex"] == "orca")

    def test_usdc_overrides_fake_stellar_pool(self):
        v, src, _ = run("USDC")
        self.assertEqual(src, "real_liquidity")
        self.assertTrue(v["address"].startswith("Czfq3x"))

    def test_fallback_when_lookup_fails_keeps_coingecko_pool(self):
        for n in ("SOL", "USDC"):
            v, src, _ = run(n, cands=False)
            self.assertEqual(src, "lookup_failed")
            self.assertEqual(v["address"], FX[n]["current_top"])

    def test_healthy_tokens_are_never_touched(self):
        for n in ("USDT", "JUP", "BONK"):
            v, src, _ = run(n)
            self.assertEqual(src, "coingecko_top")
            self.assertEqual(v["address"], FX[n]["current_top"])

    def test_monero_single_pool_unchanged(self):
        v, src, _ = run("MONERO2HeA")
        self.assertEqual((src, v["address"]), ("coingecko_top", FX["MONERO2HeA"]["current_top"]))

    def test_lookalikes_never_gain_a_clean_pool(self):
        for n in ("8dusxw", "6FUsoD"):
            v, src, _ = run(n)
            self.assertNotEqual(src, "real_liquidity", n)
            self.assertEqual(v["address"], FX[n]["current_top"])

    def test_dust_winner_rejected(self):
        cur = view("C", 1e9, 10, 1e9, "X")
        dust = view("D", 5000, 2000, 3000, USDC, "y", "orca")
        self.assertEqual(mp.select_main_pool(SOL, cur, [dust])[0]["address"], "C")

    def test_override_needs_2x_margin(self):
        cur = view("C", 1e9, 60000, 1e9, "X")
        near = view("N", 200000, 90000, 110000, USDC, "y", "orca")      # 200k real vs 60k -> wins
        close = view("M", 200000, 100000, 100000, "X", "z", "orca")     # 100k real vs 120k needed -> no
        self.assertEqual(mp.select_main_pool(SOL, cur, [close])[0]["address"], "C")
        self.assertEqual(mp.select_main_pool(SOL, cur, [near])[0]["address"], "N")

    def test_fake_winner_that_is_itself_suspect_rejected(self):
        cur = view("C", 1e9, 10, 1e9, "X")
        fake = view("F", 1e10, 10, 1e10, "Y")
        self.assertEqual(mp.select_main_pool(SOL, cur, [fake])[0]["address"], "C")

    def test_a_pool_cannot_vouch_for_its_own_worthless_token(self):
        cur = view("C", 1e9, 10, 1e9, "X")
        liar = view("L", 9e8, 8.9e8, 1.0, USDC)          # shows $890M of its own token (not core), $1 of USDC
        tok = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv"
        self.assertEqual(mp.select_main_pool(tok, cur, [liar])[0]["address"], "C")

    def test_split_liquidity_is_reported_and_core_tokens_ignore_it(self):
        cur = view("C", 1e9, 10, 1e9, "X")
        many = [view("P%d" % i, 100000, 50000, 50000, USDC, "s", "orca") for i in range(10)]
        v, src, info = mp.select_main_pool(SOL, cur, many)
        self.assertTrue(info["fragmented"] and info["winner_share"] < mp.FRAGMENTED_BELOW)
        self.assertEqual(src, "real_liquidity")           # core token: still overridden, the real pools are real

    def test_fragmented_non_core_token_keeps_coingecko_pool(self):
        tok = "TokenMint1111111111111111111111111111111111"
        cur = view("C", 1e9, 10, 1e9, "X")
        many = [view("P%d" % i, 100000, 50000, 50000, USDC, "s", "orca") for i in range(10)]   # 50k real each, 9% share
        v, src, info = mp.select_main_pool(tok, cur, many)
        self.assertEqual((src, v["address"], info["fragmented"]), ("fragmented_kept", "C", True))

    def test_clear_winner_for_non_core_token_is_taken(self):
        tok = "TokenMint1111111111111111111111111111111111"
        cur = view("C", 1e9, 10, 1e9, "X")
        big = view("B", 800000, 400000, 400000, USDC, "t/usdc", "orca")
        small = view("S", 100000, 50000, 50000, USDC, "t/usdc", "raydium")
        v, src, info = mp.select_main_pool(tok, cur, [big, small])
        self.assertEqual((src, v["address"]), ("real_liquidity", "B"))
        self.assertFalse(info["fragmented"])

    def test_real_data_winner_shares(self):
        self.assertGreater(run("SOL")[2]["winner_share"], 0.3)
        self.assertGreater(run("USDC")[2]["winner_share"], 0.5)

    def test_core_tokens_fixtures_are_not_fragmented(self):
        for n in ("SOL", "USDC"):
            self.assertFalse(run(n)[2]["fragmented"])


class Apply(unittest.TestCase):
    def test_sol_and_usdc_replaced_and_untouched_tokens_cost_nothing(self):
        tokens, pools, by_token = cohort(["SOL", "USDC", "USDT", "JUP", "BONK"])
        api = FakeApi(by_token)
        logs = []
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=logs.append)
        self.assertEqual(src, {SOL: "real_liquidity", USDC: "real_liquidity"})
        self.assertEqual(api.calls_this_run, 6)                     # 3 per triggered token, none for USDT/JUP/BONK
        for t in (SOL, USDC):
            top = tokens[t]["relationships"]["top_pools"]["data"][0]["id"]
            self.assertTrue(top.startswith("solana_Czfq3x"))
            self.assertIn(top, pools)
        for t in (MINT["USDT"], MINT["JUP"], MINT["BONK"]):
            self.assertEqual(len(tokens[t]["relationships"]["top_pools"]["data"]), 1)

    def test_endpoints_and_parameters(self):
        tokens, pools, by_token = cohort(["SOL"])
        api = FakeApi(by_token)
        mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        (p1, a1), (p2, a2), (p3, a3) = api.paths
        self.assertEqual((p1, a1), ("/onchain/networks/solana/tokens/%s/pools" % SOL, {"page": "1", "sort": "h24_volume_usd_desc"}))
        self.assertEqual((p2, a2), ("/onchain/networks/solana/tokens/%s/pools" % SOL, {"page": "1"}))
        self.assertTrue(p3.startswith("/onchain/networks/solana/pools/multi/"))
        self.assertEqual(a3, {"include_composition": "true"})
        self.assertLessEqual(len(p3.rsplit("/", 1)[1].split(",")), 30)

    def test_failure_keeps_coingecko_pool_and_never_raises(self):
        for err in (OSError("timeout"), pvp.PvpError("HTTP 429"), ValueError("bad json")):
            tokens, pools, by_token = cohort(["SOL", "USDC"])
            before = copy.deepcopy(tokens)
            api = FakeApi(by_token, fail=err)
            src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
            self.assertEqual(src, {SOL: "lookup_failed", USDC: "lookup_failed"})
            self.assertEqual(tokens, before)
            self.assertLessEqual(api.calls_this_run, 2)          # first call of each token fails; nothing is retried in a loop

    def test_empty_answers_count_as_failure(self):
        tokens, pools, _ = cohort(["SOL"])
        api = FakeApi({})
        self.assertEqual(mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None), {SOL: "lookup_failed"})

    def test_budget_cap_is_a_failure_not_a_stop(self):
        tokens, pools, by_token = cohort(["SOL", "USDC"])
        api = FakeApi(by_token, max_calls=40, calls_used=36)      # reserve rule: not enough budget left
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertEqual(src, {SOL: "lookup_failed", USDC: "lookup_failed"})
        self.assertEqual(api.calls_this_run, 36)

    def test_failed_lookup_leaves_the_score_as_today(self):
        tokens, pools, by_token = cohort(["SOL"])
        src = mp.apply_main_pool_overrides(FakeApi(by_token, fail=OSError("x")), tokens, pools, log=lambda *_: None)
        row = pvp.build_rows(tokens, pools, sources=src)[0]
        self.assertEqual(row["main_pool_source"], "lookup_failed")
        self.assertIn("SUSPECT TOP POOL", row["flags"])

    def test_at_most_three_tokens_per_run_highest_valuation_first(self):
        tokens, pools, by_token = {}, {}, {}
        for i in range(8):
            tok = "Tok%d" % i + "1" * 38
            fake = view("Fake%d" % i, 1e9, 10, 1e9, "X")
            real = view("Real%d" % i, 400000, 200000, 200000, USDC, "t/usdc", "orca")
            by_token[tok] = [pool_obj(fake, tok), pool_obj(real, tok)]
            pools["solana_Fake%d" % i] = by_token[tok][0]
            tokens[tok] = token_obj(tok, "T%d" % i, "solana_Fake%d" % i, fdv=1e6 * (i + 1))
        api = FakeApi(by_token)
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertEqual(api.calls_this_run, 9)
        self.assertLessEqual(api.calls_this_run, 3 * mp.MAX_LOOKUPS)
        looked = sorted(t for t, s in src.items() if s == "real_liquidity")
        self.assertEqual(looked, sorted("Tok%d" % i + "1" * 38 for i in (5, 6, 7)))   # the three largest valuations
        self.assertEqual(sum(1 for s in src.values() if s == "lookup_failed"), 5)

    def test_lookalike_lettering_is_not_looked_up(self):
        tokens, pools, by_token = cohort(["SOL"])
        tokens[SOL]["attributes"]["symbol"] = "S\u041eL"           # Cyrillic O
        api = FakeApi(by_token)
        self.assertEqual(mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None), {})
        self.assertEqual(api.calls_this_run, 0)

    def test_lookalike_tokens_8dusxw_6FUsoD_keep_their_pool(self):
        tokens, pools, by_token = cohort(["8dusxw", "6FUsoD"])
        src = mp.apply_main_pool_overrides(FakeApi(by_token), tokens, pools, log=lambda *_: None)
        for t in tokens:
            self.assertNotEqual(src.get(t), "real_liquidity")
            self.assertEqual(len(tokens[t]["relationships"]["top_pools"]["data"]), 1)

    def test_monero_untouched(self):
        tokens, pools, by_token = cohort(["MONERO2HeA"])
        api = FakeApi(by_token)
        self.assertEqual(mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None), {})
        self.assertEqual(api.calls_this_run, 0)


class BudgetAndPriority(unittest.TestCase):
    def cohort_with_core_and_fakes(self, n_fakes=5, fdv=1e12):
        tokens, pools, by_token = cohort(["SOL", "USDC"])
        for i in range(n_fakes):
            tok = "Fake%d" % i + "1" * 37
            fake = view("F%d" % i, 1e9, 10, 1e9, "X")
            real = view("R%d" % i, 400000, 200000, 200000, USDC, "t/usdc", "orca")
            by_token[tok] = [pool_obj(fake, tok), pool_obj(real, tok)]
            pools["solana_F%d" % i] = by_token[tok][0]
            tokens[tok] = token_obj(tok, "FK%d" % i, "solana_F%d" % i, fdv=fdv)
        return tokens, pools, by_token

    def test_fake_valuations_cannot_starve_sol_and_usdc(self):
        tokens, pools, by_token = self.cohort_with_core_and_fakes()
        api = FakeApi(by_token)
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertEqual(src[SOL], "real_liquidity")
        self.assertEqual(src[USDC], "real_liquidity")
        self.assertEqual(sum(1 for s in src.values() if s == "real_liquidity"), 3)     # SOL, USDC and one fake
        self.assertEqual(api.calls_this_run, 9)

    def test_core_assets_come_first_even_when_only_one_slot_is_left(self):
        tokens, pools, by_token = self.cohort_with_core_and_fakes()
        api = FakeApi(by_token)
        src = mp.apply_main_pool_overrides(api, tokens, pools, max_lookups=1, log=lambda *_: None)
        self.assertEqual(src.get(SOL), "real_liquidity")      # fixed order SOL, USDC, USDT, whatever the valuations say
        self.assertEqual(src.get(USDC), "lookup_failed")

    def test_core_order_beats_a_bigger_faked_or_real_valuation(self):
        tokens, pools, by_token = self.cohort_with_core_and_fakes()
        tokens[USDC]["attributes"]["fdv_usd"] = "1e13"        # USDC's valuation is bigger than SOL's
        api = FakeApi(by_token)
        src = mp.apply_main_pool_overrides(api, tokens, pools, max_lookups=1, log=lambda *_: None)
        self.assertEqual(src.get(SOL), "real_liquidity")
        self.assertEqual(src.get(USDC), "lookup_failed")

    def test_reserve_keeps_20_calls_for_the_rest_of_the_run(self):
        tokens, pools, by_token = self.cohort_with_core_and_fakes()
        # 11 calls already used by discovery and token batches: 40 - 11 = 29 left, 3 lookups (9) fit and 20 remain.
        api = FakeApi(by_token, max_calls=40, calls_used=11)
        mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertEqual(api.max_calls - api.calls_this_run, 20)
        # 12 already used: 3 lookups would leave 19 < 20, so the third lookup is skipped and at least 20 remain.
        tokens, pools, by_token = self.cohort_with_core_and_fakes()
        api = FakeApi(by_token, max_calls=40, calls_used=12)
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertGreaterEqual(api.max_calls - api.calls_this_run, 20)
        self.assertEqual(api.calls_this_run - 12, 6)                      # two lookups, the third would leave 19
        self.assertEqual(sum(1 for t in (SOL, USDC) if src.get(t) == "real_liquidity"), 2)

    def fakes_only(self, n=5):
        tokens, pools, by_token = {}, {}, {}
        for i in range(n):
            tok = "Fake%d" % i + "1" * 37
            fake = view("F%d" % i, 1e9, 10, 1e9, "X")
            real = view("R%d" % i, 400000, 200000, 200000, USDC, "t/usdc", "orca")
            by_token[tok] = [pool_obj(fake, tok), pool_obj(real, tok)]
            pools["solana_F%d" % i] = by_token[tok][0]
            tokens[tok] = token_obj(tok, "FK%d" % i, "solana_F%d" % i, fdv=1e12)
        return tokens, pools, by_token

    def test_no_lookup_for_other_tokens_when_less_than_23_calls_remain(self):
        tokens, pools, by_token = self.fakes_only()
        api = FakeApi(by_token, max_calls=40, calls_used=18)
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
        self.assertEqual(api.calls_this_run, 18)
        self.assertEqual(set(src.values()), {"lookup_failed"})

    def three_core(self):
        """SOL and USDC as in the fixtures, plus USDT whose CoinGecko top pool is a lopsided one (12 Dec 2026: CoinGecko's USDT top pool changed)."""
        tokens, pools, by_token = cohort(["SOL", "USDC"])
        fake = view("FU", 1e9, 10, 1e9, "X")
        real = view("RU", 400000, 200000, 200000, USDC, "t/usdc", "orca")
        by_token[mp.USDT] = [pool_obj(fake, mp.USDT), pool_obj(real, mp.USDT)]
        pools["solana_FU"] = by_token[mp.USDT][0]
        tokens[mp.USDT] = token_obj(mp.USDT, "USDT", "solana_FU", fdv=1e9)
        return tokens, pools, by_token

    def test_core_assets_may_use_the_reserve_so_usdt_is_checked_on_12_dec(self):
        # 12 Dec 2026: SOL and USDC took 6 calls and the discovery before them 12-14, so USDT's turn came at 18-20 calls used.
        # The old rule (23 left) skipped it, USDT kept the lopsided pool and scored 85. Core assets now need 3 + CORE_RESERVE (15) left.
        for used in (12, 14, 19):
            tokens, pools, by_token = self.three_core()
            api = FakeApi(by_token, max_calls=40, calls_used=used)
            src = mp.apply_main_pool_overrides(api, tokens, pools, log=lambda *_: None)
            self.assertEqual([src.get(t) for t in (SOL, USDC, mp.USDT)], ["real_liquidity"] * 3, used)
            self.assertEqual(api.calls_this_run, used + 9)
            self.assertGreaterEqual(api.max_calls - api.calls_this_run, mp.CORE_RESERVE)      # what is left after the lookups

    def test_core_reserve_still_holds_back_12_calls(self):
        tokens, pools, by_token = self.three_core()
        api = FakeApi(by_token, max_calls=40, calls_used=20)                 # SOL (20), USDC (23) fit; USDT would start at 26 -> 14 left < 15
        logs = []
        src = mp.apply_main_pool_overrides(api, tokens, pools, log=logs.append)
        self.assertEqual([src.get(t) for t in (SOL, USDC, mp.USDT)], ["real_liquidity", "real_liquidity", "lookup_failed"])
        self.assertGreaterEqual(api.max_calls - api.calls_this_run, mp.CORE_RESERVE)
        self.assertTrue(any("Main-pool check skipped for USDT" in str(l) for l in logs), logs)


class Scores(unittest.TestCase):
    """build_rows + trust_score on the 9 Dec pool lists: SOL and USDC lose SUSPECT TOP POOL (85 -> 95); nothing else moves."""
    def score(self, names, fail=False):
        tokens, pools, by_token = cohort(names)
        for n in names:
            tokens[MINT[n]]["attributes"]["total_reserve_in_usd"] = "16050000000" if n == "SOL" else "5000000000"
        src = mp.apply_main_pool_overrides(FakeApi(by_token, fail=OSError("x") if fail else None), tokens, pools, log=lambda *_: None)
        rows = pvp.build_rows(tokens, pools, sources=src)
        pvp.mark_other_side_real(rows, [], set(trustmeter.CORE_REAL_MINTS))
        return {r["address"]: (r, trustmeter.trust_score(r, None, False)) for r in rows}

    def test_sol_and_usdc_85_to_95(self):
        after, before = self.score(["SOL", "USDC"]), self.score(["SOL", "USDC"], fail=True)
        for t in (SOL, USDC):
            self.assertEqual(before[t][1]["score"], 85, t)
            self.assertEqual(after[t][1]["score"], 95, t)
            self.assertEqual(after[t][0]["main_pool_source"], "real_liquidity")
            self.assertNotIn("SUSPECT TOP POOL", after[t][0]["flags"])
            self.assertEqual(after[t][0]["main_dex"], "orca")
        self.assertEqual(after[SOL][0]["main_pool_other_mint"], USDC)

    def test_gap_and_exit_numbers_do_not_change(self):
        after, before = self.score(["SOL", "USDC"]), self.score(["SOL", "USDC"], fail=True)
        for t in (SOL, USDC):
            for k in ("gap_ratio", "token_side_reserve_all_pools_usd", "valuation_usd"):
                self.assertEqual(after[t][0][k], before[t][0][k], k)

    def test_untouched_tokens_score_the_same(self):
        names = ["USDT", "JUP", "BONK", "MONERO2HeA"]
        a, b = self.score(names), self.score(names, fail=True)
        for t in a:
            self.assertEqual(a[t][1]["score"], b[t][1]["score"])
            self.assertEqual(a[t][0]["main_pool_source"], "coingecko_top")

    def test_csv_has_the_source_column(self):
        self.assertIn("main_pool_source", pvp.CSV_COLUMNS)



class EstablishedScores(unittest.TestCase):
    """USDC and SOL: the deductions must be exactly what the pool they were scored on implies.
    real_liquidity  -> the pool was replaced by a real-liquidity pool, so the suspect-top-pool deduction is gone: exactly -5 or exactly nothing.
    anything else   -> CoinGecko's pool was kept: exactly -10 + -5, exactly -10, exactly -5, or nothing."""

    KEPT = ({"SUSPECT": -10, "CONCENTRATED": -5}, {"SUSPECT": -10}, {"CONCENTRATED": -5}, {})
    REAL = ({"CONCENTRATED": -5}, {})

    @staticmethod
    def published():
        import re
        with open(os.path.join(os.path.dirname(HERE), "docs", "index.html"), encoding="utf-8") as f:
            return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', f.read(), re.S).group(1))

    def deductions(self, payload, addr):
        row = next(x for x in payload["rows"] if x["address"] == addr)
        res = trustmeter.score_for(payload, row)
        return row, res, {i["key"]: i["points"] for i in res["items"] if i["points"]}

    def check(self, payload, addr):
        row, res, ded = self.deductions(payload, addr)
        src = row.get("main_pool_source") or "coingecko_top"
        allowed = self.REAL if src == "real_liquidity" else self.KEPT
        self.assertIn(ded, allowed, (row.get("symbol"), src, ded))
        flags = set((row.get("flags") or "").split(" | "))
        expected = {}                                   # the two pool deductions the row's own flags imply
        if "SUSPECT TOP POOL" in flags:
            expected["SUSPECT"] = -10
        if "CONCENTRATED" in flags:
            expected["CONCENTRATED"] = -5
        self.assertEqual(ded, expected, (row.get("symbol"), src, ded, sorted(flags)))
        self.assertEqual(res["score"], 100 + sum(ded.values()))
        if "SUSPECT" in ded:      # a kept pool that is suspect must carry the SUSPECT TOP POOL flag, and vice versa
            self.assertIn("SUSPECT TOP POOL", row.get("flags") or "")
        else:
            self.assertNotIn("SUSPECT TOP POOL", row.get("flags") or "")

    def test_published_usdc_and_sol_deductions_match_their_pool_source(self):
        p = self.published()
        for addr in (USDC, SOL):
            self.check(p, addr)

    def test_fixture_usdc_and_sol_are_85_before_and_95_after(self):
        base = Scores()
        after, before = base.score(["SOL", "USDC"]), base.score(["SOL", "USDC"], fail=True)
        for t in (SOL, USDC):
            self.assertEqual((before[t][0]["main_pool_source"], before[t][1]["score"]), ("lookup_failed", 85))
            self.assertEqual((after[t][0]["main_pool_source"], after[t][1]["score"]), ("real_liquidity", 95))
            self.assertEqual({i["key"]: i["points"] for i in before[t][1]["items"] if i["points"]}, {"SUSPECT": -10, "CONCENTRATED": -5})
            self.assertEqual({i["key"]: i["points"] for i in after[t][1]["items"] if i["points"]}, {"CONCENTRATED": -5})

    def test_the_check_rejects_a_100_or_a_mismatched_source(self):
        """The check must fail when a real_liquidity pool still carries the suspect deduction, or when the score is off."""
        p = self.published()
        row = dict(next(x for x in p["rows"] if x["address"] == USDC))
        row["main_pool_source"] = "real_liquidity"
        row["flags"] = "CONCENTRATED | SUSPECT TOP POOL"
        fake_payload = dict(p, rows=[dict(x) for x in p["rows"] if x["address"] != USDC] + [row])
        with self.assertRaises(AssertionError):
            self.check(fake_payload, USDC)


class Docs(unittest.TestCase):
    def test_methodology_and_page_describe_the_rule_with_the_live_constants(self):
        md = open(os.path.join(os.path.dirname(HERE), "METHODOLOGY.md"), encoding="utf-8").read()
        for text in (md, pvp.METHOD_HTML):
            for needle in ("$10,000", "25%", "main_pool_source", "lookup", "3 tokens"):
                self.assertIn(needle, text, needle)
        self.assertEqual((mp.MIN_TRUSTED_USD, mp.OVERRIDE_FACTOR, mp.FRAGMENTED_BELOW, mp.MAX_LOOKUPS, mp.CALL_RESERVE, mp.CORE_RESERVE), (10000, 2.0, 0.25, 3, 20, 12))
        # the budget split: 11 calls before the lookups + 9 lookup calls + 20 reserved = the 40-call cap
        self.assertEqual(mp.CALLS_PER_LOOKUP * mp.MAX_LOOKUPS + mp.CALL_RESERVE + 11, pvp.DEFAULT_MAX_CALLS_PER_RUN)


if __name__ == "__main__":
    unittest.main(verbosity=1)
