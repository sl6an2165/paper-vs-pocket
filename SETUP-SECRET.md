# Turning on the automatic daily refresh (Sultan, about 15 minutes)

The reviewed workflow is in the repo at [`ci/daily.yml`](ci/daily.yml). You switch it on yourself in the GitHub website,
in this order: **pause the old routine, then the workflow file, then the key**. No bot token needs permission to edit
workflows, and no bot ever handles the key. Reasons and limits are in [AUTOMATION.md](AUTOMATION.md).

**Before you start**
- The rest of this change (`ci/`, `pvp.py`, tests, docs) must already be on `main`, pushed once you approve go-live.
  Check that <https://github.com/sl6an2165/paper-vs-pocket/blob/main/ci/daily.yml> opens.
- **Best time:** after today's snapshot is on the live page (its "Last updated" shows today's date in Dubai time), and
  before 04:00 Dubai. The CoinGecko budget day is the **UTC day, which runs 04:00 to 04:00 Dubai time**.
- **Terms note:** see "Terms note" at the end.
- **Worker redeploy:** this release changes `worker/src/` (lookalike marks in Blink titles, the burn-address answer), and the
  Worker does not update itself from GitHub. Redeploy it once, right after the release is on `main`: step 5 below.

## 0. Strategy Bot pauses its daily routine (you confirm in chat)

Two things would otherwise share one CoinGecko key: the old routine and the new workflow. The workflow counts only its
own calls, so the routine's calls would be uncounted, and both could write to `main` at once. When you say go-live in
chat, Strategy Bot pauses the routine **before** you do step 2. It stays paused (not deleted) until the first green
scheduled run, then it is retired.

## 1. Keep your personal email out of the commit

1. Open <https://github.com/settings/emails>.
2. Make sure **Keep my email addresses private** is ticked, and **Block command line pushes that expose my email** too.

Your web commit then shows `365179854+sl6an2165@users.noreply.github.com`.

## 2. Create the workflow file (copy of ci/daily.yml)

1. Open <https://github.com/sl6an2165/paper-vs-pocket/blob/main/ci/daily.yml>, click **Copy raw file** (two squares,
   top right of the file), and keep the page open.
2. In a new tab, open <https://github.com/sl6an2165/paper-vs-pocket>. Check the branch menu says **main**, then click
   **Add file**, then **Create new file**.
3. In the name box, type exactly `.github/workflows/daily.yml`. Each `/` turns into a folder as you type.
4. Click in the big editor and paste (Ctrl+V or Cmd+V). Don't change anything. Every run checks that this file matches
   `ci/daily.yml`, and a run with an edited copy stops before any CoinGecko call.
5. Click **Commit changes...**, keep **Commit directly to the main branch**, use the message
   `Turn on the automatic daily refresh`, and click **Commit changes**.

The schedule is now active. Until step 3 is done, a scheduled run stops with a red "secret is not set" error and makes
no CoinGecko call.

## 3. Add the CoinGecko key as a repository secret

1. Open <https://github.com/sl6an2165/paper-vs-pocket/settings/secrets/actions>. This is **Settings**, then **Secrets
   and variables**, then **Actions**.
2. On the **Secrets** tab, click **New repository secret**.
3. **Name:** `COINGECKO_DEMO_API_KEY`, exactly this, in capitals.
4. **Secret:** paste your CoinGecko Demo API key (it starts `CG-`) from
   <https://www.coingecko.com/en/developers/dashboard>.
   **Paste it alone: no quotes, and no space or new line before or after it.** If the field shows a second line or you
   pressed Enter, delete it. A key with a stray space or newline makes the run stop red before any call, with
   "re-save the secret without spaces or a newline".
5. Click **Add secret**. GitHub never shows it again; you can only replace or delete it.

Source: GitHub, "Creating secrets for a repository",
<https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets>.

### 3b. Optional: a private Solana RPC (`SOLANA_RPC_URL`)

