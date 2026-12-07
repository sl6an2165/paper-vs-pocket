"""Lookalike, wallet and demo-mode tests. Run: python3 tests/test_extra.py (no key, no network)"""
import base64, json, os, re, shutil, struct, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import lookalike, pvp, wallet  # noqa: E402

USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"


class LookalikeTests(unittest.TestCase):
    def test_skeleton_folds_mixed_scripts(self):
        self.assertEqual(lookalike.skeleton("ՍЅᎠТ"), "USDT")       # Armenian, Cyrillic, Cherokee, Cyrillic
        self.assertEqual(lookalike.skeleton("ＵＳＤＣ"), "USDC")    # full-width, via NFKC
        self.assertEqual(lookalike.skeleton("U\u200bSDT"), "USDT")  # zero-width space removed
        self.assertEqual(lookalike.skeleton("$SOL"), "SOL")

    def test_canonical_mint_is_not_flagged(self):
        canon, listed = lookalike.canonical_from_coins_list(
            [{"id": "tether", "symbol": "usdt", "name": "Tether", "platforms": {"solana": USDT}}])
        self.assertEqual(canon["USDT"], USDT)
        self.assertIsNone(lookalike.classify("USDT", "Tether", USDT, canon, listed))

    def test_lookalike_and_same_ticker_levels(self):
        canon, listed = lookalike.canonical_from_coins_list([
            {"id": "tether", "symbol": "usdt", "name": "Tether", "platforms": {"solana": USDT}},
            {"id": "bridged-usdt", "symbol": "usdt", "name": "Bridged USDT", "platforms": {"solana": "BRIDGED111"}}])
        hi = lookalike.classify("ՍЅᎠТ", "x", "FAKE1111", canon, listed)
        self.assertEqual(hi["severity"], 3)
        self.assertEqual(len(hi["letters"]), 4)
        self.assertEqual(lookalike.classify("USDT", "y", "FAKE2222", canon, listed)["severity"], 2)
        self.assertEqual(lookalike.classify("USDT", "Bridged", "BRIDGED111", canon, listed)["severity"], 1)
        self.assertIsNone(lookalike.classify("BONKZ", "z", "FAKE3333", canon, listed))


def token_account(mint_bytes, amount):
    data = mint_bytes + b"\x01" * 32 + struct.pack("<Q", amount) + b"\x00" * 93
    return {"account": {"data": [base64.b64encode(data).decode(), "base64"]}}


class FakeRpc:
    def __init__(self, sol, accounts):
        self.sol, self.accounts, self.calls = sol, accounts, []
    def call(self, method, params):
        self.calls.append((method, params))
        if method == "getBalance":
            return {"value": self.sol}
        if params[1]["programId"] == wallet.TOKEN_PROGRAM:
            return {"value": self.accounts}
        return {"value": []}


