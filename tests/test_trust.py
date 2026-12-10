"""On-chain trust signals and stability labels. Run: python3 tests/test_trust.py (no key, no network)"""
import base64, json, os, struct, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.environ.setdefault("PVP_WATCHLIST_FILE", os.path.join(ROOT, "fixtures", "lookalike_watchlist_pinned.json"))   # the two pinned mints, whatever a daily run adds
sys.path.insert(0, ROOT)
import page, pvp, trust, wallet  # noqa: E402

A = bytes(range(1, 33))     # some 32-byte pubkey
B = bytes(range(33, 65))


def mint_bytes(mint_auth=None, freeze=None, supply=1_000_000, decimals=6):
    d = struct.pack("<I", 1 if mint_auth else 0) + (mint_auth or bytes(32))
    d += struct.pack("<Q", supply) + bytes([decimals, 1])
    d += struct.pack("<I", 1 if freeze else 0) + (freeze or bytes(32))
    return d


def token_account_bytes(mint, owner, amount):
    return mint + owner + struct.pack("<Q", amount) + bytes(93)


class FakeRpc:
    def __init__(self, answers, fail=None):
        self.answers, self.fail, self.calls = answers, fail or set(), []

    def call(self, method, params):
        self.calls.append(method)
        if method in self.fail:
            raise wallet.WalletError("RPC %s failed: HTTP 429" % method)
        key = (method, params[0])
        if key not in self.answers:
            raise wallet.WalletError("no answer")
        return self.answers[key]


class FakeApi:
    def __init__(self, body):
        self.body, self.calls = body, 0

    def get(self, path, params=None, ttl=None):
        self.calls += 1
        return self.body


def acct(data, owner=wallet.TOKEN_PROGRAM):
    return {"value": {"owner": owner, "data": [base64.b64encode(data).decode(), "base64"]}}


