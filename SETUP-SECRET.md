# Turning on the automatic daily refresh (Sultan, about 10 minutes)

The reviewed workflow is in the repo at [`ci/daily.yml`](ci/daily.yml). You switch it on yourself in the GitHub website,
in this order: **the workflow file first, then the key**. No bot token needs permission to edit workflows, and no bot
ever handles the key. Reasons and limits are in [AUTOMATION.md](AUTOMATION.md).

**Before you start:** the rest of this change (`ci/`, `pvp.py`, tests, docs) must already be on `main`, pushed once you
approve go-live. Check that <https://github.com/sl6an2165/paper-vs-pocket/blob/main/ci/daily.yml> opens.

## 1. Keep your personal email out of the commit

The website commits under your account's email settings.
1. Open <https://github.com/settings/emails>.
2. Make sure **Keep my email addresses private** is ticked.
3. Make sure **Block command line pushes that expose my email** is ticked too.

Your web commit then shows `365179854+sl6an2165@users.noreply.github.com`.

## 2. Create the workflow file (copy of ci/daily.yml)

1. Open <https://github.com/sl6an2165/paper-vs-pocket/blob/main/ci/daily.yml>, click the **Copy raw file** button (two
   squares, top right of the file), and keep the page open.
2. In a new tab, open <https://github.com/sl6an2165/paper-vs-pocket>. Check the branch menu says **main**, then click
   **Add file** and then **Create new file**.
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
4. **Secret:** paste your CoinGecko Demo API key, the one starting `CG-`, from
   <https://www.coingecko.com/en/developers/dashboard>, with no quotes or spaces.
5. Click **Add secret**. GitHub never shows it again; you can only replace or delete it.

Source: GitHub, "Creating secrets for a repository",
<https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets>.

## 4. Test it once, with no commit

1. Open <https://github.com/sl6an2165/paper-vs-pocket/actions/workflows/daily.yml> and click **Run workflow**.
2. Tick **dry_run**. If today's snapshot is already on the live site, tick **force** too. Without **force**, the run
   only tests the key (1 CoinGecko call).
3. Click **Run workflow**. A green run means the key works and every check passed, and nothing was committed.

The full test uses up to 57 CoinGecko calls. Those count toward today's limit of 57, so the next morning's run starts
fresh.

From then on it runs by itself every day at **09:37 Dubai time**, with a backup at 11:47 that does nothing when the first
run worked. If a run fails, GitHub emails you, and the live site keeps the last good snapshot.

**To turn it off:** open **Actions**, then **Daily snapshot**, then the **…** menu, then **Disable workflow**.
