"""Tests for ci/daily_guard.py, the safety checks of the scheduled daily run. No key, no network."""
import importlib.util
import io
import json
import os
import re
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
FAKE_KEY = "CG-not-a-real-key-0001"      # long enough to pass the format check; not a key
# Placeholder RPC URL with a made-up key part, assembled at run time so no key-shaped string is committed.
RPC_KEY_PART = "".join(["01234567", "89abcdef", "0123"])
FAKE_RPC = "https://rpc.example.invalid/?" + "-".join(["api", "key"]) + "=" + RPC_KEY_PART
for _v in ("GITHUB_ACTIONS", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_API_URL"):
    os.environ.pop(_v, None)       # when CI runs these tests, keep them out of the real job's outputs and summary
spec = importlib.util.spec_from_file_location("daily_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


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
        with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY}), \
                mock.patch.object(guard.urllib.request, "urlopen", side_effect=err), \
                mock.patch("sys.stdout", new=io.StringIO()) as out, self.assertRaises(SystemExit) as cm:
            guard.cmd_ping(a)
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("rejected the key", out.getvalue())
        self.assertEqual(guard.read_json(self.led)["ping"], 1)      # counted even though it failed

    def test_ping_refused_with_no_calls_left(self):
        a = mock.Mock(ledger=self.led, left=0)
        with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY}), mock.patch("sys.stdout", new=io.StringIO()), \
                mock.patch.object(guard.urllib.request, "urlopen") as op, self.assertRaises(SystemExit):
            guard.cmd_ping(a)
        op.assert_not_called()

    def test_ping_needs_the_secret(self):
        a = mock.Mock(ledger=self.led, left=57)
        with mock.patch.dict(os.environ, {guard.KEY_ENV: ""}), mock.patch("sys.stdout", new=io.StringIO()), \
                mock.patch.object(guard.urllib.request, "urlopen") as op, self.assertRaises(SystemExit):
            guard.cmd_ping(a)
        op.assert_not_called()


