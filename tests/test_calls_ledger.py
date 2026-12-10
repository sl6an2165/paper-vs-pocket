"""pvp.py --daily-budget and --calls-ledger: the scheduled workflow carries today's CoinGecko calls between runs with them,
so the ledger must be written however a run ends, and --daily-budget may only lower the budget. No key, no network."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import pvp  # noqa: E402


class Ledger(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ledger = os.path.join(self.d, "calls.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def live(self, *extra, key="not-a-real-key", urlopen=None):
        argv = ["--live", "--calls-ledger", self.ledger, "--cache-dir", os.path.join(self.d, "c"), "--out", os.path.join(self.d, "o"),
                "--site", os.path.join(self.d, "s"), "--snapshots", os.path.join(self.d, "snap"), "--history", os.path.join(self.d, "h"),
                "--wallets-dir", os.path.join(self.d, "w"), "--no-outside"] + list(extra)
        env = {pvp.KEY_ENV: key} if key else {}
        with mock.patch.dict(os.environ, env, clear=False), redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(pvp, "read_dotenv", return_value={}), \
                mock.patch.object(pvp.urllib.request, "urlopen", side_effect=urlopen or AssertionError("network")):
            if not key:
                os.environ.pop(pvp.KEY_ENV, None)
            rc = pvp.main(argv)
        with open(self.ledger) as f:
            return rc, json.load(f), out.getvalue()

    def test_no_key_writes_zero(self):
        rc, rec, _ = self.live(key="")
        self.assertEqual(rc, 2)
        self.assertEqual(rec["total"], 0)

    def test_rejected_key_is_counted(self):
        err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        rc, rec, out = self.live(urlopen=err)
        self.assertEqual(rc, 1)
        self.assertEqual((rec["main"], rec["pairs"], rec["total"]), (1, 0, 1))
        self.assertIn("CoinGecko calls this run: main 1 + Best pair 0 = 1", out)
        self.assertNotIn("not-a-real-key", out)

    def test_zero_budget_left_makes_no_call(self):
        rc, rec, out = self.live("--daily-budget", "0")
        self.assertEqual(rc, 1)
        self.assertEqual(rec["total"], 0)
        self.assertEqual(rec["daily_budget"], 0)

    def test_daily_budget_cannot_raise_the_constant(self):
        rc, rec, _ = self.live("--daily-budget", "500", key="")
        self.assertEqual(rec["daily_budget"], pvp.DAILY_COINGECKO_BUDGET)

    def test_roles_are_counted_separately(self):
        pvp._TRACKING[0] = True
        try:
            del pvp._LIVE_APIS[:]
            a = pvp.LiveApi("k", self.d)
            b = pvp.LiveApi("k", self.d, role="pairs")
            pvp.LiveApi(None, self.d, offline=True).calls_this_run = 9      # demo/offline: never counted
            a.calls_this_run, b.calls_this_run = 30, 7
            rec = pvp.write_calls_ledger(self.ledger, 56)
        finally:
            pvp._TRACKING[0] = False
            del pvp._LIVE_APIS[:]
        self.assertEqual((rec["main"], rec["pairs"], rec["total"]), (30, 7, 37))

    def test_not_tracked_outside_main(self):
        del pvp._LIVE_APIS[:]
        pvp.LiveApi("k", self.d)            # e.g. blink/server.py: must not accumulate
        self.assertEqual(pvp._LIVE_APIS, [])

    def test_limits_follow_the_budget_left(self):
        self.assertEqual(pvp.main_call_limit(40, 20), 20)
        self.assertEqual(pvp.pairs_call_budget(18, 25, 20), 2)
        self.assertEqual(pvp.pairs_call_budget(20, 25, 20), 0)


class PrivateRpc(unittest.TestCase):
    """The optional SOLANA_RPC_URL secret: used when set, public RPC otherwise, and never shown."""
    KEY_PART = "".join(["01234567", "89abcdef", "0123"])      # made-up, assembled at run time so nothing key-shaped is committed
    URL = "https://rpc.example.invalid/?" + "-".join(["api", "key"]) + "=" + KEY_PART

    def test_default_rpc(self):
        import wallet
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SOLANA_RPC_URL", None)
            self.assertEqual(pvp.default_rpc(), wallet.DEFAULT_RPC)
        for empty in ("", "  \n"):
            with mock.patch.dict(os.environ, {"SOLANA_RPC_URL": empty}):
                self.assertEqual(pvp.default_rpc(), wallet.DEFAULT_RPC)
        with mock.patch.dict(os.environ, {"SOLANA_RPC_URL": self.URL + "\n"}):
            self.assertEqual(pvp.default_rpc(), self.URL)

    def test_the_pairs_fee_reads_use_the_same_rpc(self):
        """The Best pair fee reads (poolfees.py, getMultipleAccounts) get pvp.py's --rpc, whose default is SOLANA_RPC_URL or the public RPC."""
        import argparse
        import inspect
        import poolfees
        import wallet
        src = inspect.getsource(pvp)
        self.assertIn('ap.add_argument("--rpc", default=default_rpc()', src)
        self.assertIn("rpc_url=args.rpc)", src)
        sent = []

        def opener(req, timeout=None):
            sent.append(req.full_url)
            raise urllib.error.URLError("connection to %s refused" % req.full_url)
        for env, want in (({"SOLANA_RPC_URL": self.URL}, self.URL), ({"SOLANA_RPC_URL": ""}, wallet.DEFAULT_RPC)):
            with mock.patch.dict(os.environ, env):
                ap = argparse.ArgumentParser()
                ap.add_argument("--rpc", default=pvp.default_rpc())
                args = ap.parse_args([])
                sent.clear()
                lines = []
                fees, st = poolfees.fetch_fees({"Pool1111111111111111111111111111111111111111": "orca"}, None, 0,
                                               poolfees.rpc_caller(args.rpc, opener=opener), lambda s: None, log=lines.append)
                self.assertEqual(sent, [want])
                self.assertFalse(any(self.KEY_PART[:16] in x for x in lines), lines)

    def test_the_url_is_not_in_an_rpc_error(self):
        import wallet

        def boom(req, timeout=None):
            raise urllib.error.URLError("connection to %s refused" % self.URL)
        rpc = wallet.Rpc(self.URL, opener=boom, sleep=lambda s: None)
        with self.assertRaises(wallet.WalletError) as cm:
            rpc.call("getBalance", ["x"])
        self.assertNotIn(self.KEY_PART[:16], str(cm.exception))
        self.assertNotIn(self.URL, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