class WalletTests(unittest.TestCase):
    def test_base58_round_trip_and_validation(self):
        raw = bytes(range(32))
        self.assertEqual(wallet.b58decode(wallet.b58encode(raw)), raw)
        self.assertTrue(wallet.valid_address("HGcdPaWSJ7ZiaqtqiKRiYNbbgXS1pvt7K7pGy8m5CsuJ"))
        self.assertFalse(wallet.valid_address("not-an-address"))
        self.assertFalse(wallet.valid_address("0OIl" * 10))

    def test_read_holdings_decodes_base64_accounts(self):
        m1, m2 = b"\x07" * 32, b"\x09" * 32
        rpc = FakeRpc(2_500_000_000, [token_account(m1, 1500), token_account(m1, 500), token_account(m2, 0)])
        lam, amounts, n_acc, n_empty = wallet.read_holdings(rpc, "HGcdPaWSJ7ZiaqtqiKRiYNbbgXS1pvt7K7pGy8m5CsuJ")
        self.assertEqual(lam, 2_500_000_000)
        self.assertEqual(amounts, {wallet.b58encode(m1): 2000})
        self.assertEqual((n_acc, n_empty), (3, 1))
        progs = [p[1]["programId"] for m, p in rpc.calls if m == "getTokenAccountsByOwner"]
        self.assertEqual(progs, [wallet.TOKEN_PROGRAM, wallet.TOKEN_2022_PROGRAM])     # both token programs
        self.assertTrue(all(p[2] == {"encoding": "base64"} for m, p in rpc.calls if m != "getBalance"))

    def test_score_wallet_paper_vs_pocket(self):
        tokens = {"MINTA": {"attributes": {"symbol": "A", "name": "A", "decimals": 6, "price_usd": "2"}},
                  wallet.WSOL: {"attributes": {"symbol": "SOL", "name": "SOL", "decimals": 9, "price_usd": "100"}}}
        rows = {"MINTA": {"token_side_reserve_all_pools_usd": 10000.0, "model_note": "constant-product", "flags": ""},
                wallet.WSOL: {"token_side_reserve_all_pools_usd": 1e9, "model_note": "constant-product", "flags": ""}}
        res = wallet.score_wallet("OWNER", 1_000_000_000, {"MINTA": 5_000_000_000, "UNKNOWN": 7}, tokens, rows)
        a = [h for h in res["holdings"] if h["mint"] == "MINTA"][0]
        self.assertAlmostEqual(a["paper_usd"], 10000.0)                     # 5,000 tokens x $2
        self.assertAlmostEqual(a["pocket_usd"], 10000.0 * 10000 / 20000)    # R*T/(R+T) = $5,000
        self.assertAlmostEqual(a["loss_pct"], 50.0)
        u = [h for h in res["holdings"] if h["mint"] == "UNKNOWN"][0]
        self.assertIsNone(u["paper_usd"])
        self.assertIn("not indexed", u["status"])
        self.assertEqual(res["unpriced"], 1)
        self.assertLessEqual(res["pocket_usd"], res["paper_usd"])
        self.assertAlmostEqual(res["paper_usd"], 10000.0 + 100.0)           # 1 SOL native at $100

    def test_pocket_capped_by_other_side_of_pool(self):
        # Main pool holds $100k of the token but only $10 of cash on the other side (lookalike-style pool)
        tokens = {"MINTB": {"attributes": {"symbol": "B", "name": "B", "decimals": 0, "price_usd": "1"}}}
        rows = {"MINTB": {"token_side_reserve_all_pools_usd": 100000.0, "main_pool_token_side_usd": 100000.0,
                          "main_pool_quote_side_usd": 10.0, "model_note": "constant-product", "flags": ""}}
        res = wallet.score_wallet("OWNER", 0, {"MINTB": 50000}, tokens, rows)
        h = res["holdings"][0]
        self.assertAlmostEqual(h["paper_usd"], 50000.0)
        self.assertAlmostEqual(h["pocket_usd"], 10.0)          # not R*T/(R+T) = $33,333
        self.assertIn("capped", h["status"])
        # balanced pool: the cap does not bind
        rows["MINTB"]["main_pool_quote_side_usd"] = 100000.0
        h2 = wallet.score_wallet("OWNER", 0, {"MINTB": 50000}, tokens, rows)["holdings"][0]
        self.assertAlmostEqual(h2["pocket_usd"], 100000.0 * 50000 / 150000)

    def test_prioritize_puts_sol_first_then_largest_balances(self):
        amounts = {"A": 5, "B": 900, "C": 70, "D": 900}
        self.assertEqual(wallet.prioritize(amounts, 10), [wallet.WSOL, "B", "D", "C", "A"])
        self.assertEqual(wallet.prioritize(amounts, 0), ["B", "D", "C", "A"])

    def test_big_wallet_is_not_cut_in_account_order(self):
        """Regression: a long wallet used to be cut at N accounts in account order, which dropped native SOL and
        the valuable holding (toly.sol: $1.05M saved check came out about $2.2k live)."""
        mints = [bytes([1 + i % 250, i // 250]) + b"\x07" * 30 for i in range(400)]
        accts = [token_account(m, 5_000_000_000 if i == 350 else 1 + i % 50) for i, m in enumerate(mints)]
        rich = wallet.b58encode(mints[350])
        rpc = FakeRpc(2_000_000_000, accts)
        asked = []

        class Api:
            def get(self, path, params=None):
                batch = path.rsplit("/", 1)[1].split(",")
                asked.append(batch)
                data = [{"attributes": {"address": m, "symbol": "S", "name": "S", "decimals": 9 if m == wallet.WSOL else 6,
                                        "price_usd": "100" if m == wallet.WSOL else ("0.5" if m == rich else "0"),
                                        "total_reserve_in_usd": "1000000"}} for m in batch]
                return {"data": data, "included": []}

        res = pvp.check_wallet(Api(), rpc, "HGcdPaWSJ7ZiaqtqiKRiYNbbgXS1pvt7K7pGy8m5CsuJ", max_mints=60)
        self.assertEqual(asked[0][0], wallet.WSOL)                       # native SOL is priced first
        self.assertIn(rich, asked[0])                                    # so is the largest balance
        self.assertTrue(all(len(b) <= 30 for b in asked))               # tokens/multi limit
        self.assertEqual(sum(len(b) for b in asked), 60)
        self.assertEqual(res["not_priced_over_limit"], 401 - 60)
        self.assertAlmostEqual(res["paper_usd"], 200.0 + 2500.0, places=2)   # 2 SOL x $100 + 5,000 x $0.5

    def test_exit_value_bounds(self):
        self.assertEqual(wallet.exit_value(100, 0.5), 0.0)           # dust reserve = nothing to sell into
        self.assertLess(wallet.exit_value(1e6, 1e4), 1e4)             # can never exceed the reserve
        self.assertAlmostEqual(wallet.exit_value(10, 1e9), 10, places=4)


class DemoModeTests(unittest.TestCase):
    def test_demo_runs_offline_and_page_has_sections(self):
        tmp = tempfile.mkdtemp()
        try:
            os.environ.pop(pvp.KEY_ENV, None)
            self.assertEqual(pvp.main(["--demo", "--out", tmp]), 0)
            page = open(os.path.join(tmp, "index.html"), encoding="utf-8").read()
            for text in ("Case file", "Lookalike alert", "Check a wallet", "Top gaps", "History",
                         "Methodology and assumptions", "FAQ", "Why not just use DexScreener",
                         "Data provided by CoinGecko", "not investment advice", "DEMO MODE"):
                self.assertIn(text, page)
            self.assertNotIn("<script src", page)
            self.assertIsNone(re.search(r"CG-[A-Za-z0-9]{16,}", page))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_recorded_fixtures_hold_no_key(self):
        d = os.path.join(ROOT, "fixtures", "recorded")
        for f in os.listdir(d):
            txt = open(os.path.join(d, f), encoding="utf-8").read()
            self.assertNotIn("x-cg-demo-api-key", txt.lower())
            self.assertIsNone(re.search(r"CG-[A-Za-z0-9]{16,}", txt))   # no Demo-key-shaped string


if __name__ == "__main__":
    unittest.main(verbosity=2)
