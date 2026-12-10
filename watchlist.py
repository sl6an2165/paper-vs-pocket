"""Pinned lookalike watchlist (display only).

A lookalike found by the daily scan is shown only while it is among that day's top tokens by volume. The watchlist keeps a
case file for mints the lookalike detection itself caught on earlier published pages, so the page can still show what was
found, when, and why, after they drop out of the top 60. It is loaded from lookalike_watchlist.json (in the repo root).

Rules:
- Only a mint the lookalike detection caught on a published page goes in, recorded with the first and last time it was detected (keys
  first_flagged_utc / last_flagged_utc) and the
  reason (the ticker, the asset it reads as, the lookalike letters, the canonical mint it is not).
- Its figures are frozen from the last published page that detected it, and labelled with that time. Nothing is fetched.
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


def load(path=None):
    """-> the list of watchlist entries ([] when the file is missing or unreadable: the page then simply has no watchlist).
    PVP_WATCHLIST_FILE (tests only) points at a pinned copy, so a mint the daily run adds cannot change a test's expectations."""
    path = path or os.environ.get("PVP_WATCHLIST_FILE") or WATCHLIST_PATH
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
        raise ValueError("%s is not a lookalike on that page; only mints the lookalike detection caught go on the watchlist" % address)
    s = trustmeter.score_for(payload, x)
    t = (payload.get("trust") or {}).get(address) or {}
    case = {k: x.get(k) for k in FROZEN}
    case.update({"as_of_utc": payload["meta"]["generated"], "trust_score": s["score"], "trust_band": s["band"], "red_flags": t.get("red_flags") or []})
    reason = {"symbol": x["symbol"], "looks_like": x["looks_like"], "canonical_mint": x["canonical_mint"], "level": x["level"], "letters": x.get("letters") or []}
    return reason, case


# --- building the watchlist from every published page (10 Dec 2026) --------------------------------------------------
# A "published run" is a version of docs/index.html on the first-parent history of the published branch (origin/main),
# counted once per snapshot time (meta.generated): later commits that only re-render the same snapshot are not new runs.
PUBLISHED_REF = "origin/main"
FIXTURE_DIR = "fixtures/snapshots"


def _git(*args):
    import subprocess
    r = subprocess.run(["git", "-C", HERE] + list(args), capture_output=True)
    return r.stdout if r.returncode == 0 else None


def published_pages(ref=PUBLISHED_REF):
    """-> [(commit, generated, payload)] for every first-parent commit on `ref` that changed docs/index.html, oldest first."""
    out = []
    log = _git("log", "--first-parent", "--reverse", "--format=%h", ref, "--", "docs/index.html")
    for c in (log or b"").decode().split():
        raw = _git("show", "%s:docs/index.html" % c)
        m = re.search(r'<script id="payload" type="application/json">(.*?)</script>', (raw or b"").decode("utf-8"), re.S)
        if not m:
            continue
        p = json.loads(m.group(1))
        out.append((c, p["meta"]["generated"], p))
    return out


def history_scan(ref=PUBLISHED_REF):
    """Scan every history/*.csv and snapshots/*.json (working tree and the published branch) for the two signals that are NOT the
    lookalike detection: the UNUSUAL SYMBOL flag (history) and nothing at all (snapshots hold only reserve and valuation).
    -> {"history": {file: [mints with UNUSUAL SYMBOL]}, "snapshots": [files], "note": ...}"""
    import csv
    import io
    files = set()
    for base in ("history", "snapshots"):
        d = os.path.join(HERE, base)
        if os.path.isdir(d):
            files |= {"%s/%s" % (base, f) for f in os.listdir(d)}
        tree = _git("ls-tree", "-r", "--name-only", ref, base)
        files |= {x for x in (tree or b"").decode().split() if x}
    hist, snaps = {}, []
    for f in sorted(files):
        raw = None
        if os.path.exists(os.path.join(HERE, f)):
            with open(os.path.join(HERE, f), "rb") as fh:
                raw = fh.read()
        else:
            raw = _git("show", "%s:%s" % (ref, f))
        if raw is None:
            continue
        if f.startswith("history/"):
            rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
            hist[f] = sorted(r["address"] for r in rows if "UNUSUAL SYMBOL" in (r.get("flags") or ""))
        else:
            snaps.append(f)
    return {"history": hist, "snapshots": snaps,
            "note": "history/*.csv has no lookalike result, only the general UNUSUAL SYMBOL flag (non-Latin characters in the ticker), "
                    "which is also set on tokens that do not read as a protected asset (e.g. the katakana ticker \u30af\u30de, "
                    "'The Odyssean Bear', on 7 Dec, and the double-struck X on 8 Dec). snapshots/*.json hold only reserve and valuation. Neither records what the "
                    "lookalike detection caught, so only the published pages decide the watchlist."}


def _short(m):
    return (m or "")[:6] + "\u2026"


def why_text(reason):
    letters = ", ".join(l.split(" ")[1] for l in reason.get("letters") or [])
    how = "once its lookalike letters (%s) are folded to Latin" % letters if letters else "in plain Latin letters"
    return "The ticker %s reads as %s %s, but its mint is not the one CoinGecko lists for %s (%s)." % (
        reason["symbol"], reason["looks_like"], how, reason["looks_like"], _short(reason.get("canonical_mint")))


