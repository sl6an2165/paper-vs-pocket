#!/usr/bin/env python3
"""Safety checks for the scheduled daily run (.github/workflows/daily.yml). Standard library only.

Every subcommand exits 0 when its check passes and 1, with a plain message, when it fails, so the workflow stops before
anything is committed. Nothing here prints the CoinGecko key.

Per-day CoinGecko budget (57 calls across ALL of a day's runs):
  ledger-init   write this run's ledger (0 calls) before any CoinGecko step
  budget-read   today's calls so far, from the call-count artifacts of today's runs (GitHub Actions API); fail safe:
                if any count cannot be read, exit 1 and the run makes no CoinGecko call
  ping          check the secrets' format (no call), then test the key with one /ping call, recorded in the ledger BEFORE it is sent
  live-start    record the calls the live run is allowed before it starts (counted in full if the run dies without a count)
  ledger-final  this run's total: ping + the live run's own count (pvp.py --calls-ledger), or its full allowance if unknown
Checks:
  preflight     pvp.py budget constants and the exact `make live` command (make -n) before any call
  calls         the live run's own count is within what it was allowed, and the day total within the budget
  validate      today's outputs are complete and from a live run (never commit a partial snapshot)
  sanity        day-over-day comparison with the last published page: trust-check count, rows, overlap, reserves, RPC errors
  paths         only daily-output files changed
  scan-secrets  neither secret (CoinGecko key, optional RPC URL) appears in any file of the working tree
  pages-check   GitHub Pages is set to serve main /docs (GET /pages; no CoinGecko call)
  warn, warnings-summary   job annotations are also collected, and listed in the step summary on every run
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
import shutil
import statistics
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.environ.get("PVP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # PVP_ROOT: tests only
ALLOWED_PREFIXES = ("README.md", "docs/", "history/", "snapshots/", "wallets/", "lookalike_watchlist.json")
ARTIFACT_RE = re.compile(r"^cg-calls-(\d{4}-\d{2}-\d{2})-a(\d+)-n(\d+|unknown)$")
PING_URL = "https://api.coingecko.com/api/v3/ping"
KEY_ENV, KEY_HEADER = "COINGECKO_DEMO_API_KEY", "x-cg-demo-api-key"
RPC_ENV = "SOLANA_RPC_URL"     # optional secret: a private Solana RPC; the public one is used when it is not set
MIN_SECRET_LEN = 16            # a CoinGecko key is about 27 characters; never scan for, or send, anything shorter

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


def warnings_file():
    t = os.environ.get("RUNNER_TEMP")
    return os.path.join(t, "guard-warnings.txt") if t and is_ci() else None


def warn(msg, warnings=None):
    """A job annotation, also collected so the run's step summary can list every warning (cmd_warnings_summary)."""
    print("::warning::" + msg if is_ci() else "WARN: " + msg)
    if warnings is not None:
        warnings.append(msg)
    path = warnings_file()
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg.replace("\n", " ") + "\n")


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


def secret_problem(name, raw):
    """-> a message when the pasted secret cannot be right (so nothing is sent or scanned for it), else None. Never shows the value."""
    if raw != raw.strip() or re.search(r"\s", raw):
        return ("The %s secret has a space or a newline in it (usually at the start or the end, from pasting). Re-save the "
                "secret without spaces or a newline (SETUP-SECRET.md). No CoinGecko call was made." % name)
    if len(raw) < MIN_SECRET_LEN:
        return "The %s secret is too short (under %d characters) to be right. Re-save it (SETUP-SECRET.md). No CoinGecko call was made." % (name, MIN_SECRET_LEN)
    return None


def check_secret_formats():
    """Zero-call format checks of the key and the optional RPC URL. -> 'custom' or 'public' (which RPC the run will use)."""
    raw = os.environ.get(KEY_ENV, "")
    if not raw.strip():
        fail("The repository secret %s is not set. See SETUP-SECRET.md." % KEY_ENV)
    msg = secret_problem(KEY_ENV, raw)
    if msg:
        fail(msg)
    rpc = os.environ.get(RPC_ENV, "")
    if not rpc:
        return "public"
    msg = secret_problem(RPC_ENV, rpc)
    if msg is None and not rpc.startswith("https://"):
        msg = "The %s secret must be an https:// address. Re-save it, or delete the secret to use the public Solana RPC (SETUP-SECRET.md)." % RPC_ENV
    if msg:
        fail(msg.replace(" No CoinGecko call was made.", " No CoinGecko call was made; delete the secret to use the public RPC."))
    return "custom"