class TrustTests(unittest.TestCase):
    def test_decode_mint_authorities(self):
        m = trust.decode_mint(mint_bytes(A, None, 5, 9))
        self.assertEqual(m["mint_authority"], wallet.b58encode(A))
        self.assertIsNone(m["freeze_authority"])
        self.assertEqual((m["supply"], m["decimals"]), (5, 9))
        with self.assertRaises(ValueError):
            trust.decode_mint(b"short")

    def test_red_flags_from_rpc(self):
        pool = wallet.b58encode(B)
        rpc = FakeRpc({("getAccountInfo", "MINT"): acct(mint_bytes(A, A, 1000), wallet.TOKEN_2022_PROGRAM),
                       ("getTokenLargestAccounts", "MINT"): {"value": [{"address": "ACC1", "amount": "600"},
                                                                       {"address": "ACC2", "amount": "300"}]},
                       ("getAccountInfo", "ACC1"): acct(token_account_bytes(A, A, 600))})
        t = trust.check_token(rpc, "MINT", "XYZ", None, pool_ids={pool}, feeds=["Crypto.XYZ/USD"])
        self.assertEqual(t["program"], "Token-2022")
        self.assertTrue(t["mint_authority_set"] and t["freeze_authority_set"])
        self.assertAlmostEqual(t["top1_pct"], 60.0)
        self.assertAlmostEqual(t["top10_pct"], 90.0)
        self.assertFalse(t["top1_is_pool"])
        joined = " ".join(t["red_flags"])
        self.assertIn("Mint authority still set", joined)
        self.assertIn("Freeze authority still set", joined)
        self.assertIn("60.0% of supply", joined)
        self.assertNotIn("scam", (joined + " ".join(t["notes"]) + t["pyth"]["text"]).lower())

    def test_top_account_that_is_a_pool_vault_is_not_flagged(self):
        pool = wallet.b58encode(B)
        rpc = FakeRpc({("getAccountInfo", "MINT"): acct(mint_bytes(None, None, 1000)),
                       ("getTokenLargestAccounts", "MINT"): {"value": [{"address": "VAULT", "amount": "900"}]},
                       ("getAccountInfo", "VAULT"): acct(token_account_bytes(A, B, 900))})
        t = trust.check_token(rpc, "MINT", "XYZ", None, pool_ids={pool}, feeds=[])
        self.assertTrue(t["top1_is_pool"])
        self.assertEqual(t["red_flags"], [])
        self.assertIn("vault of one of its known pools", " ".join(t["notes"]))

    def test_rate_limited_rpc_falls_back_to_coingecko_and_stops_asking(self):
        rpc = FakeRpc({("getAccountInfo", "M1"): acct(mint_bytes()), ("getAccountInfo", "M2"): acct(mint_bytes())},
                      fail={"getTokenLargestAccounts"})
        api = FakeApi({"data": {"attributes": {"holders": {"count": 133, "distribution_percentage": {"top_10": "99.4"}}}}})
        state = {}
        t1 = trust.check_token(rpc, "M1", "AAA", None, feeds=[], api=api, state=state)
        trust.check_token(rpc, "M2", "BBB", None, feeds=[], api=api, state=state)
        self.assertEqual(rpc.calls.count("getTokenLargestAccounts"), 1)   # circuit breaker after the 429
        self.assertEqual(t1["holders_source"], "CoinGecko onchain token info")
        self.assertIn("Top 10 holders own 99.4% of supply across 133 holders", " ".join(t1["red_flags"]))

    def test_pyth_never_maps_a_feed_to_a_mint(self):
        s = trust.pyth_signal("ՍЅᎠТ", ["Crypto.USDT/USD"], looks_like="USDT")
        self.assertEqual(s["status"], "canonical_has_feed")
        self.assertIn("not the canonical USDT mint", s["text"])
        s = trust.pyth_signal("JUP", ["Crypto.JUP/USD"])
        self.assertEqual(s["status"], "symbol_feed")
        self.assertIn("not evidence for this mint", s["text"])
        self.assertEqual(trust.pyth_signal("ZZZ", ["Crypto.JUP/USD"])["status"], "no_feed")
        self.assertEqual(trust.pyth_signal("ZZZ", None)["status"], "unknown")

    def test_pyth_feed_list_is_cached(self):
        d = tempfile.mkdtemp()
        calls = []

        class R:
            def __init__(self, b): self.b = b
            def read(self): return self.b
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(req, timeout=0):
            calls.append(1)
            return R(b'[{"attributes":{"symbol":"Crypto.USDT/USD"}}]')
        self.assertEqual(trust.load_pyth_feeds(d, opener=opener), ["Crypto.USDT/USD"])
        self.assertEqual(trust.load_pyth_feeds(d, opener=opener), ["Crypto.USDT/USD"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(trust.load_pyth_feeds(tempfile.mkdtemp(), offline=True), None)

    def test_pick_targets_lookalikes_first_and_limit(self):
        rows = [{"address": "R%d" % i, "gap_ratio": 10.0 ** i, "flags": "GAP>100x", "symbol": "R"} for i in range(5)]
        looks = [{"address": "L1", "symbol": "ՍЅᎠТ", "looks_like": "USDT"}]
        t = trust.pick_targets(rows, looks, limit=3)
        self.assertEqual([x[0] for x in t], ["L1", "R4", "R3"])


class StabilityTests(unittest.TestCase):
    def test_unstable_and_circular_labels(self):
        rows = [{"address": "X", "flags": "GAP>100x", "main_pool_tvl_usd": 8e8, "main_pool_quote_side_usd": 4.87},
                {"address": "Y", "flags": "", "main_pool_tvl_usd": 1e6, "main_pool_quote_side_usd": 5e5}]
        hist = {"X": [{"date": "2026-12-05", "reserve": 6588.0, "gap": 1.3e7},
                      {"date": "2026-12-06", "reserve": 7.69e8, "gap": 107.0},
                      {"date": "2026-12-07", "reserve": 6597.0, "gap": 1.3e7}],
                "Y": [{"date": "2026-12-07", "reserve": 5e5, "gap": 3.0}]}
        pvp.add_stability(rows, hist)
        x, y = rows
        self.assertTrue(x["unstable"])
        self.assertIn("UNSTABLE", x["flags"])
        self.assertIn("CIRCULAR TVL", x["flags"])
        self.assertEqual((x["days_seen"], x["gap_days_1000"]), (3, 2))
        self.assertFalse(y["unstable"])

    def test_case_file_prefers_persistent_gaps(self):
        one_day = {"address": "A", "symbol": "A", "gap_ratio": 1e9, "valuation_usd": 1e9, "main_pool": "P1",
                   "days_seen": 1, "gap_days_1000": 1, "gap_min": 1e9}
        two_days = {"address": "B", "symbol": "B", "gap_ratio": 5e3, "valuation_usd": 1e8, "main_pool": "P2",
                    "days_seen": 3, "gap_days_1000": 2, "gap_min": 2e3}
        cases = page.pick_cases([one_day, two_days], [], n=2)
        self.assertEqual([c["address"] for c in cases], ["B", "A"])


class StabilityRule50xTests(unittest.TestCase):
    def _run(self, reserves, tvl=None, quo=None):
        r = {"address": "M", "flags": "GAP>100x", "main_pool_tvl_usd": tvl, "main_pool_quote_side_usd": quo}
        hist = {"M": [{"date": "2026-12-%02d" % (5 + i), "reserve": v, "gap": 10.0} for i, v in enumerate(reserves)]}
        pvp.add_stability([r], hist)
        return r

    def test_threshold_is_50x(self):
        self.assertEqual(pvp.UNSTABLE_RANGE_X, 50.0)

    def test_swing_just_under_old_100x_is_unstable(self):
        # USDT lookalike 6FUsoD: $12.25M -> $1.22B = 99.6x, not labelled under the old 100x rule
        r = self._run([12252500.0, 600000000.0, 1220400000.0])
        self.assertTrue(r["unstable"])
        self.assertIn("UNSTABLE", r["flags"])
        self.assertAlmostEqual(r["reserve_range_x"], 1220400000.0 / 12252500.0, places=3)

    def test_boundary_50x_flagged_49x_not(self):
        self.assertTrue(self._run([100.0, 5000.0])["unstable"])
        self.assertFalse(self._run([100.0, 4900.0])["unstable"])

    def test_zero_readings_ignored(self):
        r = self._run([0.0, 100.0, 150.0])
        self.assertFalse(r["unstable"])

    def test_circular_tvl_is_separate_label(self):
        # MONERO 2HeA: 1.04x range but circular TVL
        r = self._run([710000.0, 736614.0], tvl=1.9e9, quo=100.0)
        self.assertFalse(r["unstable"])
        self.assertTrue(r["circular_tvl"])
        self.assertNotIn("UNSTABLE", r["flags"])
        self.assertIn("CIRCULAR TVL", r["flags"])
        self.assertEqual(r["unstable_reasons"], [])
        self.assertTrue(r["circular_reasons"])


class ReadmeBlockTests(unittest.TestCase):
    def _payload(self):
        import json
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as f:
            h = f.read()
        return json.loads(h.split('type="application/json">')[1].split("</script>")[0])

    def _snap(self, name):
        with open(os.path.join(ROOT, "fixtures", "snapshots", name), encoding="utf-8") as f:
            return json.loads(f.read().split('type="application/json">')[1].split("</script>")[0])

    def _check_block(self, p, lookalikes):
        """The block for payload `p`, after asserting it holds exactly `lookalikes` lookalikes (no silent pass when there are none)."""
        self.assertEqual(len(p["lookalikes"]), lookalikes)
        md = pvp.readme_findings(p)
        self.assertTrue(md.startswith(pvp.README_START))
        self.assertTrue(md.rstrip().endswith(pvp.README_END))
        dub, utc = pvp._dubai(p["meta"]["generated"])
        self.assertIn(dub, md)
        self.assertIn("honest note on unstable numbers", md)
        return md

    def test_block_on_the_published_page(self):
        p = self._payload()
        with open(os.path.join(ROOT, "docs", "blink-data.json"), encoding="utf-8") as f:
            expected = len(json.load(f)["lookalikes"])          # written by the same run as the page, from the same scan
        md = self._check_block(p, expected)
        self.assertIn("lists %d token" % expected if expected else "none among this run's top %d tokens by volume" % len(p["rows"]), md)

    def test_pinned_snapshot_block_uses_the_top_lookalike_figures(self):
        """9 Dec 2026, with the 8dusxw and 6FUsoD lookalikes: the tour leads with the top lookalike."""
        p = self._snap("published_2026-12-09_index.html")
        md = self._check_block(p, 2)
        lk = sorted(p["lookalikes"], key=lambda x: (-(x.get("severity") or 0), -(x.get("valuation_usd") or 0)))
        self.assertIn(pvp._usd2(lk[0]["valuation_usd"]), md)
        self.assertIn(pvp.pools_headline(lk[0])[0], md)
        self.assertIn("lists 2 tokens whose ticker reads as a major stablecoin", md)

    def test_snapshot_without_lookalikes_leads_with_the_first_case(self):
        """10 Dec 2026 (live main f192291) had no lookalike among the top 60: the tour leads with the first case and says what "none" covers."""
        p = self._snap("published_2026-12-10_index.html")
        md = self._check_block(p, 0)
        c = p["cases"][0]
        self.assertIn(pvp._usd2(c.get("valuation_usd")), md)
        self.assertIn(pvp._usd2(c.get("token_side_reserve_all_pools_usd")), md)
        self.assertIn("none among this run's top 60 tokens by volume", md)
        self.assertIn("keeps a watchlist of 3 mints detected as lookalikes on earlier runs", md)

    def test_unstable_headline_leads_with_lowest_reading_not_latest(self):
        mint = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv"
        x = {"address": mint, "symbol": "USDT?", "looks_like": "USDT", "severity": 3, "valuation_usd": 8.27e10,
             "valuation_basis": "fdv", "token_side_reserve_all_pools_usd": 8.4186e8, "unstable": True,
             "reserve_min": 6588.0, "reserve_max": 8.4186e8, "days_seen": 4, "reserve_range_x": 127800.0}
        head, sub = pvp.pools_headline(x)
        self.assertEqual(head, "as little as $6.6k")
        self.assertIn("range $6.6k to $841.86M over 4 daily runs, latest $841.86M", sub)
        self.assertIn("the latest reading is at the low end", pvp.pools_headline(dict(x, token_side_reserve_all_pools_usd=6588.0))[1])
        md = pvp.readme_findings({"meta": {"generated": "2026-12-08 12:00"}, "lookalikes": [x], "cases": []})
        tour = [l for l in md.splitlines() if l.startswith("1. ")][0]
        self.assertIn("with as little as $6.6k in its pools (UNSTABLE", tour)
        self.assertLess(tour.index("$6.6k"), tour.index("$841.86M"))
        row = [l for l in md.splitlines() if l.startswith("| \"")][0]
        self.assertIn("| **as little as $6.6k** (range", row)
        self.assertNotIn("| **$841.86M** |", row)
        # stable numbers keep the latest reading as the headline
        y = dict(x, unstable=False)
        self.assertEqual(pvp.pools_headline(y), ("$841.86M", ""))

    def test_update_readme_replaces_only_marked_block(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "README.md")
            with open(rp, "w", encoding="utf-8") as f:
                f.write("before\n" + pvp.README_START + "\nold\n" + pvp.README_END + "\nafter\n")
            self.assertTrue(pvp.update_readme(rp, self._payload()))
            with open(rp, encoding="utf-8") as f:
                t = f.read()
            self.assertTrue(t.startswith("before\n"))
            self.assertTrue(t.endswith("\nafter\n"))
            self.assertNotIn("\nold\n", t)
            self.assertFalse(pvp.update_readme(rp, self._payload()))


class OtherSideLookalikeTests(unittest.TestCase):
    A, B, SOL = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv", "6FUsoDDeG9gUY5taoYoMdhU8hDR2BdDS6oy5GogAuJjD", "So11111111111111111111111111111111111111112"

    def test_marker_uses_lookalike_list(self):
        rows = [{"address": self.A, "main_pool_other_mint": self.B},
                {"address": self.B, "main_pool_other_mint": self.A},
                {"address": "M", "main_pool_other_mint": self.SOL},
                {"address": "S", "main_pool_other_mint": "S"}]
        pvp.mark_other_side_lookalike(rows, [{"address": self.A}, {"address": self.B}])
        self.assertEqual([r["main_pool_other_is_lookalike"] for r in rows], [True, True, False, False])

    def test_payload_infers_other_mint_from_shared_main_pool(self):
        payload = {"rows": [{"address": "M", "main_pool": "P2"}],
                   "lookalikes": [{"address": self.A, "main_pool": "P1", "looks_like": "USDT"},
                                  {"address": self.B, "main_pool": "P1", "looks_like": "USDT"}],
                   "cases": [{"address": self.A, "main_pool": "P1"}]}
        page.annotate_other_side(payload)
        c = payload["cases"][0]
        self.assertEqual(c["main_pool_other_mint"], self.B)
        self.assertTrue(c["main_pool_other_is_lookalike"])
        self.assertFalse(payload["rows"][0].get("main_pool_other_is_lookalike"))

    def test_page_wording_drops_seller_claim_for_lookalike_other_side(self):
        import rerender   # the committed page's payload rendered with today's template (the committed page may be an older template)
        h = rerender.render_html(rerender.payload_of(os.path.join(ROOT, "docs", "index.html")))
        self.assertIn("function otherLk(r)", h)
        self.assertIn("',olk,' with no real value, so a seller would not get that amount.", h)
        # pinned: the 9 Dec 2026 snapshot has 8dusxw in the case file, paired with the 6FUsoD lookalike
        with open(os.path.join(ROOT, "fixtures", "snapshots", "published_2026-12-09_index.html"), encoding="utf-8") as f:
            p = json.loads(f.read().split('type="application/json">')[1].split("</script>")[0])
        case = [c for c in p["cases"] if c["address"] == self.A]
        self.assertEqual(len(case), 1)
        self.assertTrue(case[0]["main_pool_other_is_lookalike"])
        self.assertEqual(case[0]["main_pool_other_mint"], self.B)


if __name__ == "__main__":
    unittest.main(verbosity=2)
