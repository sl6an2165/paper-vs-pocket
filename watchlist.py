"""Pinned lookalike watchlist (display only).

A lookalike found by the daily scan is shown only while it is among that day's top tokens by volume. The watchlist keeps a
case file for mints the lookalike detection itself flagged on earlier published pages, so the page can still show what was
found, when, and why, after they drop out of the top 60. It is loaded from lookalike_watchlist.json (in the repo root).

Rules:
- Only a mint the detection flagged on a published page goes in, recorded with the first and last time it was flagged and the
  reason (the ticker, the asset it reads as, the lookalike letters, the canonical mint it is not).
- Its figures are frozen from the last published page that flagged it, and labelled with that time. Nothing is fetched.
- It never feeds a score, a flag or the lookalike list of the day: the page shows it in its own table.

Rebuild an entry from a published page: python3 watchlist.py <published index.html> <mint> [...]   (prints JSON)"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WATCHLIST_PATH = os.path.join(HERE, "lookalike_watchlist.json")
FROZEN = ("main_dex", "main_pool", "main_pool_other_mint", "valuation_usd", "valuation_basis", "token_side_reserve_all_pools_usd",
          "gap_ratio", "volume_24h_usd", "sell_10k_loss_pct_main", "flags", "days_seen", "reserve_min", "reserve_max", "unstable_reasons", "circular_reasons")


def load(path=WATCHLIST_PATH):
    """-> the list of watchlist entries ([] when the file is missing or unreadable: the page then simply has no watchlist)."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in (d.get("entries") or []) if isinstance(e, dict) and e.get("address")]


def payload_of_page(path):
    with open(path, encoding="utf-8") as f:
        return json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', f.read(), re.S).group(1))


def case_from_page(payload, address):
    """The frozen case-file figures for `address` from a published page's payload. Raises if the page did not flag it as a lookalike."""
    import trustmeter
    x = next((x for x in payload.get("lookalikes") or [] if x.get("address") == address), None)
    if x is None:
        raise ValueError("%s is not a lookalike on that page; only mints the detection flagged go on the watchlist" % address)
    s = trustmeter.score_for(payload, x)
    t = (payload.get("trust") or {}).get(address) or {}
    case = {k: x.get(k) for k in FROZEN}
    case.update({"as_of_utc": payload["meta"]["generated"], "trust_score": s["score"], "trust_band": s["band"], "red_flags": t.get("red_flags") or []})
    reason = {"symbol": x["symbol"], "looks_like": x["looks_like"], "canonical_mint": x["canonical_mint"], "level": x["level"], "letters": x.get("letters") or []}
    return reason, case


if __name__ == "__main__":
    p = payload_of_page(sys.argv[1])
    out = []
    for m in sys.argv[2:]:
        reason, case = case_from_page(p, m)
        out.append({"address": m, "reason": reason, "case": case})
    print(json.dumps(out, ensure_ascii=False, indent=1))
