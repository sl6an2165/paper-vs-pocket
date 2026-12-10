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
- **Worst case: 57 calls a day, 1,767 a month (57 × 31),** against the Demo plan's 10,000.
  - The backup on a finished day makes 0 calls.
  - A manual run counts toward the same 57.
- **Key check.** Every run that will call CoinGecko, and every manual run, first tests the key with one `/ping`. That
  call counts toward the 57.
- **Nothing broken is published.** Nothing is committed unless all of these pass:
  - `make live` succeeds.
  - Today's snapshot, history CSV and page exist, parse, hold at least 40 tokens, and come from a live run with today's date.
  - Only output files changed.
  - Tests and the secrets check pass before and after the run.
  - The key is in no file.
  - Trust checks didn't fall below half of the last published page.
- **Visible degradation.** These show as job warnings and in the run summary:
  - a smaller drop in trust checks (3 or more)
  - public Solana RPC rate limits (HTTP 429)
  - CoinGecko rate limits
  - a failed or carried-forward Best pair run
  - unusual day-over-day changes in tokens or liquidity
- **Secret.** `COINGECKO_DEMO_API_KEY` is a repository secret, given only to the single CoinGecko step. It is never
  echoed, and nothing uses `set -x`.
- **Pages rebuild.** Pushes made with the job's token don't trigger a Pages build ([docs][gh-pages]), so the job asks
  for one (`pages: write`). It then checks that the live page shows today's stamp.
- **Least privilege.**
  - Default permissions are `{}`. The job asks only for `contents: write`, `pages: write` and `actions: read` (to read
    today's counts).
  - Actions are pinned to full commit SHAs ([docs][gh-secure]).
  - No `pull_request_target`.
  - Runs never overlap.
- **Commits.** Commits are made as "Sultan" with the GitHub noreply address, and the message links the Actions run.
  Pushes rebase and never force.

## Running it by hand

Go to Actions, open **Daily snapshot**, and click **Run workflow**.
- `dry_run` does everything except commit.
- On a day already on `main`, a manual run only tests the key (1 call). Tick **force** as well to run the whole
  pipeline again (up to 56 more calls, within what is left of today's 57).

[gh-sched]: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
[gh-bill]: https://docs.github.com/en/billing/concepts/product-billing/github-actions
[gh-notif]: https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs
[gh-pages]: https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site
[gh-secure]: https://docs.github.com/en/actions/reference/security/secure-use
[cf-cron]: https://developers.cloudflare.com/workers/configuration/cron-triggers/
[cf-lim]: https://developers.cloudflare.com/workers/platform/limits/
[cf-price]: https://developers.cloudflare.com/workers/platform/pricing/
[cf-std]: https://developers.cloudflare.com/workers/languages/python/stdlib/