class SecretFormat(unittest.TestCase):
    """A pasted secret with a space or newline fails BEFORE any call (found on re-audit: it made the leak scan match every file)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.led = os.path.join(self.d, "l.json")
        guard.write_json(self.led, {"date": DAY, "ping": 0, "live_allowed": 0, "live_started": False})

    def tearDown(self):
        shutil.rmtree(self.d)

    def ping(self, env, left=57):
        a = mock.Mock(ledger=self.led, left=left)
        clean = {guard.KEY_ENV: "", guard.RPC_ENV: ""}
        with mock.patch.dict(os.environ, dict(clean, **env)), mock.patch("sys.stdout", new=io.StringIO()) as out, \
                mock.patch.object(guard.urllib.request, "urlopen", side_effect=AssertionError("a call was made")) as op:
            try:
                guard.cmd_ping(a)
                code = 0
            except SystemExit as e:
                code = e.code
            except AssertionError:
                code = "called"
        return code, out.getvalue(), op

    def test_newline_or_space_at_either_end_or_inside_fails_before_any_call(self):
        for bad in ("\n" + FAKE_KEY, FAKE_KEY + "\n", " " + FAKE_KEY, FAKE_KEY + " ", FAKE_KEY + "\r\n", FAKE_KEY[:8] + " " + FAKE_KEY[8:], "\t" + FAKE_KEY):
            code, out, op = self.ping({guard.KEY_ENV: bad})
            self.assertEqual(code, 1, repr(bad))
            self.assertIn("re-save the secret without spaces or a newline", out.lower())
            op.assert_not_called()
            self.assertEqual(guard.read_json(self.led)["ping"], 0, "nothing may be counted: no call was made")
            self.assertNotIn("0001", out)                                 # the value is never shown

    def test_too_short_fails_before_any_call(self):
        code, out, op = self.ping({guard.KEY_ENV: "CG-short"})
        self.assertEqual(code, 1)
        self.assertIn("too short", out)
        op.assert_not_called()
        self.assertEqual(guard.read_json(self.led)["ping"], 0)

    def test_a_clean_key_gets_to_the_call(self):
        code, out, op = self.ping({guard.KEY_ENV: FAKE_KEY})
        self.assertEqual(code, "called")                                  # reached urlopen, which the test forbids
        self.assertEqual(guard.read_json(self.led)["ping"], 1)

    def test_optional_rpc_secret(self):
        self.assertEqual(guard.check_secret_formats.__name__, "check_secret_formats")
        with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: ""}):
            self.assertEqual(guard.check_secret_formats(), "public")
        with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: FAKE_RPC}):
            self.assertEqual(guard.check_secret_formats(), "custom")
        for bad in (FAKE_RPC + "\n", FAKE_RPC.replace("https://", "http://"), "rpc.example.invalid/abcdefghijklmnop", "https://x"):
            with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: bad}), mock.patch("sys.stdout", new=io.StringIO()) as out, \
                    self.assertRaises(SystemExit):
                guard.check_secret_formats()
            self.assertNotIn(RPC_KEY_PART[:16], out.getvalue())          # never printed

    def test_ping_says_which_rpc_in_the_output_not_the_address(self):
        out_file = os.path.join(self.d, "out")
        with mock.patch.dict(os.environ, {guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: FAKE_RPC, "GITHUB_OUTPUT": out_file}), \
                mock.patch("sys.stdout", new=io.StringIO()) as out, mock.patch.object(guard.urllib.request, "urlopen", side_effect=AssertionError("x")):
            with self.assertRaises(AssertionError):
                guard.cmd_ping(mock.Mock(ledger=self.led, left=57))
        self.assertIn("rpc=custom", slurp(out_file))
        self.assertNotIn("example.invalid", out.getvalue())


class ScanSecrets(Base):
    def scan(self, env, *extra):
        e = {guard.KEY_ENV: "", guard.RPC_ENV: ""}
        e.update(env)
        return run(["scan-secrets", "--root", self.root] + list(extra), self.root, e)

    def test_clean_tree_passes(self):
        self.assertEqual(self.scan({guard.KEY_ENV: FAKE_KEY})[0], 0)

    def test_a_leaked_key_is_found_and_not_printed(self):
        self.w("docs/leak.txt", "x%sx" % FAKE_KEY)
        rc, out = self.scan({guard.KEY_ENV: FAKE_KEY})
        self.assertEqual(rc, 1)
        self.assertIn("leak.txt", out)
        self.assertNotIn(FAKE_KEY, out)

    def test_a_newline_in_the_value_no_longer_matches_everything(self):
        # the bug: grep -F with "\nKEY\n" matched every line of every file. The scan now strips, and the ping refuses such a secret first.
        rc, out = self.scan({guard.KEY_ENV: "\n" + FAKE_KEY + "\n"})
        self.assertEqual(rc, 0, out)
        self.w("docs/leak.txt", FAKE_KEY)
        self.assertEqual(self.scan({guard.KEY_ENV: "\n" + FAKE_KEY + "\n"})[0], 1)

    def test_empty_or_short_secret_is_refused_not_scanned(self):
        for v in ("", "  \n", "short"):
            rc, out = self.scan({guard.KEY_ENV: v})
            self.assertEqual(rc, 1, repr(v))
            self.assertIn("scan was not run", out)
        rc, out = self.scan({guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: "tiny"})
        self.assertEqual(rc, 1)

    def test_rpc_url_and_its_key_part_are_found(self):
        self.w("docs/a.txt", "see " + RPC_KEY_PART + " here")
        rc, out = self.scan({guard.KEY_ENV: FAKE_KEY, guard.RPC_ENV: FAKE_RPC})
        self.assertEqual(rc, 1)
        self.assertIn("a.txt", out)
        self.assertNotIn(RPC_KEY_PART[:16], out)

    def test_the_log_is_scanned_too_and_git_and_cache_are_skipped(self):
        os.makedirs(self.p(".git"), exist_ok=True)
        self.w(".git/x", FAKE_KEY)
        os.makedirs(self.p("cache_data"), exist_ok=True)
        self.w("cache_data/y", FAKE_KEY)
        self.assertEqual(self.scan({guard.KEY_ENV: FAKE_KEY})[0], 0)
        log = os.path.join(self.root, "live.log")
        with open(log, "w") as f:
            f.write("oops " + FAKE_KEY)
        rc, out = self.scan({guard.KEY_ENV: FAKE_KEY}, "--also", log)
        self.assertEqual(rc, 1)
        self.assertIn("live.log", out)


class PagesCheck(unittest.TestCase):
    def check(self, data=None, exc=None):
        def fetch(url, token):
            if exc:
                raise exc
            return data
        return guard.pages_check("o/r", "tok", "https://api.example.invalid", fetch=fetch)

    def test_main_docs_passes(self):
        self.assertIsNone(self.check({"source": {"branch": "main", "path": "/docs"}, "build_type": "legacy"}))

    def test_other_source_fails_clearly(self):
        for src in ({"branch": "gh-pages", "path": "/"}, {"branch": "main", "path": "/"}, {}, None):
            msg = self.check({"source": src})
            self.assertIn("not set to serve main /docs", msg)

    def test_not_enabled_or_not_allowed(self):
        self.assertIn("Pages is not enabled", self.check(exc=urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b""))))
        self.assertIn("not allowed", self.check(exc=urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b""))))
        self.assertIn("failed", self.check(exc=urllib.error.URLError("down")))

    def test_command_fails_with_the_message_and_no_network(self):
        rc, out = run(["pages-check", "--repo", "o/r"], env_extra={"GITHUB_API_URL": "https://api.github.invalid", "GH_TOKEN": "t",
                                                                  "https_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"})
        self.assertEqual(rc, 1)
        self.assertIn("pages", out.lower())


class Warnings(unittest.TestCase):
    def test_warnings_are_collected_and_listed_even_when_there_are_none(self):
        d = tempfile.mkdtemp()
        summ = os.path.join(d, "s.md")
        env = {"GITHUB_ACTIONS": "true", "RUNNER_TEMP": d, "GITHUB_STEP_SUMMARY": summ}
        self.assertEqual(run(["warnings-summary"], env_extra=env)[0], 0)
        self.assertIn("| Warnings in this run | none |", slurp(summ))
        rc, out = run(["warn", "--msg", "RPC is slow"], env_extra=env)
        self.assertIn("::warning::RPC is slow", out)
        run(["warnings-summary"], env_extra=env)
        self.assertIn("| Warnings in this run | 1: RPC is slow |", slurp(summ))
        shutil.rmtree(d)


class WatchlistNews(Base):
    def entries(self, *addrs):
        return {"entries": [{"address": a, "reason": {"symbol": "S", "looks_like": "USDT"}, "first_flagged_utc": "2026-12-10 11:42"} for a in addrs]}

    def test_new_entries_are_a_warning_and_a_summary_row(self):
        self.w("before.json", json.dumps(self.entries("A", "B")))
        self.w("after.json", json.dumps(self.entries("A", "B", "C")))
        d = tempfile.mkdtemp()
        summ = os.path.join(d, "s.md")
        rc, out = run(["watchlist-news", "--before", self.p("before.json"), "--after", self.p("after.json")], self.root,
                      {"GITHUB_ACTIONS": "true", "RUNNER_TEMP": d, "GITHUB_STEP_SUMMARY": summ})
        self.assertEqual(rc, 0)
        self.assertIn("::warning::A lookalike detected on a published page was pinned to the watchlist: C (S reads as USDT)", out)
        self.assertIn("| Lookalike watchlist | 3 entries, 1 new |", slurp(summ))
        shutil.rmtree(d)

    def test_a_rebuild_that_drops_a_mint_is_refused(self):
        self.w("before.json", json.dumps(self.entries("A", "B")))
        self.w("after.json", json.dumps(self.entries("A", "C")))
        rc, out = run(["watchlist-news", "--before", self.p("before.json"), "--after", self.p("after.json")], self.root)
        self.assertEqual(rc, 1)
        self.assertIn("would have removed 1 pinned mint", out)

    def test_no_change_is_quiet(self):
        self.w("before.json", json.dumps(self.entries("A")))
        rc, out = run(["watchlist-news", "--before", self.p("before.json"), "--after", self.p("before.json")], self.root)
        self.assertEqual(rc, 0)
        self.assertNotIn("WARN", out)


class BranchCheck(unittest.TestCase):
    def check(self, body=None, exc=None):
        import io as _io
        class R(_io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *e): return False
        def fake(req, timeout=None):
            if exc:
                raise exc
            return R(json.dumps(body).encode())
        with mock.patch.object(guard.urllib.request, "urlopen", side_effect=fake):
            return guard.branch_protection("o/r", "t", "https://api.example.invalid")

    def test_protected_is_a_warning_not_a_failure(self):
        state, msg = self.check({"protected": True})
        self.assertEqual(state, "protected")
        self.assertIn("dry run does not test branch protection", msg)
        d = tempfile.mkdtemp()
        with mock.patch.object(guard, "branch_protection", return_value=(state, msg)), mock.patch("sys.stdout", new=io.StringIO()) as out:
            guard.cmd_branch_check(mock.Mock(repo="o/r"))          # no SystemExit
        self.assertIn("WARN", out.getvalue())
        shutil.rmtree(d)

    def test_unprotected_and_unknown(self):
        self.assertEqual(self.check({"protected": False})[0], "unprotected")
        self.assertEqual(self.check({})[0], "unknown")
        self.assertEqual(self.check(exc=urllib.error.URLError("down"))[0], "unknown")


class WatchlistKeep(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.before, self.after = os.path.join(self.d, "b.json"), os.path.join(self.d, "a.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def doc(self, entries, runs=10):
        return {"about": "x", "published_runs": [{"generated": "g%d" % i} for i in range(runs)], "other_sources": {"n": runs}, "entries": entries}

    def entry(self, addr, **kw):
        e = {"address": addr, "last_flagged_utc": "2026-12-09 17:23", "flagged_on": ["2026-12-09"], "published_runs_flagged": 9,
             "published_runs_total": 10, "last_flagged_commit": "a7e2669", "source": "s", "dropped_out": None, "why": "w"}
        e.update(kw)
        return e

    def keep(self, before, after):
        for p, d in ((self.before, before), (self.after, after)):
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            guard.cmd_watchlist_keep(mock.Mock(before=self.before, after=self.after))
        with open(self.after, encoding="utf-8") as f:
            return json.load(f), out.getvalue()

    def test_bookkeeping_only_change_restores_the_committed_file(self):
        b = self.doc([self.entry("A")])
        a = self.doc([self.entry("A", published_runs_total=12, last_flagged_commit="ffffff0", source="docs/index.html at ffffff0",
                                 dropped_out="2026-12-11 05:40 UTC (ffffff0): not among the top 60 tokens by volume")], runs=12)
        got, out = self.keep(b, a)
        self.assertEqual(got, b)
        self.assertIn("bookkeeping", out)

    def test_new_top_sizes_is_bookkeeping_but_top_run_counts_are_content(self):
        b = self.doc([self.entry("A", top_sizes=[56, 60], in_top_runs=9, outside_top_runs=[])])
        a = self.doc([self.entry("A", top_sizes=[56, 57, 60], in_top_runs=9, outside_top_runs=[])], runs=11)
        got, out = self.keep(b, a)
        self.assertEqual(got, b)
        for a in (self.doc([self.entry("A", top_sizes=[56, 60], in_top_runs=10, outside_top_runs=[])]),
                  self.doc([self.entry("A", top_sizes=[56, 60], in_top_runs=9, outside_top_runs=["2026-12-12 05:40"])])):
            got, out = self.keep(b, a)
            self.assertEqual(got, a)
            self.assertIn("content changed", out)

    def test_a_reflag_or_a_new_mint_keeps_the_rebuilt_file(self):
        b = self.doc([self.entry("A")])
        for a in (self.doc([self.entry("A", last_flagged_utc="2026-12-12 05:40", flagged_on=["2026-12-09", "2026-12-12"])]),
                  self.doc([self.entry("A"), self.entry("B")])):
            got, out = self.keep(b, a)
            self.assertEqual(got, a)
            self.assertIn("content changed", out)


class FeeRpc(unittest.TestCase):
    def test_reads_the_count_from_the_log_and_writes_its_own_row(self):
        d = tempfile.mkdtemp()
        log, summ = os.path.join(d, "live.log"), os.path.join(d, "s.md")
        with open(log, "w") as f:
            f.write("Best pair: 20 tokens\nPool fees: 3 Solana RPC calls (getMultipleAccounts; not CoinGecko calls)\n")
        rc, out = run(["fee-rpc", "--log", log], env_extra={"GITHUB_STEP_SUMMARY": summ})
        self.assertEqual(rc, 0)
        self.assertIn("Pool-fee Solana RPC calls by this run: 3", out)
        self.assertIn("| Pool-fee Solana RPC calls by this run | 3 (getMultipleAccounts, cap 8 per run; not counted in the CoinGecko budget) |", slurp(summ))
        shutil.rmtree(d)

    def test_no_log_is_not_recorded_and_never_fails(self):
        rc, out = run(["fee-rpc", "--log", "/nonexistent/live.log"])
        self.assertEqual(rc, 0)
        self.assertIn("unknown", out)

    def test_best_pair_summary_line_and_skipped_pairs(self):
        self.assertEqual(guard.fee_rpc_calls("Best pair: 20 tokens (0 left out for lack of an eligible pool), 20 CoinGecko calls made, pool fee Solana RPC calls: 0, Jupiter quotes: 20\n"),
                         (0, "no fee read was made"))
        self.assertEqual(guard.fee_rpc_calls("Best pair: 20 tokens (0 left out ...), pool fee Solana RPC calls: 3, Jupiter quotes: 20\n"), (3, None))
        n, note = guard.fee_rpc_calls("Best pair: skipped, the combined daily CoinGecko budget of 57 calls is used up\n")
        self.assertEqual(n, 0)
        self.assertIn("skipped or failed", note)
        self.assertEqual(guard.fee_rpc_calls("Pool fees: 2 Solana RPC calls\nPool fees: 3 Solana RPC calls\n"), (3, None))

    def test_above_the_cap_is_a_warning(self):
        d = tempfile.mkdtemp()
        log = os.path.join(d, "live.log")
        with open(log, "w") as f:
            f.write("Pool fees: 9 Solana RPC calls (getMultipleAccounts; not CoinGecko calls)\n")
        rc, out = run(["fee-rpc", "--log", log])
        self.assertEqual(rc, 0)
        self.assertIn("above the cap of 8", out)
        shutil.rmtree(d)

    def test_the_cap_matches_poolfees(self):
        sys.path.insert(0, HERE)
        import poolfees
        self.assertEqual(guard.FEE_RPC_CAP, poolfees.FEE_MAX_CALLS)


class ReadmeCounts(unittest.TestCase):
    """The README states how many tests there are; this keeps the stated numbers equal to the real ones."""

    def count(self, path):
        loader = unittest.TestLoader()
        suite = loader.discover(os.path.dirname(path), pattern=os.path.basename(path))
        return suite.countTestCases()

    def test_readme_states_the_real_test_counts(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        mk = open(os.path.join(HERE, "Makefile"), encoding="utf-8").read()
        block = mk[mk.index("\ntest:"):]
        block = block[:block.index("\n\n")]
        files = re.findall(r"tests/(test_\w+\.py)", block)
        total = sum(self.count(os.path.join(HERE, "tests", f)) for f in files)
        guard = self.count(os.path.join(HERE, "tests", "test_daily_guard.py"))
        m = re.search(r"# (\d+) Python unit tests", readme)
        g = re.search(r"the (\d+) tests of ci/daily_guard\.py", readme)
        self.assertIsNotNone(m); self.assertIsNotNone(g)
        self.assertEqual(int(m.group(1)), total, "README 'Python unit tests' is out of date")
        self.assertEqual(int(g.group(1)), guard, "README guard test count is out of date")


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

    def test_skipped_main_pool_check_and_failed_best_pair_parts_warn(self):
        self.write_outputs()
        self.w("live.log", "Main-pool check skipped for USDT: not enough call budget left.\n"
                           "Best pair: the composition check failed (TypeError at pairs.py:481 in verify_composition); the half-of-pool-value figures are kept.\n"
                           "Best pair: the pool fee step failed (TypeError at pairs.py:410 in refinish); fees from the pool names or the assumption are used.\n")
        rc, out = run(["sanity", "--date", DAY, "--log", self.p("live.log")], self.root)
        self.assertEqual(rc, 0, out)                                        # a warning, never a failure: the page is still published
        self.assertIn("Main-pool check skipped for USDT", out)
        self.assertIn("A part of the Best pair run failed today", out)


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


class DerivedBeforeTests(unittest.TestCase):
    """f11: the pre-run tests check that the committed README findings block and docs/blink-data.json are what today's code derives from
    the committed page. A merge that changes that code (wording, fields) would fail them on the next scheduled run, so the workflow
    rebuilds both (rerender.py --derived, no network, page untouched) right before the pre-run `make test`, after the watchlist rebuild."""

    def test_rerender_derived_runs_before_the_pre_run_tests(self):
        with open(os.path.join(HERE, "ci", "daily.yml"), encoding="utf-8") as f:
            wf = f.read()
        step = wf[wf.index("- name: Code checks and tests"):]
        step = step[:step.index("\n      - name:")]
        derived = step.index("python3 rerender.py --derived docs/index.html")
        self.assertLess(derived, step.index("make test"))
        self.assertLess(wf.index("- name: Rebuild the lookalike watchlist"), wf.index("- name: Code checks and tests"))
        # and the files it rewrites are among those the run commits
        commit = wf[wf.index("git add -A --"):].split("\n")[0]
        for path in ("README.md", "docs"):
            self.assertIn(" " + path, commit)


class GoLiveChecklist(unittest.TestCase):
    def test_setup_includes_the_worker_redeploy(self):
        # f11: worker/src changes reach the live Blink only through a deploy; the go-live steps must say so
        with open(os.path.join(HERE, "SETUP-SECRET.md"), encoding="utf-8") as f:
            setup = f.read()
        self.assertIn("## 5. Redeploy the Worker", setup)
        self.assertIn("npx wrangler deploy", setup)


class Paths(Base):
    def setUp(self):
        super().setUp()
        self.commit_base()

    def test_outputs_only(self):
        self.w("history/2026-12-12.csv", "a\n")
        self.w("README.md", "x")
        self.assertEqual(run(["paths"], self.root)[0], 0)

    def test_the_pinned_watchlist_is_a_daily_output(self):
        self.w("lookalike_watchlist.json", "{}")
        self.assertEqual(run(["paths"], self.root)[0], 0)

    def test_code_change_refused(self):
        with open(self.p("pvp.py"), "a") as f:
            f.write("\n# changed\n")
        rc, out = run(["paths"], self.root)
        self.assertEqual(rc, 1)
        self.assertIn("pvp.py", out)


if __name__ == "__main__":
    unittest.main()
