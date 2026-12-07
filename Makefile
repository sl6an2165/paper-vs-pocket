# Paper vs Pocket. Standard library Python 3.9+ only; nothing to install.
PY ?= python3

.PHONY: demo test live wallet blink check-secrets

demo:            ## rebuild the page offline from recorded real CoinGecko + Solana RPC responses (no key, ~1s)
	$(PY) pvp.py --demo --out report
	@echo "Open report/index.html in your browser."

test:            ## unit tests + synthetic test mode (no key, no network)
	$(PY) tests/test_pvp.py
	$(PY) tests/test_extra.py
	$(PY) tests/test_trust.py
	$(PY) pvp.py --test --out report-test

live:            ## real run: needs COINGECKO_DEMO_API_KEY in the environment; writes docs/ and history/
	$(PY) pvp.py --live --include-trending

wallet:          ## make wallet ADDR=<solana address>  (read-only; needs COINGECKO_DEMO_API_KEY)
	$(PY) pvp.py --live --include-trending --max-calls 80 --wallet $(ADDR)

blink:           ## run the read-only Solana Action locally on http://127.0.0.1:8787
	$(PY) blink/server.py --port 8787

check-secrets:   ## fail if anything that looks like a CoinGecko key or a GitHub token is in the repo (prints file names only, never the match)
	@! grep -rIEl "CG-[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|ghp_[A-Za-z0-9]{30,}" --exclude-dir=.git --exclude-dir=cache_data --exclude-dir=node_modules --exclude-dir=.wrangler . && echo "No key-shaped strings found."
