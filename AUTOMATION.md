# Automatic daily refresh

The daily snapshot and the Best pair tab are refreshed by a scheduled **GitHub Actions** workflow
([`ci/daily.yml`](ci/daily.yml), installed by Sultan as `.github/workflows/daily.yml`; every run checks the two match), with no bot or person involved. It runs the same
`make live` as a manual refresh and commits the result to `main`, which GitHub Pages serves. Setup: [SETUP-SECRET.md](SETUP-SECRET.md).

## Why GitHub Actions, not a Cloudflare Worker Cron Trigger

| | GitHub Actions (chosen) | Cloudflare Cron Trigger |
|---|---|---|
| Runs our Python as is | Yes: an Ubuntu runner with Python 3 and `make` | No: Python Workers run on Pyodide, with no `git` or subprocess ([docs][cf-std]) |
| Free tier fits | Yes: standard runners are free for public repos ([docs][gh-bill]) | No: 50 subrequests and 10 ms CPU per run on Free ([docs][cf-lim]); one run makes up to 57 CoinGecko calls plus RPC, fee and Jupiter requests. Paid starts at $5 a month ([docs][cf-price]) |
| Commits to the repo | With the job's own short-lived token | Needs a long-lived GitHub token stored in Cloudflare |
| Timing | Can run late; runs can be dropped at busy times, worst at the top of the hour ([docs][gh-sched]) | On time, UTC ([docs][cf-cron]) |
| Auto-disable | After 60 days with no repo activity in a public repo ([docs][gh-sched]) | None |
| Failure shows as | A red run plus an email to the workflow's owner ([docs][gh-notif]) | Dashboard logs only |

GitHub Actions is the only option that runs the tested pipeline unchanged, for free, with the key and the write token
both inside GitHub. Its two weak points are handled:
- **Late or dropped runs.** The run is at 05:37 UTC (09:37 Dubai), off the hour, with a backup at 07:47 UTC.
- **60-day auto-disable.** Every good run pushes a commit, which counts as activity.

If timing ever matters more, a Cloudflare cron could trigger this workflow's manual run.

## Safety rules

- **57 CoinGecko calls per UTC day, across all runs.**
  - Each run records its calls as an artifact, even when it fails.
  - The next run adds up today's artifacts through the Actions API before making any call.
  - A finished run with no readable count, or an API error, means **no call is made** and the run turns red.
  - A live run that dies without a count is counted as having used its full allowance.
  - `pvp.py` holds the run to what is left (`--daily-budget`, `main_call_limit`, `pairs_call_budget`).
  - A run that couldn't finish within what is left stops before its first call.
- **Worst case of the automation: 57 calls a day, 1,767 a month (57 × 31),** against the Demo plan's 10,000.
  - The backup on a finished day makes 0 calls.
  - A manual run counts toward the same 57.
- **The 57 counts only this workflow.** It excludes the Cloudflare Worker and anything else that uses the same key.
  The Worker is limited per visitor (30 requests a minute each), not in total, so it has no cap of its own.
  - **Combined worst case:** the plan's 10,000 a month is shared. 10,000 − 1,767 = **8,233 a month**, about 265 a day, is
    what everything else can use before CoinGecko refuses calls.
  - A full Worker wallet check is up to 10 calls (`MAX_MINTS` 300 ÷ 30 mints a call), so that is about 820 uncached wallet
    checks a month.
  - Past that, the daily run would fail red on CoinGecko's own refusal; it never spends more than its 57.
  - The old bot routine is paused before go-live for the same reason: its calls would be on the same key and not counted.
- **Pool-fee reads are Solana RPC calls, not CoinGecko calls,** so they are outside the 57. The Best pair tab reads the pool
  accounts on-chain with `getMultipleAccounts`: about 3 calls a run, capped at 8. The run summary shows them in their own row,
  "Pool-fee Solana RPC calls by this run". They go to the same RPC as the trust checks (the optional `SOLANA_RPC_URL`, else the
  public RPC).
- **Key check.** Every run that will call CoinGecko, and every manual run, first checks the secret's format and then
  tests the key with one `/ping`. The ping counts toward the 57.
  - A secret with a space or newline (or under 16 characters) stops the run **before any call**. The leak scan never
    searches for an empty or very short string.
- **Access checks, no CoinGecko call.** Before the key check, `git push --dry-run` must work and GitHub Pages must be set to
  serve `main` `/docs` (`GET /repos/{owner}/{repo}/pages`). A run that couldn't publish stops before it spends anything.
  These also run in ping and dry-run modes.
  - **Branch protection is not tested by the dry run.** The run also reads the `protected` flag of `main`
    (`GET /repos/{owner}/{repo}/branches/main`, readable with contents: read). If it is true, or can't be read, a warning says so;
    the run continues, and the push at the end is the real test. The detailed rules need admin rights, so the check only says
    whether `main` is protected at all.
