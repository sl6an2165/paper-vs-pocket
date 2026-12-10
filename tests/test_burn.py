"""Burn addresses (wallet.py + the page): the Solana System Program address and the incinerator hold tokens nobody can move, so a "paper"
or "pocket" value for them is meaningless. Run: python3 tests/test_burn.py (no network: any RPC call fails the test)."""
import os, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import page  # noqa: E402
import wallet  # noqa: E402

SYS = "11111111111111111111111111111111"
INC = "1nc1nerator11111111111111111111111111111111"


class T(unittest.TestCase):
    def test_both_addresses_are_recognised(self):
        self.assertEqual(set(wallet.BURN_ADDRESSES), {SYS, INC})
        self.assertIn("System Program", wallet.burn_note(SYS))
        self.assertIn("incinerator", wallet.burn_note(INC))
        self.assertIsNone(wallet.burn_note("So11111111111111111111111111111111111111112"))
        self.assertIsNone(wallet.burn_note("constructor"))       # no dict-prototype accidents
        self.assertIsNone(wallet.burn_note(None))

    def test_read_holdings_stops_before_any_network_call(self):
        class NoRpc:
            def call(self, *a, **k):
                raise AssertionError("the network must not be touched for a burn address")
        for addr in (SYS, INC):
            with self.assertRaises(wallet.BurnAddressError) as cm:
                wallet.read_holdings(NoRpc(), addr)
            self.assertIsInstance(cm.exception, wallet.WalletError)   # callers that already catch WalletError keep working
            self.assertIn("cannot be moved", str(cm.exception))

    def test_the_page_carries_the_same_list_and_a_plain_message(self):
        src = open(os.path.join(ROOT, "page.py")).read()
        self.assertIn("__BURN__", src)
        self.assertIn("a burn address", src)
        self.assertIn("Nothing was checked.", src)


if __name__ == "__main__":
    unittest.main(verbosity=1, warnings="ignore")