def build(ref=PUBLISHED_REF, added=None):
    """-> the watchlist dict, built from every published page on `ref`. Only mints in a page's `lookalikes` list are included."""
    pages = published_pages(ref)
    runs = []                                   # one per distinct snapshot time, oldest first
    for c, gen, p in pages:
        if runs and runs[-1]["generated"] == gen:
            runs[-1]["last_commit"] = c
            runs[-1]["payload"] = p
        else:
            runs.append({"generated": gen, "first_commit": c, "last_commit": c, "payload": p})
    fixtures = {}
    fdir = os.path.join(HERE, FIXTURE_DIR)
    for f in sorted(os.listdir(fdir)) if os.path.isdir(fdir) else []:
        if f.endswith(".html"):
            raw = open(os.path.join(fdir, f), "rb").read()
            for c, gen, p in pages:
                if _git("show", "%s:docs/index.html" % c) == raw:
                    fixtures.setdefault(c, "%s/%s" % (FIXTURE_DIR, f))
    seen = {}
    for i, r in enumerate(runs):
        for x in r["payload"].get("lookalikes") or []:
            seen.setdefault(x["address"], []).append(i)
    entries = []
    for addr, idx in seen.items():
        first, last = runs[idx[0]], runs[idx[-1]]
        reason, case = case_from_page(last["payload"], addr)
        src_commit = last["last_commit"]
        src = ("%s (copy of the page published at %s)" % (fixtures[src_commit], src_commit)) if src_commit in fixtures else \
              ("docs/index.html as published at %s" % src_commit)
        nxt = runs[idx[-1] + 1] if idx[-1] + 1 < len(runs) else None
        if nxt is None:
            dropped = None
        else:
            here = addr in {y.get("address") for y in (nxt["payload"].get("rows") or []) + (nxt["payload"].get("lookalikes") or [])}
            dropped = "%s UTC (%s): %s" % (nxt["generated"], nxt["first_commit"],
                                           "on the page but not detected as a lookalike" if here else
                                           "not among the top %d tokens by 24h volume on that page, and not in its lookalike list" % len(nxt["payload"].get("rows") or []))
        # Where it was detected: among the run's top tokens (payload rows, the top --top by 24h volume, default 60) or only through the extra
        # USDT / USDC pool search (scan_lookalikes in pvp.py), which can find a lookalike outside the top 60 (8ru8En on 5 Dec).
        in_top = [i for i in idx if addr in {y.get("address") for y in runs[i]["payload"].get("rows") or []}]
        entries.append({
            "address": addr, "added_utc": added, "first_flagged_utc": first["generated"], "first_flagged_commit": first["first_commit"],
            "last_flagged_utc": last["generated"], "last_flagged_commit": last["last_commit"],
            "flagged_on": sorted({runs[i]["generated"][:10] for i in idx}), "published_runs_flagged": len(idx), "published_runs_total": len(runs),
            "in_top_runs": len(in_top), "outside_top_runs": [runs[i]["generated"] for i in idx if i not in in_top],
            "top_sizes": sorted({len(r["payload"].get("rows") or []) for r in runs}),
            "dropped_out": dropped, "why": why_text(reason), "reason": reason, "case": case, "source": src})
    # order: most published runs detected first, then the lookalike table's own order (severity, then valuation) on the page it was last detected on
    pos = {}
    for r in runs:
        lk = sorted(r["payload"].get("lookalikes") or [], key=lambda x: (-(x.get("severity") or 0), -(x.get("valuation_usd") or 0)))
        for i, x in enumerate(lk):
            pos[(r["generated"], x["address"])] = i
    entries.sort(key=lambda e: (-e["published_runs_flagged"], pos.get((e["last_flagged_utc"], e["address"]), 99), e["address"]))
    return {"about": "Pinned lookalike watchlist and case file (display only; see watchlist.py). Generated by `python3 watchlist.py --build` "
                     "from every published page (docs/index.html on the first-parent history of %s). Only mints the lookalike detection "
                     "caught on a published page; figures frozen from the last page that detected them. Never used for a score." % ref,
            "published_runs": [{"generated": r["generated"], "first_commit": r["first_commit"], "last_commit": r["last_commit"],
                                "lookalikes": sorted(x["address"] for x in r["payload"].get("lookalikes") or [])} for r in runs],
            "other_sources": history_scan(ref),
            "entries": entries}


def main(argv):
    if argv[:1] == ["--build"]:
        ref = argv[1] if len(argv) > 1 else PUBLISHED_REF
        added = None
        if os.path.exists(WATCHLIST_PATH):
            old = json.load(open(WATCHLIST_PATH, encoding="utf-8"))
            added = {e["address"]: e.get("added_utc") for e in old.get("entries") or []}
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        d = build(ref)
        for e in d["entries"]:
            e["added_utc"] = (added or {}).get(e["address"]) or today
        with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("lookalike_watchlist.json: %d entries from %d published runs" % (len(d["entries"]), len(d["published_runs"])))
        return 0
    p = payload_of_page(argv[0])
    out = []
    for m in argv[1:]:
        reason, case = case_from_page(p, m)
        out.append({"address": m, "reason": reason, "case": case})
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