- **Nothing broken is published.** Nothing is committed unless all of these pass:
  - `make live` succeeds.
  - Today's snapshot, history CSV and page exist, parse, hold at least 40 tokens, and come from a live run with today's date.
  - Only output files changed.
  - Tests and the secrets check pass before and after the run.
  - The key is in no file.
  - Trust checks didn't fall below half of the last published page.
- **Visible degradation.** Every run's summary has a "Warnings in this run" row, even when it says none. These show as job
  warnings (yellow notes on the run page; GitHub emails only failures) and in that row:
  - a smaller drop in trust checks (3 or more)
  - public Solana RPC rate limits (HTTP 429)
  - CoinGecko rate limits
  - a failed or carried-forward Best pair run
  - unusual day-over-day changes in tokens or liquidity
  - a newly pinned lookalike (below)
- **Secrets.** `COINGECKO_DEMO_API_KEY` and the optional `SOLANA_RPC_URL` (a private RPC; the public one is used when it
  is not set) are repository secrets, given only to the single CoinGecko step. Neither is echoed, and nothing uses `set -x`.
  The run summary says "private" or "public" RPC, never the address.
- **Pages rebuild.** Pushes made with the job's token don't trigger a Pages build ([docs][gh-pages]), so the job asks
  for one (`pages: write`). It then checks that the live page shows today's stamp.
- **Least privilege.**
  - Default permissions are `{}`. The job asks only for `contents: write`, `pages: write` and `actions: read` (to read
    today's counts).
  - Actions are pinned to full commit SHAs ([docs][gh-secure]).
  - No `pull_request_target`.
  - Runs never overlap.
- **Lookalike watchlist.** A lookalike that the detection catches on a published page is pinned to
  `lookalike_watchlist.json` by the next daily run, with its first and last time detected (seen), its reason and its frozen
  figures. The run regenerates the file first thing with `python3 watchlist.py --build`, which reads only the pages
  published on `origin/main`, and refuses any mint a page did not detect. So there is no manual entry, and the file is never
  edited by hand. The one-day wait loses nothing: today's lookalike is already in today's table, and its page stays in git
  history. It is display only (no score or flag). A newly pinned mint shows as a warning and a summary row. If the rebuild
  fails, the committed file is kept and a warning says so.
  - **No watchlist change on a day with no watchlist news.** The generator also rewrites bookkeeping on every published page
    (the `published_runs` list, `other_sources`, each entry's `published_runs_total`, commit ids, `dropped_out` and `top_sizes`).
    Only `top_sizes` is shown on the page (the note about shorter earlier lists); it moves with the number of published runs,
    not with detections, so on a quiet day that note can miss a list size first seen since. The page no longer shows
    `published_runs_total`: "on N of T published runs" went stale the same way, so it now says "N published runs over D days",
    and both figures change only with a detection. After the rebuild the run compares the entries without that bookkeeping; if they are the same, the committed
    file is put back, so the daily commit doesn't touch the watchlist. The file changes only for a new mint or a mint detected again
    (its last-detected date, days, top-60 run counts `in_top_runs` and `outside_top_runs`, and frozen figures). The bookkeeping then catches up in that same change.
- **Timeout.** The job stops after 40 minutes: room for a slow run plus the Pages check, which waits up to 15.
- **Commits.** Commits are made as "Sultan" with the GitHub noreply address, and the message links the Actions run.
  Pushes rebase and never force.

## Running it by hand

Go to Actions, open **Daily snapshot**, and click **Run workflow**.
- `dry_run` does everything except commit.
- On a day already on `main`, a manual run only tests the key (1 call). Tick **force** as well to run the whole
  pipeline again (up to 56 more calls, within what is left of today's 57).
- Never run one between 04:00 and 09:37 Dubai time (the UTC day starts at 04:00): a manual run then is a full run and
  uses the budget the 09:37 run needs. See SETUP-SECRET.md.

[gh-sched]: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
[gh-bill]: https://docs.github.com/en/billing/concepts/product-billing/github-actions
[gh-notif]: https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs
[gh-pages]: https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site
[gh-secure]: https://docs.github.com/en/actions/reference/security/secure-use
[cf-cron]: https://developers.cloudflare.com/workers/configuration/cron-triggers/
[cf-lim]: https://developers.cloudflare.com/workers/platform/limits/
[cf-price]: https://developers.cloudflare.com/workers/platform/pricing/
[cf-std]: https://developers.cloudflare.com/workers/languages/python/stdlib/