The on-chain checks (mint authority, top holders) and the Best pair pool-fee reads (the pools' own accounts, about 3 Solana RPC calls a run) use the public Solana RPC by default. The same `--rpc` setting serves both. That server is known to refuse
some cloud addresses (it refuses Cloudflare Workers, see [DEPLOY.md](DEPLOY.md)), and it has not been tested from a
GitHub runner. **Skip this at first.** If the first runs show the warning "trust checks hit HTTP 429" or "Trust checks fell
from X to Y", add it:
1. In the same place, click **New repository secret**, **Name:** `SOLANA_RPC_URL`.
2. **Secret:** the full `https://...` address of a free Helius or QuickNode endpoint (it contains its own key), pasted
   alone, with no space or new line.
3. Click **Add secret**.

It is passed only to the one CoinGecko-and-RPC step, never printed, and never scanned into a file. When it is not set the
run uses the public RPC, and the run summary says which one it used.

## 4. Test it once, with no commit

1. Open <https://github.com/sl6an2165/paper-vs-pocket/actions/workflows/daily.yml> and click **Run workflow**.
2. Tick **dry_run** and **force**, then click **Run workflow**. Green means the key works, GitHub Pages is set to main
   `/docs`, the token can push, and every check passed. Nothing is committed.

**Timing rules for this test:**
- **Only after today's snapshot exists, and never between 04:00 and 09:37 Dubai.** A full test costs up to 57
  CoinGecko calls. Before today's snapshot exists, any manual run is a full run, not just a key check. It would use up
  the day's budget; the 09:37 run would then find too few calls left and stop red, and there would be **no snapshot
  that day**.
- **Why 04:00:** the budget day is the UTC day, which starts at 04:00 Dubai time. A test at 02:00 Dubai counts toward the
  day that began at 04:00 the day before.
- On go-live day the old routine's calls (up to 57) and the test's (up to 57) both go through the same key. That is
  fine against CoinGecko's monthly 10,000, but only the test's are counted by the workflow.
- **After the automatic runs are on,** a full test on the same day as an automatic snapshot is refused with 0 calls,
  because the day's budget is used. That is the safety working. From then on the daily run itself is the test.
- To check only the key any time after the snapshot exists, tick **dry_run** alone: it makes 1 call. It also runs the
  push and Pages checks.

From then on it runs by itself every day at **09:37 Dubai time**, with a backup at 11:47 that does nothing when the first
run worked. If a run fails, GitHub emails you, and the live site keeps the last good snapshot.

**Warnings are not emailed.** Every run's summary page has a "Warnings in this run" row (even when it says "none"), and
warnings show as yellow notes on the run page. Look at the run page once a day for the first week. A new lookalike
that the detection catches is also a warning, so you see it there.

**To turn it off:** open **Actions**, then **Daily snapshot**, then the **…** menu, then **Disable workflow**.

## 5. Redeploy the Worker (once, after the release is on `main`)

The daily run only refreshes data files (`docs/blink-data.json` is read by the Worker at request time), so the code in
`worker/src/` reaches the live Blink only through a deploy. This release changes it, so redeploy once, after the merge
is pushed and GitHub Pages shows the new page (the new Worker reads the new `blink-data.json` fields; the old Worker simply
ignores them, so there is no bad moment in between). From `worker/`, signed in to the same Cloudflare account
(details in [DEPLOY.md](DEPLOY.md#exact-commands-redeploy)):

```bash
cd worker
npm install
npm test             # all Worker tests pass before deploying
npx wrangler deploy  # code only: the secrets already set stay as they are, nothing is re-entered or printed
```

Check (0 CoinGecko calls):

```bash
W=https://paper-vs-pocket.paper-vs-pocket.workers.dev
curl -s $W/health    # {"ok":true,"key_configured":true,"rpc_configured":true}
curl -s -X POST "$W/api/actions/liquidity-check?wallet=me" -d '{"account":"11111111111111111111111111111111"}'
# new code: "Burn address: no wallet value" (the old Worker would start a wallet check instead)
```

If anything looks wrong, `npx wrangler rollback` returns to the previous version.

## Terms note

Pool fees for the Best pair tab come from **public on-chain data only**: each Orca, Raydium and Meteora DLMM pool's own
account on Solana, read with `getMultipleAccounts` through the Solana RPC the run already uses. No Orca, Raydium or Meteora
website or API is called. Summary from [OUTSIDE-LISTS.md](OUTSIDE-LISTS.md), read 10 Dec 2026:
- **Meteora:** its Terms of Service (docs.meteora.ag/resources/legal/terms-of-service) define the "App" as the Site (meteora.ag
  and its subdomains) **and the Smart Contracts**, and ban automated access to the App. Reading a pool's account through a
  Solana RPC sends nothing to Meteora (no transaction, no Meteora host), so it is arguably not "use" of the App, but the wording
  is broad and has not been tested. Sultan decided on 10 Dec 2026 to keep the on-chain fee reads for all three DEXes, Meteora
  included. `--no-pairs-fees` is the zero-exposure switch: it turns the fee reads off, and every fee is then the one in the
  pool name or the assumed 0.25%.
- **Jupiter:** the SDK and API Licence Agreement and Terms of Use are general; "Powered by Jupiter" is shown as the
  licence asks.