def cmd_ping(a):
    rpc = check_secret_formats()             # before any call, and before the call is counted
    key = os.environ[KEY_ENV]
    if a.left < 1:
        fail("No CoinGecko calls left today, so the key cannot be tested without going over the daily budget.")
    gh_output(rpc=rpc)
    summary("| Solana RPC | %s |" % ("your private RPC (SOLANA_RPC_URL secret, address not shown)" if rpc == "custom" else "the public RPC (api.mainnet-beta.solana.com; it may rate-limit GitHub runners)"))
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


def rpc_hint(short=False):
    if os.environ.get("RPC_MODE") == "custom":
        return "The private RPC (SOLANA_RPC_URL) is refusing requests or is out of quota." if not short else "The private RPC is in use; check its quota."
    return ("The public Solana RPC is probably refusing requests from this runner; the optional SOLANA_RPC_URL secret fixes that (SETUP-SECRET.md)."
            if not short else "Add the optional SOLANA_RPC_URL secret (SETUP-SECRET.md).")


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
            fail("Trust checks fell from %d (last page) to %d, below half. %s Nothing is committed; the live page keeps the last good snapshot." % (p_n, t_n, rpc_hint()))
        if p_n and t_n <= p_n - TRUST_WARN_DROP:
            warn("Trust checks fell from %d to %d (on-chain checks missing for some tokens; their trust meter shows them as unchecked)." % (p_n, t_n), warnings)
        if rows_t <= len(prev.get("rows") or []) - ROWS_WARN_DROP:
            warn("Tokens on the page fell from %d to %d." % (len(prev.get("rows") or []), rows_t), warnings)
    if t_429 >= RPC_429_WARN:
        warn("%d trust checks hit HTTP 429 from the Solana RPC (rate-limited from this runner). %s" % (t_429, rpc_hint(short=True)), warnings)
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
        if "Best pair: the composition check failed" in log or "Best pair: the pool fee step failed" in log:
            warn("A part of the Best pair run failed today (see the run log); the tab was still built, with the estimates that part would have refined.", warnings)
        for line in log.splitlines():
            if line.startswith("Main-pool check skipped for "):   # mainpool.py: not enough call budget left for that token's lookup
                warn("%s (its main pool is CoinGecko's top pool, which may be a lopsided one)." % line.strip().rstrip("."), warnings)
    summary("| Day-over-day warnings | %s |" % ("; ".join(warnings) if warnings else "none"))
    ok("day-over-day checks done, %d warning(s)." % len(warnings))


def secret_needles():
    """-> [(secret name, bytes)] to look for: the key, and the RPC URL with its secret-looking query values and path parts.
    Fails rather than scan for an empty or very short string, which would match everything."""
    out = []
    for name, required in ((KEY_ENV, True), (RPC_ENV, False)):
        raw = os.environ.get(name, "")
        v = raw.strip()
        if not v:
            if required:
                fail("%s is empty, so the leak scan was not run (an empty search string would match every file)." % name)
            continue
        if len(v) < MIN_SECRET_LEN:
            fail("%s is under %d characters, so the leak scan was not run (a short search string would match by chance)." % (name, MIN_SECRET_LEN))
        parts = {v}
        if name == RPC_ENV:
            u = urllib.parse.urlsplit(v)
            parts |= {x for q in urllib.parse.parse_qsl(u.query) for x in (q[1],)}
            parts |= set(u.path.split("/"))
        out += [(name, x.encode("utf-8")) for x in parts if len(x) >= MIN_SECRET_LEN]
    return out


def cmd_scan_secrets(a):
    needles = secret_needles()
    hits = []
    for dirpath, dirs, files in os.walk(a.root):
        dirs[:] = [d for d in dirs if d not in (".git", "cache_data")]
        for f in files:
            path = os.path.join(dirpath, f)
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            for name, n in needles:
                if n in data:
                    hits.append("%s in %s" % (name, os.path.relpath(path, a.root)))
    for path in a.also:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        hits += ["%s in %s" % (name, os.path.basename(path)) for name, n in needles if n in data]
    if hits:
        fail("A secret was found in the working tree or the log (%s). Nothing is committed." % "; ".join(sorted(set(hits))))
    ok("neither secret appears in the working tree (%d patterns checked)." % len(needles))


