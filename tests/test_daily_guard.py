"""Tests for ci/daily_guard.py, the safety checks of the scheduled daily run. No key, no network."""
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(HERE, "ci", "daily_guard.py")
DAY = "2026-12-11"
for _v in ("GITHUB_ACTIONS", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_API_URL"):
    os.environ.pop(_v, None)       # when CI runs these tests, keep them out of the real job's outputs and summary
spec = importlib.util.spec_from_file_location("daily_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def run(args, root=None, env_extra=None):
    env = dict(os.environ)
    env.pop("GITHUB_ACTIONS", None)
    env.pop("GITHUB_OUTPUT", None)
    env.pop("GITHUB_STEP_SUMMARY", None)
    if root:
        env["PVP_ROOT"] = root
    env.update(env_extra or {})
    p = subprocess.run([sys.executable, GUARD] + args, capture_output=True, text=True, env=env, cwd=root or HERE)
    return p.returncode, p.stdout + p.stderr


def page(mode="live", generated=DAY + " 05:40", rows=60, trust=12, r429=0):
    t = {"t%d" % i: {"mint": "t%d" % i} for i in range(trust)}
    for i in range(min(r429, trust)):
        t["t%d" % i]["error_rpc_holders"] = "RPC getTokenLargestAccounts failed: HTTP 429"
    data = {"rows": [{"address": "m%d" % i} for i in range(rows)], "trust": t,
            "meta": {"mode": mode, "generated": generated, "trust_checked": trust}}
    return '<html><script id="d" type="application/json">%s</script></html>' % json.dumps(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        shutil.copy(os.path.join(HERE, "pvp.py"), self.root)
        for d in ("docs", "history", "snapshots", "wallets"):
            os.makedirs(os.path.join(self.root, d))
        self.write_outputs()

    def tearDown(self):
        shutil.rmtree(self.root)

    def w(self, rel, text):
        with open(os.path.join(self.root, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def p(self, rel):
        return os.path.join(self.root, rel)

    def write_outputs(self, n=60, mode="live", generated=DAY + " 05:40", trust=12, r429=0, day=DAY, reserve=1.0):
        self.w("snapshots/%s.json" % day, json.dumps({"m%d" % i: {"reserve": reserve * (i + 1), "valuation": 2} for i in range(n)}))
        self.w("history/%s.csv" % day, "address,price\n" + "".join("m%d,1\n" % i for i in range(n)))
        self.w("docs/index.html", page(mode, generated, n, trust, r429))
        self.w("docs/blink-data.json", "{}")

    def git(self, *a):
        subprocess.run(["git"] + list(a), cwd=self.root, check=True, capture_output=True)

    def commit_base(self):
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")


class Preflight(Base):
    CMD = ("python3 pvp.py --live --include-trending --max-calls 40 --daily-budget 56 --calls-ledger /tmp/x.json "
           "--proxy-url https://example.invalid")

    def pf(self, cmd, allowed="56"):
        return run(["preflight", "--budget", "57", "--main-max-calls", "40", "--allowed", allowed, "--make-cmd", cmd])

    def test_ok(self):
        rc, out = self.pf(self.CMD)
        self.assertEqual(rc, 0, out)

    def test_last_max_calls_wins(self):
        rc, out = self.pf(self.CMD + " --max-calls 80")
        self.assertEqual(rc, 1)
        self.assertIn("80", out)

    def test_daily_budget_above_what_is_left(self):
        rc, out = self.pf(self.CMD, allowed="20")
        self.assertEqual(rc, 1)
        self.assertIn("--daily-budget", out)

    def test_no_ledger_refused(self):
        self.assertEqual(self.pf(self.CMD.replace("--calls-ledger /tmp/x.json", ""))[0], 1)

    def test_missing_max_calls(self):
        self.assertEqual(self.pf("python3 pvp.py --live --daily-budget 5 --calls-ledger x")[0], 1)

    def test_wallet_refused(self):
        self.assertEqual(self.pf(self.CMD + " --wallet abc")[0], 1)

    def test_clamp_above_budget(self):
        self.assertEqual(run(["preflight", "--budget", "57", "--main-max-calls", "80"])[0], 1)

    def test_budget_constant_above_workflow_budget(self):
        self.assertEqual(run(["preflight", "--budget", "50", "--main-max-calls", "40"])[0], 1)


class FakeGitHub:
    """Answers the three GitHub API calls of calls_today() from a dict."""

    def __init__(self, runs, artifacts, jobs=None, fail_on=None):
        self.runs, self.artifacts, self.jobs, self.fail_on = runs, artifacts, jobs or {}, fail_on

    def __call__(self, url, token):
        if self.fail_on and self.fail_on in url:
            raise guard.Unknown("GitHub API request failed (URLError)")
        if "/workflows/" in url:
            return {"total_count": len(self.runs), "workflow_runs": self.runs}
        rid = int(url.split("/runs/")[1].split("/")[0])
        if "/artifacts" in url:
            a = [{"name": n} for n in self.artifacts.get(rid, [])]
            return {"total_count": len(a), "artifacts": a}
        return {"jobs": self.jobs.get(rid, [])}


def r(rid, status="completed", created=DAY + "T05:40:00Z"):
    return {"id": rid, "status": status, "created_at": created}


class PerDayBudget(unittest.TestCase):
    def today(self, fake, run_id=99):
        return guard.calls_today(DAY, "o/r", "daily.yml", run_id, "t", fetch=fake)

    def test_first_run_of_the_day(self):
        self.assertEqual(self.today(FakeGitHub([r(99, "in_progress")], {}))[0], 0)

    def test_failed_morning_run_counts(self):
        fake = FakeGitHub([r(1), r(99, "in_progress")], {1: ["cg-calls-%s-a1-n21" % DAY]})
        self.assertEqual(self.today(fake)[0], 21)

    def test_earlier_attempts_of_this_run_count(self):
        fake = FakeGitHub([r(99, "in_progress")], {99: ["cg-calls-%s-a1-n30" % DAY]})
        self.assertEqual(self.today(fake)[0], 30)

    def test_yesterdays_counts_ignored(self):
        fake = FakeGitHub([r(1, created="2026-12-10T07:47:00Z")], {1: ["cg-calls-2026-12-10-a1-n53"]})
        self.assertEqual(self.today(fake)[0], 0)

    def test_run_across_midnight_counts_for_today(self):
        fake = FakeGitHub([r(1, created="2026-12-10T23:59:00Z")], {1: ["cg-calls-%s-a1-n5" % DAY]})
        self.assertEqual(self.today(fake)[0], 5)

    def test_unknown_count_is_fail_safe(self):
        fake = FakeGitHub([r(1)], {1: ["cg-calls-%s-a1-nunknown" % DAY]})
        with self.assertRaises(guard.Unknown):
            self.today(fake)

    def test_missing_artifact_after_steps_ran_is_fail_safe(self):
        fake = FakeGitHub([r(1)], {}, jobs={1: [{"steps": [{"name": "Set up job"}]}]})
        with self.assertRaises(guard.Unknown):
            self.today(fake)

    def test_cancelled_before_start_counts_zero(self):
        fake = FakeGitHub([r(1)], {}, jobs={1: [{"steps": []}]})
        self.assertEqual(self.today(fake)[0], 0)

    def test_queued_run_counts_zero(self):
        self.assertEqual(self.today(FakeGitHub([r(1, "queued")], {}))[0], 0)

    def test_other_run_in_progress_is_fail_safe(self):
        with self.assertRaises(guard.Unknown):
            self.today(FakeGitHub([r(1, "in_progress")], {}))

    def test_api_failure_is_fail_safe(self):
        with self.assertRaises(guard.Unknown):
            self.today(FakeGitHub([r(1)], {}, fail_on="/artifacts"))

    def test_budget_read_command_fails_safe_without_network(self):
        rc, out = run(["budget-read", "--date", DAY, "--repo", "o/r", "--workflow", "daily.yml", "--run-id", "1", "--budget", "57"],
                      env_extra={"GH_TOKEN": "x", "GITHUB_API_URL": "https://api.github.invalid", "HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"})
        self.assertEqual(rc, 1)
        self.assertIn("no CoinGecko call", out.replace("makes no", "no"))


class Ledger(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.led, self.pvp = os.path.join(self.d, "l.json"), os.path.join(self.d, "p.json")
        guard.write_json(self.led, {"date": DAY, "ping": 1, "live_allowed": 0, "live_started": False})

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_ping_only(self):
        self.assertEqual(guard.ledger_total(self.led, self.pvp), (1, None))

    def test_live_with_count(self):
        guard.write_json(self.led, {"date": DAY, "ping": 1, "live_allowed": 56, "live_started": True})
        guard.write_json(self.pvp, {"date": DAY, "main": 30, "pairs": 0, "total": 30})
        self.assertEqual(guard.ledger_total(self.led, self.pvp), (31, 30))

    def test_live_without_count_counts_full_allowance(self):
        guard.write_json(self.led, {"date": DAY, "ping": 1, "live_allowed": 56, "live_started": True})
        self.assertEqual(guard.ledger_total(self.led, self.pvp), (57, None))

    def test_ping_bad_key_is_counted_and_fails(self):
        guard.write_json(self.led, {"date": DAY, "ping": 0, "live_allowed": 0, "live_started": False})
        err = urllib.error.HTTPError(guard.PING_URL, 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        a = mock.Mock(ledger=self.led, left=57)
        with mock.patch.dict(os.environ, {guard.KEY_ENV: "not-a-real-key"}), \
                mock.patch.object(guard.urllib.request, "urlopen", side_effect=err), \
                mock.patch("sys.stdout", new=io.StringIO()) as out, self.assertRaises(SystemExit) as cm:
            guard.cmd_ping(a)
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("rejected the key", out.getvalue())
        self.assertEqual(guard.read_json(self.led)["ping"], 1)      # counted even though it failed

    def test_ping_refused_with_no_calls_left(self):
        a = mock.Mock(ledger=self.led, left=0)
        with mock.patch.dict(os.environ, {guard.KEY_ENV: "k"}), mock.patch("sys.stdout", new=io.StringIO()), \
                mock.patch.object(guard.urllib.request, "urlopen") as op, self.assertRaises(SystemExit):
            guard.cmd_ping(a)
        op.assert_not_called()

    def test_ping_needs_the_secret(self):
        a = mock.Mock(ledger=self.led, left=57)
        with mock.patch.dict(os.environ, {guard.KEY_ENV: ""}), mock.patch("sys.stdout", new=io.StringIO()), \
                mock.patch.object(guard.urllib.request, "urlopen") as op, self.assertRaises(SystemExit):
            guard.cmd_ping(a)
        op.assert_not_called()


class Calls(Base):
    def calls(self, total, used, allowed):
        guard.write_json(self.p("p.json"), {"date": DAY, "main": total, "pairs": 0, "total": total})
        return run(["calls", "--pvp-ledger", self.p("p.json"), "--used", str(used), "--ping", "1",
                    "--allowed", str(allowed), "--budget", "57"])

    def test_within_day_budget(self):
        rc, out = self.calls(30, 21, 35)
        self.assertEqual(rc, 0, out)
        self.assertIn("= 52 of 57", out)

    def test_over_day_budget(self):
        rc, out = self.calls(40, 21, 40)
        self.assertEqual(rc, 1)
        self.assertIn("62", out)

    def test_over_allowance(self):
        self.assertEqual(self.calls(36, 0, 35)[0], 1)

    def test_no_count_fails(self):
        self.assertEqual(run(["calls", "--pvp-ledger", self.p("none.json"), "--used", "0", "--ping", "1",
                              "--allowed", "56", "--budget", "57"])[0], 1)


class Validate(Base):
    def test_ok(self):
        rc, out = run(["validate", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)

    def test_partial_snapshot(self):
        self.write_outputs(n=12)
        rc, out = run(["validate", "--date", DAY], self.root)
        self.assertEqual(rc, 1)
        self.assertIn("partial", out)

    def test_missing_snapshot(self):
        os.remove(self.p("snapshots/%s.json" % DAY))
        self.assertEqual(run(["validate", "--date", DAY], self.root)[0], 1)

    def test_bad_json(self):
        self.w("snapshots/%s.json" % DAY, "{not json")
        self.assertEqual(run(["validate", "--date", DAY], self.root)[0], 1)

    def test_demo_page_refused(self):
        self.write_outputs(mode="demo")
        self.assertEqual(run(["validate", "--date", DAY], self.root)[0], 1)

    def test_stale_page_refused(self):
        self.write_outputs(generated="2026-12-10 05:40")
        self.assertEqual(run(["validate", "--date", DAY], self.root)[0], 1)

    def test_pairs_carried_forward_is_a_warning(self):
        self.w("docs/pairs.json", json.dumps({"generated": "2026-12-10 05:41", "tokens": [{}] * 20}))
        rc, out = run(["validate", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)
        self.assertIn("carried forward", out)

    def test_pairs_bad_json(self):
        self.w("docs/pairs.json", "[")
        self.assertEqual(run(["validate", "--date", DAY], self.root)[0], 1)

    def test_stamp(self):
        self.assertEqual(run(["stamp"], self.root)[1].strip(), DAY + " 05:40")


class Sanity(Base):
    def setUp(self):
        super().setUp()
        self.write_outputs(day="2026-12-10", generated="2026-12-10 05:40", trust=12)   # yesterday, published
        self.commit_base()

    def test_normal_day(self):
        self.write_outputs(trust=11)
        rc, out = run(["sanity", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("WARN", out)

    def test_moderate_trust_drop_warns(self):
        self.write_outputs(trust=9)
        rc, out = run(["sanity", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)
        self.assertIn("Trust checks fell from 12 to 9", out)

    def test_big_trust_drop_fails(self):
        self.write_outputs(trust=5)
        rc, out = run(["sanity", "--date", DAY], self.root)
        self.assertEqual(rc, 1)
        self.assertIn("below half", out)

    def test_rate_limited_rpc_warns(self):
        self.write_outputs(trust=12, r429=3)
        rc, out = run(["sanity", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)
        self.assertIn("HTTP 429", out)

    def test_liquidity_jump_warns(self):
        self.write_outputs(reserve=1000.0)
        rc, out = run(["sanity", "--date", DAY], self.root)
        self.assertEqual(rc, 0, out)
        self.assertIn("Median liquidity", out)

    def test_log_degradation_warns(self):
        self.write_outputs()
        self.w("live.log", "Rate limited (429). Waiting 10s...\nBest pair: the pairs run failed (PvpError) after 3 CoinGecko calls\n")
        rc, out = run(["sanity", "--date", DAY, "--log", self.p("live.log")], self.root)
        self.assertEqual(rc, 0, out)
        self.assertIn("rate-limited this run 1", out)
        self.assertIn("Best pair run failed", out)


class WorkflowMatch(Base):
    def test_paste_with_crlf_and_trailing_spaces_matches(self):
        with open(os.path.join(HERE, "ci", "daily.yml"), encoding="utf-8") as f:
            src = f.read()
        self.w("pasted.yml", src.replace("\n", "  \r\n") + "\n\n")
        rc, out = run(["workflow-match", "--running", self.p("pasted.yml"), "--reviewed", os.path.join(HERE, "ci", "daily.yml")])
        self.assertEqual(rc, 0, out)

    def test_edited_copy_refused(self):
        with open(os.path.join(HERE, "ci", "daily.yml"), encoding="utf-8") as f:
            src = f.read()
        self.w("pasted.yml", src.replace('DAILY_BUDGET: "57"', 'DAILY_BUDGET: "99"'))
        rc, out = run(["workflow-match", "--running", self.p("pasted.yml"), "--reviewed", os.path.join(HERE, "ci", "daily.yml")])
        self.assertEqual(rc, 1)
        self.assertIn("first difference at line", out)

    def test_missing_workflow_refused(self):
        self.assertEqual(run(["workflow-match", "--running", self.p("none.yml"), "--reviewed", os.path.join(HERE, "ci", "daily.yml")])[0], 1)


class Paths(Base):
    def setUp(self):
        super().setUp()
        self.commit_base()

    def test_outputs_only(self):
        self.w("history/2026-12-12.csv", "a\n")
        self.w("README.md", "x")
        self.assertEqual(run(["paths"], self.root)[0], 0)

    def test_code_change_refused(self):
        with open(self.p("pvp.py"), "a") as f:
            f.write("\n# changed\n")
        rc, out = run(["paths"], self.root)
        self.assertEqual(rc, 1)
        self.assertIn("pvp.py", out)


if __name__ == "__main__":
    unittest.main()
