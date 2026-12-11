# Paper vs Pocket. Standard library Python 3.9+ only; nothing to install.
PY ?= python3
# Public Worker URL (not a secret). Daily `make live` bakes this into docs/ so the page can check wallets with no key.
PVP_PROXY_URL ?= https://paper-vs-pocket.paper-vs-pocket.workers.dev

.PHONY: demo test live live-pairs wallet blink check-secrets

demo:            ## rebuild the page offline from recorded real CoinGecko + Solana RPC responses (no key, ~1s)
	$(PY) pvp.py --demo --out report
	@echo "Open report/index.html in your browser."

test:            ## unit tests + synthetic test mode (no key, no network)
	$(PY) tests/test_pvp.py
	$(PY) tests/test_extra.py
	$(PY) tests/test_trust.py
	$(PY) tests/test_trustmeter.py
	$(PY) tests/test_mainpool.py
	$(PY) tests/test_outside.py
	$(PY) tests/test_pairs.py
	$(PY) tests/test_poolfees.py
	$(PY) tests/test_budget.py
	$(PY) tests/test_burn.py
	$(PY) tests/test_gitleaks.py
	$(PY) tests/test_watchlist.py
	$(PY) tests/test_lookalike_marks.py
	$(PY) tests/test_calls_ledger.py
	$(PY) tests/test_gap_change.py
	$(PY) pvp.py --test --out report-test

# Extra pvp.py flags for the daily run. EMPTY by default. The Best pair tab is ON by default in pvp.py; `make live PVP_FLAGS=--no-pairs` leaves it out.

live:            ## real run: needs COINGECKO_DEMO_API_KEY in the environment; writes docs/ and history/, including the Best pair tab (PVP_FLAGS=--no-pairs leaves it out)
	$(PY) pvp.py --live --include-trending $(PVP_FLAGS) --proxy-url $(PVP_PROXY_URL)

live-pairs:      ## same as `make live` (the Best pair tab is on by default) (its own CoinGecko cap of 25 calls: up to 23 pool lists incl. backfill, 2 kept for checks); once a day at most
	$(PY) pvp.py --live --include-trending --pairs --proxy-url $(PVP_PROXY_URL)

wallet:          ## make wallet ADDR=<solana address>  (read-only; needs COINGECKO_DEMO_API_KEY)
	$(PY) pvp.py --live --include-trending --max-calls 80 --wallet $(ADDR) --proxy-url $(PVP_PROXY_URL)

blink:           ## run the read-only Solana Action locally on http://127.0.0.1:8787
	$(PY) blink/server.py --port 8787

check-secrets:   ## fail if anything that looks like a CoinGecko key, a GitHub token or an API key in a URL query (?api-key=..., Helius/QuickNode style) is in the repo (prints file names only, never the match)
	@! grep -rIEl "CG-[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|ghp_[A-Za-z0-9]{30,}|[?&]api[-_]?key=[A-Za-z0-9][A-Za-z0-9_-]{15,}" --exclude-dir=.git --exclude-dir=cache_data --exclude-dir=node_modules --exclude-dir=.wrangler . && echo "No key-shaped strings found."
