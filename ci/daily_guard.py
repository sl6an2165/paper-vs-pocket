#!/usr/bin/env python3
"""Safety checks for the scheduled daily run (.github/workflows/daily.yml). Standard library only.

Every subcommand exits 0 when its check passes and 1, with a plain message, when it fails, so the workflow stops before
anything is committed. Nothing here prints the CoinGecko key.

Per-day CoinGecko budget (57 calls across ALL of a day's runs):
  ledger-init   write this run's ledger (0 calls) before any CoinGecko step
  budget-read   today's calls so far, from the call-count artifacts of today's runs (GitHub Actions API); fail safe:
                if any count cannot be read, exit 1 and the run makes no CoinGecko call
  ping          test the key with one /ping call, recorded in the ledger BEFORE it is sent
  live-start    record the calls the live run is allowed before it starts (counted in full if the run dies without a count)
  ledger-final  this run's total: ping + the live run's own count (pvp.py --calls-ledger), or its full allowance if unknown
Checks:
  preflight     pvp.py budget constants and the exact `make live` command (make -n) before any call
  calls         the live run's own count is within what it was allowed, and the day total within the budget
  validate      today's outputs are complete and from a live run (never commit a partial snapshot)
  sanity        day-over-day comparison with the last published page: trust-check count, rows, overlap, reserves, RPC errors
  paths         only daily-output files changed
  workflow-match  the running .github/workflows/daily.yml is the reviewed ci/daily.yml
  stamp         the page's "generated" stamp (to confirm the live site updated)
"""
import argparse
import ast
import csv
import json
import math
import os
import re
import shlex
import statistics
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.environ.get("PVP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # PVP_ROOT: tests only
ALLOWED_PREFIXES = ("README.md", "docs/", "history/", "snapshots/", "wallets/")
ARTIFACT_RE = re.compile(r"^cg-calls-(\d{4}-\d{2}-\d{2})-a(\d+)-n(\d+|unknown)$")
PING_URL = "https://api.coingecko.com/api/v3/ping"
KEY_ENV, KEY_HEADER = "COINGECKO_DEMO_API_KEY", "x-cg-demo-api-key"

# Day-over-day thresholds (see AUTOMATION.md). Trust checks: up to 15 tokens a day, 11 to 15 seen on 7-10 Dec 2026, largest
# normal day-to-day change -4. A drop of 3 or more is a warning; losing half or more fails the run, because the trust meter
# would then score most tokens without their on-chain checks.
TRUST_WARN_DROP = 3
TRUST_FAIL_RATIO = 0.5
RPC_429_WARN = 2          # trust entries whose RPC read hit HTTP 429 (1 on every day so far)
OVERLAP_WARN = 8          # tokens shared with the previous snapshot (16 to 34 seen); fewer = the token list itself looks wrong
RESERVE_RATIO_WARN = (0.5, 2.0)   # median day-over-day reserve ratio of shared tokens (0.977 to 1.031 seen)
ROWS_WARN_DROP = 10


class Unknown(Exception):
    """Today's call count cannot be established."""


def is_ci():
    return bool(os.environ.get("GITHUB_ACTIONS"))


def fail(msg):
    print("::error::" + msg if is_ci() else "FAIL: " + msg)
    sys.exit(1)


def warn(msg, warnings=None):
    print("::warning::" + msg if is_ci() else "WARN: " + msg)
    if warnings is not None:
        warnings.append(msg)


def ok(msg):
    print("OK: " + msg)


def gh_output(**kv):
    p = os.environ.get("GITHUB_OUTPUT")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write("%s=%s\n" % (k, v))


def summary(line):
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


# ------------------------------------------------------------------ per-day budget
def fetch_json(url, token):
    """GET a GitHub API URL. Any failure is Unknown (fail safe)."""
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "paper-vs-pocket-daily",
                                               "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unknown("GitHub API request failed (%s)" % type(e).__name__)


def calls_today(day, repo, workflow, run_id, token, fetch=fetch_json, api="https://api.github.com"):
    """-> (calls already made today by this workflow's runs, per-run notes). Raises Unknown when any run that may have
    called CoinGecko today has no readable count."""
    since = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    runs = fetch("%s/repos/%s/actions/workflows/%s/runs?created=%%3E%%3D%sT00:00:00Z&per_page=100" % (api, repo, workflow, since), token)
    lst = runs.get("workflow_runs")
    if lst is None or runs.get("total_count", 0) > len(lst):
        raise Unknown("could not list all of today's runs")
    used, notes = 0, []
    for run in lst:
        rid = int(run["id"])
        created_today = str(run.get("created_at", "")).startswith(day)
        arts = fetch("%s/repos/%s/actions/runs/%d/artifacts?per_page=100" % (api, repo, rid), token)
        if arts.get("artifacts") is None or arts.get("total_count", 0) > len(arts["artifacts"]):
            raise Unknown("could not list the artifacts of run %d" % rid)
        mine = [ARTIFACT_RE.match(a.get("name", "")) for a in arts["artifacts"]]
        mine = [m for m in mine if m]
        if any(m.group(3) == "unknown" for m in mine if m.group(1) == day):
            raise Unknown("run %d recorded an unknown call count" % rid)
        n = sum(int(m.group(3)) for m in mine if m.group(1) == day)
        used += n
        if n:
            notes.append("run %d: %d" % (rid, n))
        if rid == run_id or not created_today or mine:
            continue
        status = run.get("status")
        if status in ("queued", "pending", "waiting", "requested"):
            continue                       # has not started: no calls
        if status != "completed":
            raise Unknown("run %d is %s and has no call count yet" % (rid, status))
        jobs = fetch("%s/repos/%s/actions/runs/%d/jobs?per_page=100" % (api, repo, rid), token).get("jobs")
        if jobs is None:
            raise Unknown("could not read the jobs of run %d" % rid)
        if all(not j.get("steps") for j in jobs):
            continue                       # cancelled or skipped before any step ran: no calls
        raise Unknown("run %d finished without a call-count artifact" % rid)
    return used, notes


def cmd_budget_read(a):
    token = os.environ.get("GH_TOKEN", "")
    try:
        used, notes = calls_today(a.date, a.repo, a.workflow, a.run_id, token,
                                  api=os.environ.get("GITHUB_API_URL", "https://api.github.com"))   # set by GitHub on every runner
    except Unknown as e:
        summary("| CoinGecko calls today | could not be read: %s; no CoinGecko call made |" % e)
        fail("Today's CoinGecko call count could not be read (%s). To stay within the daily budget this run makes no "
             "CoinGecko call. Re-run later; if it persists, check Actions > the earlier runs' artifacts." % e)
    left = max(0, a.budget - used)
    gh_output(used=used, left=left)
    summary("| CoinGecko calls today before this run | %d of %d (%s) |" % (used, a.budget, ", ".join(notes) or "no earlier run"))
    ok("CoinGecko calls already made today: %d of %d; %d left." % (used, a.budget, left))


def cmd_ledger_init(a):
    write_json(a.ledger, {"date": a.date, "ping": 0, "live_allowed": 0, "live_started": False})
    ok("ledger started for %s (0 calls)." % a.date)


def cmd_ping(a):
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        fail("The repository secret %s is not set. See SETUP-SECRET.md." % KEY_ENV)
    if a.left < 1:
        fail("No CoinGecko calls left today, so the key cannot be tested without going over the daily budget.")
    led = read_json(a.ledger)
    led["ping"] = led.get("ping", 0) + 1          # counted before it is sent
    write_json(a.ledger, led)
    req = urllib.request.Request(PING_URL, headers={KEY_HEADER: key, "accept": "application/json", "user-agent": "paper-vs-pocket/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.loads(r.read().decode("utf-8"))
        if "gecko_says" not in body:
            fail("CoinGecko /ping answered without the expected reply.")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            fail("CoinGecko rejected the key (HTTP %d). Replace the %s secret (SETUP-SECRET.md)." % (e.code, KEY_ENV))
        fail("CoinGecko /ping failed (HTTP %d)." % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        fail("CoinGecko /ping failed (%s)." % type(e).__name__)
    gh_output(left_after_ping=a.left - 1)
    summary("| Key check | CoinGecko /ping OK (1 call) |")
    ok("CoinGecko accepted the key (1 call).")


def cmd_live_start(a):
    led = read_json(a.ledger)
    led["live_started"], led["live_allowed"] = True, a.allowed
    write_json(a.ledger, led)
    ok("live run allowed %d CoinGecko calls." % a.allowed)


def ledger_total(ledger, pvp_ledger):
    """-> (total, live_calls or None). Unknown live count = its full allowance (counted as spent)."""
    led = read_json(ledger)
    live = None
    if led.get("live_started"):
        try:
            rec = read_json(pvp_ledger)
            if rec.get("date") == led.get("date") and isinstance(rec.get("total"), int):
                live = rec["total"]
        except (OSError, ValueError):
            live = None
        spent = live if live is not None else int(led.get("live_allowed", 0))
    else:
        spent = 0
    return int(led.get("ping", 0)) + spent, live


def cmd_ledger_final(a):
    try:
        total, live = ledger_total(a.ledger, a.pvp_ledger)
    except (OSError, ValueError, KeyError, TypeError):
        print("unknown")
        return
    if live is None and read_json(a.ledger).get("live_started"):
        warn("The live run left no call count; its full allowance is counted as spent.")
    print(total)


def cmd_calls(a):
    try:
        rec = read_json(a.pvp_ledger)
    except (OSError, ValueError):
        fail("The live run wrote no call count (%s); the day's total cannot be checked." % a.pvp_ledger)
    day_total = a.used + a.ping + rec["total"]
    summary("| CoinGecko calls | this run: key check %d + main %d + Best pair %d; **day total %d of %d** |"
            % (a.ping, rec["main"], rec["pairs"], day_total, a.budget))
    if rec["total"] > a.allowed:
        fail("The live run made %d CoinGecko calls, above the %d it was allowed." % (rec["total"], a.allowed))
    if day_total > a.budget:
        fail("Today's CoinGecko calls would be %d, over the daily budget of %d. Nothing is committed." % (day_total, a.budget))
    ok("CoinGecko calls: earlier today %d + key check %d + main %d + Best pair %d = %d of %d."
       % (a.used, a.ping, rec["main"], rec["pairs"], day_total, a.budget))


# ------------------------------------------------------------------ code and command checks
def pvp_constants(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
            out[node.targets[0].id] = node.value.value
    return out, {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}


def flag_values(argv, name):
    return [argv[i + 1] for i, x in enumerate(argv[:-1]) if x == name] + [x.split("=", 1)[1] for x in argv if x.startswith(name + "=")]


def cmd_preflight(a):
    consts, funcs = pvp_constants(os.path.join(HERE, "pvp.py"))
    daily = consts.get("DAILY_COINGECKO_BUDGET")
    need = {"pairs_call_budget", "main_call_limit", "write_calls_ledger"}
    if daily is None or not need <= funcs:
        fail("pvp.py lacks DAILY_COINGECKO_BUDGET or %s; the budget is not enforced in code." % ", ".join(sorted(need - funcs)))
    if daily > a.budget:
        fail("pvp.py DAILY_COINGECKO_BUDGET is %d, above the workflow budget of %d." % (daily, a.budget))
    if a.main_max_calls > daily:
        fail("Main-run clamp --max-calls %d is above the daily budget of %d." % (a.main_max_calls, daily))
    if a.make_cmd is not None:
        lines = [l for l in a.make_cmd.splitlines() if "pvp.py" in l]
        if len(lines) != 1:
            fail("`make live` should run pvp.py exactly once; got %d command lines." % len(lines))
        argv = shlex.split(lines[0])
        if "--live" not in argv:
            fail("`make live` does not pass --live.")
        if flag_values(argv, "--wallet") or "--wallet" in argv:
            fail("`make live` passes --wallet; wallet checks are not part of the daily budget.")
        for name, limit in (("--max-calls", a.main_max_calls), ("--daily-budget", a.allowed)):
            vals = flag_values(argv, name)
            if not vals:
                fail("`make live` does not pass %s." % name)
            if int(vals[-1]) > limit:
                fail("`make live` ends up with %s %s, above %d." % (name, vals[-1], limit))
        if not flag_values(argv, "--calls-ledger"):
            fail("`make live` does not pass --calls-ledger, so its calls would not be counted.")
        ok("`make live` runs pvp.py once with --max-calls <= %d, --daily-budget <= %d, a calls ledger, no --wallet."
           % (a.main_max_calls, a.allowed))
    ok("daily budget %d in pvp.py; main run clamped by main_call_limit(); the Best pair run gets what is left." % daily)


# ------------------------------------------------------------------ outputs
def page_payload(path=None, text=None):
    if text is None:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    try:
        return json.loads(text.split('type="application/json">')[1].split("</script>")[0])
    except (IndexError, ValueError):
        fail("%s has no readable page data." % (path or "the page"))


def cmd_validate(a):
    d = a.date
    snap = os.path.join(HERE, "snapshots", d + ".json")
    hist = os.path.join(HERE, "history", d + ".csv")
    for p in (snap, hist, os.path.join(HERE, "docs", "index.html"), os.path.join(HERE, "docs", "blink-data.json")):
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            fail("Missing or empty output: %s" % os.path.relpath(p, HERE))
    try:
        n_snap = len(read_json(snap))
    except ValueError:
        fail("snapshots/%s.json is not valid JSON." % d)
    if n_snap < a.min_tokens:
        fail("snapshots/%s.json has %d tokens (minimum %d): a partial run. Nothing is committed." % (d, n_snap, a.min_tokens))
    with open(hist, encoding="utf-8", newline="") as f:
        n_hist = sum(1 for _ in csv.DictReader(f))
    if n_hist < a.min_tokens:
        fail("history/%s.csv has %d rows (minimum %d): a partial run." % (d, n_hist, a.min_tokens))
    p = page_payload(os.path.join(HERE, "docs", "index.html"))
    meta = p.get("meta") or {}
    if meta.get("mode") != "live":
        fail("docs/index.html was not built by a live run (mode=%r)." % meta.get("mode"))
    if not str(meta.get("generated", "")).startswith(d):
        fail("docs/index.html is stamped %r, not today (%s)." % (meta.get("generated"), d))
    if len(p.get("rows") or []) < a.min_tokens:
        fail("docs/index.html has %d rows (minimum %d)." % (len(p.get("rows") or []), a.min_tokens))
    try:
        read_json(os.path.join(HERE, "docs", "blink-data.json"))
    except ValueError:
        fail("docs/blink-data.json is not valid JSON.")
    pairs = os.path.join(HERE, "docs", "pairs.json")
    if os.path.exists(pairs):
        try:
            pj = read_json(pairs)
        except ValueError:
            fail("docs/pairs.json is not valid JSON.")
        nt = len(pj.get("tokens") or [])
        if not str(pj.get("generated", "")).startswith(d):
            warn("Best pair tab carried forward from %s (today's pairs run was skipped, short or failed); the page marks it stale after 48h and hides it after 7 days." % pj.get("generated"))
        elif nt < 20:
            warn("Best pair tab has a short list today (%d tokens)." % nt)
    ok("outputs for %s: snapshot %d tokens, history %d rows, page %d rows, live mode, stamped %s." %
       (d, n_snap, n_hist, len(p.get("rows") or []), meta.get("generated")))


def trust_stats(payload):
    t = payload.get("trust") or {}
    errs = [v for v in t.values() if any(k.startswith("error") for k in v)]
    r429 = [v for v in t.values() if any("429" in str(x) for k, x in v.items() if k.startswith("error"))]
    n = payload.get("meta", {}).get("trust_checked")
    return (len(t) if n is None else int(n)), len(errs), len(r429)


def latest_snapshot_before(day):
    names = sorted(n[:-5] for n in os.listdir(os.path.join(HERE, "snapshots")) if re.match(r"^\d{4}-\d{2}-\d{2}\.json$", n))
    prev = [n for n in names if n < day]
    return prev[-1] if prev else None


def cmd_sanity(a):
    warnings = []
    today = page_payload(os.path.join(HERE, "docs", "index.html"))
    try:
        prev_text = subprocess.run(["git", "show", "%s:docs/index.html" % a.base], cwd=HERE, capture_output=True,
                                   text=True, check=True).stdout
        prev = page_payload(text=prev_text)
    except subprocess.CalledProcessError:
        prev = None
    t_n, t_err, t_429 = trust_stats(today)
    rows_t = len(today.get("rows") or [])
    summary("| Trust checks | %d tokens, %d with an RPC error, %d rate-limited (HTTP 429) |" % (t_n, t_err, t_429))
    if prev is not None:
        p_n, _, _ = trust_stats(prev)
        stamp = prev.get("meta", {}).get("generated", "?")
        summary("| Last published page (%s UTC) | %d rows, %d trust checks |" % (stamp, len(prev.get("rows") or []), p_n))
        if p_n and t_n < math.ceil(p_n * TRUST_FAIL_RATIO):
            summary("| Result | **failed: trust checks fell from %d to %d** |" % (p_n, t_n))
            fail("Trust checks fell from %d (last page) to %d, below half. The public Solana RPC is probably refusing "
                 "requests from this runner. Nothing is committed; the live page keeps the last good snapshot." % (p_n, t_n))
        if p_n and t_n <= p_n - TRUST_WARN_DROP:
            warn("Trust checks fell from %d to %d (on-chain checks missing for some tokens; their trust meter shows them as unchecked)." % (p_n, t_n), warnings)
        if rows_t <= len(prev.get("rows") or []) - ROWS_WARN_DROP:
            warn("Tokens on the page fell from %d to %d." % (len(prev.get("rows") or []), rows_t), warnings)
    if t_429 >= RPC_429_WARN:
        warn("%d trust checks hit HTTP 429 from the public Solana RPC (rate-limited from this runner)." % t_429, warnings)
    prev_day = latest_snapshot_before(a.date)
    if prev_day:
        A = read_json(os.path.join(HERE, "snapshots", prev_day + ".json"))
        B = read_json(os.path.join(HERE, "snapshots", a.date + ".json"))
        common = set(A) & set(B)
        ratios = [B[m]["reserve"] / A[m]["reserve"] for m in common if A[m].get("reserve") and B[m].get("reserve")]
        med = statistics.median(ratios) if ratios else None
        summary("| vs snapshot %s | %d tokens in both; median liquidity change %s |" % (prev_day, len(common), "%.3f×" % med if med else "n/a"))
        if len(common) < OVERLAP_WARN:
            warn("Only %d tokens in common with the %s snapshot (16 or more so far)." % (len(common), prev_day), warnings)
        if med is not None and not RESERVE_RATIO_WARN[0] <= med <= RESERVE_RATIO_WARN[1]:
            warn("Median liquidity of shared tokens changed %.2f× since %s (0.98 to 1.03 so far): check the data." % (med, prev_day), warnings)
    if a.log and os.path.exists(a.log):
        with open(a.log, encoding="utf-8", errors="replace") as f:
            log = f.read()
        n429 = log.count("Rate limited (429)")
        nskip = log.count("Trust signals skipped")
        if n429:
            warn("CoinGecko rate-limited this run %d time(s) (HTTP 429)." % n429, warnings)
        if nskip:
            warn("Trust signals were skipped for %d token(s) after errors." % nskip, warnings)
        if "the pairs run failed" in log:
            warn("The Best pair run failed today; the last pairs snapshot was kept.", warnings)
    summary("| Day-over-day warnings | %s |" % ("; ".join(warnings) if warnings else "none"))
    ok("day-over-day checks done, %d warning(s)." % len(warnings))


def cmd_paths(a):
    out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=HERE,
                         capture_output=True, text=True, check=True).stdout
    bad = [l for l in out.splitlines() if not l[3:].split(" -> ")[-1].strip('"').startswith(ALLOWED_PREFIXES)]
    if bad:
        fail("The run changed files outside the daily outputs; nothing is committed:\n  " + "\n  ".join(bad))
    ok("%d changed paths, all daily outputs." % len(out.splitlines()))


def normalized_lines(path):
    with open(path, encoding="utf-8") as f:
        return [l.rstrip() for l in f.read().replace("\r\n", "\n").strip("\n").split("\n")]


def cmd_workflow_match(a):
    """The running workflow must be the reviewed one (ignoring line endings and trailing spaces a paste may add)."""
    try:
        run_l, rev_l = normalized_lines(a.running), normalized_lines(a.reviewed)
    except OSError as e:
        fail("Cannot compare the workflow with its reviewed copy (%s)." % e)
    if run_l != rev_l:
        n = next((i + 1 for i, (x, y) in enumerate(zip(run_l, rev_l)) if x != y), min(len(run_l), len(rev_l)) + 1)
        fail("%s differs from the reviewed %s (first difference at line %d). Paste ci/daily.yml again (SETUP-SECRET.md)."
             % (a.running, a.reviewed, n))
    ok("%s matches the reviewed %s." % (a.running, a.reviewed))


def cmd_stamp(a):
    print(page_payload(os.path.join(HERE, "docs", "index.html")).get("meta", {}).get("generated", ""))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ledger-init"); p.add_argument("--ledger", required=True); p.add_argument("--date", required=True)
    p = sub.add_parser("budget-read")
    p.add_argument("--date", required=True); p.add_argument("--repo", required=True); p.add_argument("--workflow", required=True)
    p.add_argument("--run-id", type=int, required=True); p.add_argument("--budget", type=int, required=True)
    p = sub.add_parser("ping"); p.add_argument("--ledger", required=True); p.add_argument("--left", type=int, required=True)
    p = sub.add_parser("live-start"); p.add_argument("--ledger", required=True); p.add_argument("--allowed", type=int, required=True)
    p = sub.add_parser("ledger-final"); p.add_argument("--ledger", required=True); p.add_argument("--pvp-ledger", required=True)
    p = sub.add_parser("calls")
    p.add_argument("--pvp-ledger", required=True); p.add_argument("--used", type=int, required=True)
    p.add_argument("--ping", type=int, required=True); p.add_argument("--allowed", type=int, required=True)
    p.add_argument("--budget", type=int, required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--budget", type=int, required=True); p.add_argument("--main-max-calls", type=int, required=True)
    p.add_argument("--allowed", type=int, default=None); p.add_argument("--make-cmd", default=None)
    p = sub.add_parser("validate"); p.add_argument("--date", required=True); p.add_argument("--min-tokens", type=int, default=40)
    p = sub.add_parser("sanity"); p.add_argument("--date", required=True); p.add_argument("--base", default="HEAD"); p.add_argument("--log", default=None)
    p = sub.add_parser("workflow-match"); p.add_argument("--running", required=True); p.add_argument("--reviewed", required=True)
    sub.add_parser("paths"); sub.add_parser("stamp")
    a = ap.parse_args(argv)
    if a.cmd == "preflight" and a.allowed is None:
        a.allowed = a.budget
    {"ledger-init": cmd_ledger_init, "budget-read": cmd_budget_read, "ping": cmd_ping, "live-start": cmd_live_start,
     "ledger-final": cmd_ledger_final, "calls": cmd_calls, "preflight": cmd_preflight, "validate": cmd_validate,
     "sanity": cmd_sanity, "paths": cmd_paths, "stamp": cmd_stamp, "workflow-match": cmd_workflow_match}[a.cmd](a)


if __name__ == "__main__":
    main()