def pages_check(repo, token, api, fetch=None):
    """GET /repos/{repo}/pages -> None when Pages serves main /docs, else a plain message."""
    url = "%s/repos/%s/pages" % (api, repo)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "paper-vs-pocket-daily",
                                               "Authorization": "Bearer " + token})
    try:
        if fetch:
            data = fetch(url, token)
        else:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return ("GET /repos/%s/pages answered HTTP %d (%s). The run needs Pages turned on and the token's pages permission; "
                "check Settings > Pages." % (repo, e.code, "Pages is not enabled" if e.code == 404 else "not allowed" if e.code in (401, 403) else "unexpected"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return "GET /repos/%s/pages failed (%s)." % (repo, type(e).__name__)
    src = (data or {}).get("source") or {}
    if src.get("branch") != "main" or src.get("path") != "/docs":
        return ("GitHub Pages is not set to serve main /docs (it says branch %s, folder %s). Fix it in Settings > Pages "
                "before the run, or the daily commit would never go live." % (src.get("branch") or "none", src.get("path") or "none"))
    return None


def cmd_pages_check(a):
    msg = pages_check(a.repo, os.environ.get("GH_TOKEN", ""), os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    if msg:
        summary("| Pages check | failed |")
        fail(msg)
    summary("| Pages check | serves main /docs |")
    ok("GitHub Pages serves main /docs.")


def cmd_watchlist_news(a):
    """After watchlist.py --build: say what the rebuild added (display only; the entries come from published pages, never by hand)."""
    before = {e.get("address") for e in read_json(a.before).get("entries") or []}
    after = read_json(a.after).get("entries") or []
    new = [e for e in after if e.get("address") not in before]
    lost = sorted(before - {e.get("address") for e in after})
    if lost:      # the generator reads origin/main's first-parent history; if that ever hides a published page, never shrink the watchlist
        summary("| Lookalike watchlist | rebuild would drop %d entries; kept the committed file |" % len(lost))
        warn("The watchlist rebuild would have removed %d pinned mint(s) (%s); the committed file is kept." % (len(lost), ", ".join(m[:6] for m in lost)))
        sys.exit(1)
    summary("| Lookalike watchlist | %d entries, %d new |" % (len(after), len(new)))
    for e in new:
        r = e.get("reason") or {}
        warn("A lookalike detected on a published page was pinned to the watchlist: %s (%s reads as %s), first seen %s UTC. Check it on the page."
             % (e.get("address"), r.get("symbol", "?"), r.get("looks_like", "?"), e.get("first_flagged_utc", "?")))
    ok("watchlist rebuilt: %d entries, %d new." % (len(after), len(new)))


BOOKKEEPING_TOP = ("published_runs", "other_sources")
BOOKKEEPING_ENTRY = ("published_runs_total", "last_flagged_commit", "first_flagged_commit", "source", "dropped_out", "top_sizes")


def watchlist_content(doc):
    """The part of the watchlist that carries information: everything except the bookkeeping that moves on every published
    page even when nothing was detected: the published_runs list, other_sources, and each entry's published_runs_total,
    commit ids (first/last_flagged_commit, source) and dropped_out (which names the next published run, so it appears the day
    after a mint stops being detected). top_sizes is the set of list sizes over all published runs, so a later run with a new
    size (say 57 instead of 56 or 60) adds to it even when no lookalike was detected. Of these only top_sizes is shown on the
    page (the note about shorter earlier lists); it moves with the published runs, not with detections, so a quiet day keeps
    the committed file and that note can miss a size first seen since. The page no longer shows published_runs_total (it
    said "on N of T published runs" and went stale the same way); it shows N runs over D days, which are content.
    in_top_runs and outside_top_runs count only the runs that detected the mint, so they change only with a new detection and
    stay content."""
    out = {k: v for k, v in doc.items() if k not in BOOKKEEPING_TOP}
    out["entries"] = []
    for e in doc.get("entries") or []:
        e = {k: v for k, v in e.items() if k not in BOOKKEEPING_ENTRY}
        out["entries"].append(e)
    return out


def cmd_watchlist_keep(a):
    """After the rebuild: put the committed file back when only bookkeeping changed, so a day with no watchlist news commits none."""
    before, after = read_json(a.before), read_json(a.after)
    if watchlist_content(before) == watchlist_content(after):
        if before != after:
            shutil.copyfile(a.before, a.after)
            print("Only watchlist bookkeeping changed (published runs, totals); the committed file is kept, so the daily commit has no watchlist change.")
        else:
            print("Watchlist unchanged.")
        return
    print("Watchlist content changed; the rebuilt file is kept.")


def branch_protection(repo, token, api):
    """GET /repos/{repo}/branches/main -> ('protected'|'unprotected'|'unknown', message). The `protected` boolean is readable
    with contents: read; the detailed rules need admin, so this only says whether main is protected at all."""
    url = "%s/repos/%s/branches/main" % (api, repo)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "paper-vs-pocket-daily",
                                               "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return "unknown", "Could not read whether main is protected (%s). git push --dry-run does not test branch protection either." % type(e).__name__
    flag = (data or {}).get("protected")
    if flag is True:
        return "protected", ("main is protected. A dry run does not test branch protection, so the push at the end may still be refused "
                             "if a rule (required reviews, required checks, restricted pushers) applies to GitHub Actions. If that happens, "
                             "allow GitHub Actions to push to main, or turn the protection off for it.")
    if flag is False:
        return "unprotected", "main is not protected."
    return "unknown", "The branch answer had no `protected` field, so it is unknown whether main is protected."


def cmd_branch_check(a):
    state, msg = branch_protection(a.repo, os.environ.get("GH_TOKEN", ""), os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    summary("| Branch protection on main | %s |" % state)
    if state == "unprotected":
        ok(msg)
    else:
        warn(msg)          # never fails the run: protection may allow GitHub Actions, and the push itself is the real test


def cmd_warn(a):
    warn(a.msg)


FEE_RPC_RE = re.compile(r"Pool fees: (\d+) Solana RPC calls")
PAIRS_RPC_RE = re.compile(r"pool fee Solana RPC calls: (\d+)")
PAIRS_OFF_RE = re.compile(r"Best pair: (the pairs run failed|skipped|left out|switched off)")
FEE_RPC_CAP = 8            # poolfees.FEE_MAX_CALLS (checked against the code in the tests)


def fee_rpc_calls(log_text):
    """-> (calls, note). The pool-fee reads are Solana RPC calls (getMultipleAccounts), never CoinGecko calls."""
    text = log_text or ""
    hits = FEE_RPC_RE.findall(text)
    if hits:
        return int(hits[-1]), None
    hits = PAIRS_RPC_RE.findall(text)   # the Best pair summary line; 0 when --no-pairs-fees skipped the fee reads
    if hits:
        n = int(hits[-1])
        return n, ("no fee read was made" if n == 0 else None)
    if PAIRS_OFF_RE.search(text):
        return 0, "the Best pair run was skipped or failed before the fee reads"
    return None, None


def cmd_fee_rpc(a):
    text = ""
    if a.log and os.path.exists(a.log):
        with open(a.log, encoding="utf-8", errors="replace") as f:
            text = f.read()
    n, note = fee_rpc_calls(text)
    if n is None:
        row = "not recorded (no live run in this run, or the Best pair run did not get to the fee reads)"
    else:
        row = "%d (getMultipleAccounts, cap %d per run; not counted in the CoinGecko budget)%s" % (n, FEE_RPC_CAP, "; " + note if note else "")
        if n > FEE_RPC_CAP:
            warn("The pool-fee reads made %d Solana RPC calls, above the cap of %d." % (n, FEE_RPC_CAP))
    summary("| Pool-fee Solana RPC calls by this run | %s |" % row)
    print("Pool-fee Solana RPC calls by this run: %s" % ("unknown" if n is None else n))


def cmd_warnings_summary(a):
    path = warnings_file()
    lines = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
    summary("| Warnings in this run | %s |" % ("%d: %s" % (len(lines), " / ".join(lines)) if lines else "none"))
    print("%d warning(s) in this run." % len(lines))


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
    p = sub.add_parser("scan-secrets"); p.add_argument("--root", default="."); p.add_argument("--also", nargs="*", default=[])
    p = sub.add_parser("pages-check"); p.add_argument("--repo", required=True)
    p = sub.add_parser("warn"); p.add_argument("--msg", required=True)
    p = sub.add_parser("watchlist-keep"); p.add_argument("--before", required=True); p.add_argument("--after", required=True)
    p = sub.add_parser("branch-check"); p.add_argument("--repo", required=True)
    p = sub.add_parser("watchlist-news"); p.add_argument("--before", required=True); p.add_argument("--after", required=True)
    p = sub.add_parser("fee-rpc"); p.add_argument("--log", default=None)
    sub.add_parser("paths"); sub.add_parser("stamp"); sub.add_parser("warnings-summary")
    a = ap.parse_args(argv)
    if a.cmd == "preflight" and a.allowed is None:
        a.allowed = a.budget
    {"ledger-init": cmd_ledger_init, "budget-read": cmd_budget_read, "ping": cmd_ping, "live-start": cmd_live_start,
     "ledger-final": cmd_ledger_final, "calls": cmd_calls, "preflight": cmd_preflight, "validate": cmd_validate,
     "sanity": cmd_sanity, "paths": cmd_paths, "stamp": cmd_stamp, "workflow-match": cmd_workflow_match,
     "scan-secrets": cmd_scan_secrets, "pages-check": cmd_pages_check, "warn": cmd_warn, "watchlist-keep": cmd_watchlist_keep, "branch-check": cmd_branch_check, "fee-rpc": cmd_fee_rpc, "watchlist-news": cmd_watchlist_news, "warnings-summary": cmd_warnings_summary}[a.cmd](a)


if __name__ == "__main__":
    main()
