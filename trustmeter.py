"""Liquidity trust meter: a rule-based 0-100 data-quality score for a Solana token.

Not a verdict and not advice: it only summarises the flags this project already computes (CIRCULAR TVL, UNSTABLE,
CONCENTRATED, SUSPECT TOP POOL, lookalike mint, mint/freeze authority, paper-to-pocket gap, EXIT10k).
Start at 100, deduct the points in RULES, clamp to 0-100. Every point is shown to the reader.

Two rules go beyond plain deductions:
  1. A lookalike or impostor mint is hard-capped at LOOKALIKE_CAP (inside the red band), however much liquidity it shows.
  2. Pool liquidity is only credited when it can be trusted. It is NOT credited when the mint is a lookalike, the pool's
     other side is another lookalike, the pool's TVL is circular, or the other side is not a real asset (SOL, USDC, USDT or
     any token CoinGecko lists on Solana) while that pool holds most of the token's liquidity. Then the gap and exit-cost
     checks are replaced by one flat deduction, so liquidity can never rescue a fake.

The same function exists in JavaScript (worker/src/trustmeter.js). tests/trust_meter_cases.json pins both to the same
answers, so the page, README, Blink and Worker cannot drift apart.
"""

MINUS = "\u2212"
LOOKALIKE_CAP = 24
MATERIAL_POOL_SHARE = 0.5   # the main pool "carries" the token if it holds at least this share of its all-pool liquidity

# (key, label, points, flag, help). `flag` names the page's existing tooltip; `help` is used when there is none.
RULES = [
    ("LOOKALIKE", "Lookalike of a major token", -35, "",
     "The ticker reads like a major asset (USDT, USDC, SOL and others) but the mint is not the one CoinGecko lists. Compare the mint, not the ticker. Scores for lookalikes are capped inside the red band."),
    ("NOT_CREDITED", "Pool liquidity not counted", -50, "",
     "Liquidity only counts when the other side of the pool is a real asset and the pool value is not circular. Here it is not, so the gap and exit-cost checks get no credit."),
    ("CIRCULAR", "Pool value is circular", -20, "CIRCULAR TVL", ""),
    ("UNSTABLE", "Liquidity swings wildly", -20, "UNSTABLE", ""),
    ("OTHER_LOOKALIKE", "Paired with another lookalike", -10, "",
     "The other token in its main pool is itself a lookalike with no real value, so that side is not money a seller could receive."),
    ("SUSPECT", "Top pool is mostly the other token", -10, "SUSPECT TOP POOL", ""),
    ("MINT", "Mint authority still set", -10, "",
     "More of this token can still be created. Established issuers (for example Circle for USDC) keep this by design; it matters most for unknown tokens."),
    ("FREEZE", "Freeze authority still set", -10, "",
     "Balances can still be frozen by the authority. Established issuers keep this by design; it matters most for unknown tokens."),
    ("CONCENTRATED", "Concentrated-liquidity pool", -5, "CONCENTRATED", ""),
    ("GAP_100000", "Valuation 100,000\u00d7+ the money in pools", -30, "GAP>", ""),
    ("GAP_1000", "Valuation 1,000\u00d7+ the money in pools", -20, "GAP>", ""),
    ("GAP_100", "Valuation 100\u00d7+ the money in pools", -10, "GAP>", ""),
    ("EXIT_50", "Selling $10k loses 50%+", -20, "EXIT10k>", ""),
    ("EXIT_10", "Selling $10k loses 10%+", -10, "EXIT10k>", ""),
    ("MINT_OK", "Mint authority revoked", 0, "", "Supply is fixed: no more of this token can be created."),
    ("FREEZE_OK", "No freeze authority", 0, "", "Nobody can freeze balances of this token."),
    ("GAP_OK", "Valuation under 100\u00d7 the pools", 0, "GAP>", ""),
    ("EXIT_OK", "Selling $10k loses under 10%", 0, "EXIT10k>", ""),
]
RULE = {r[0]: r for r in RULES}
ORDER = {r[0]: i for i, r in enumerate(RULES)}
BANDS = [(80, "Higher", "green"), (50, "Mixed", "amber"), (25, "Low", "red"), (0, "Very low", "red")]
DISCLAIMER = "Educational, not investment advice."
UNSCORED_LINE = "Liquidity trust: not scored (not enough data for this token). " + DISCLAIMER
NOT_IN_SNAPSHOT_LINE = ("Liquidity trust: not scored (this token is not in the latest snapshot, so its pools and on-chain checks were not analysed). "
                        + DISCLAIMER)
REASONS = {
    "lookalike": "this mint is a lookalike",
    "other_lookalike": "the other side of its main pool is another lookalike",
    "circular": "its main pool's TVL is circular",
    "other_unreal": "the other side of its main pool is not a real asset and that pool holds most of its liquidity",
}


def band_of(score):
    for lo, name, level in BANDS:
        if score >= lo:
            return name, level
    return BANDS[-1][1], BANDS[-1][2]


def _item(key, detail=""):
    _, label, pts, flag, hlp = RULE[key]
    level = "green" if pts == 0 else ("red" if pts <= -20 else "amber")
    return {"key": key, "label": label, "points": pts, "level": level, "flag": flag, "help": hlp, "detail": detail}


def _gap_key(g):
    if g >= 100000:
        return "GAP_100000"
    if g >= 1000:
        return "GAP_1000"
    if g >= 100:
        return "GAP_100"
    return "GAP_OK"


def _exit_key(p):
    if p >= 50:
        return "EXIT_50"
    if p >= 10:
        return "EXIT_10"
    return "EXIT_OK"


def not_credited_reason(is_lookalike, other_lookalike, circular, other_real, share):
    if is_lookalike:
        return REASONS["lookalike"]
    if other_lookalike:
        return REASONS["other_lookalike"]
    if circular:
        return REASONS["circular"]
    if not other_real and (share is None or share >= MATERIAL_POOL_SHARE):
        return REASONS["other_unreal"]
    return ""


def trust_score(row, trust=None, is_lookalike=False):
    """Score one token row (a dict from the page payload) with its on-chain check (`trust`) and lookalike status.

    Returns {scored, score, band, level, items, capped, onchain, line}. `items` are sorted by points (worst first).
    A row whose pool partner is unknown (no `main_pool_other_real`) and that has no lookalike/circular flag, or with nothing
    measured at all, is returned unscored (never a default 100)."""
    row = row or {}
    trust = trust or {}
    flags = set(f for f in (row.get("flags") or "").split(" | ") if f)
    other_real = row.get("main_pool_other_real")
    unstable = bool(row.get("unstable"))
    circular = bool(row.get("circular_tvl")) or "CIRCULAR TVL" in flags
    other_lookalike = bool(row.get("main_pool_other_is_lookalike"))
    is_lookalike = bool(is_lookalike)
    if other_real is None and not (is_lookalike or other_lookalike or circular):
        # we cannot tell whether the liquidity is real, so we do not guess
        return {"scored": False, "score": None, "band": "Not scored", "level": "grey", "items": [], "capped": False,
                "onchain": False, "line": UNSCORED_LINE}
    ts, ra = row.get("main_pool_token_side_usd"), row.get("token_side_reserve_all_pools_usd")
    share = (ts / ra) if (ts is not None and ra is not None and ra > 0) else None
    items = []
    if is_lookalike:
        items.append(_item("LOOKALIKE"))
    if circular:
        items.append(_item("CIRCULAR"))
    if unstable:
        items.append(_item("UNSTABLE"))
    if other_lookalike:
        items.append(_item("OTHER_LOOKALIKE"))
    if "SUSPECT TOP POOL" in flags:
        items.append(_item("SUSPECT"))
    if "CONCENTRATED" in flags:
        items.append(_item("CONCENTRATED"))
    mint_set, freeze_set = trust.get("mint_authority_set"), trust.get("freeze_authority_set")
    if mint_set is not None:
        items.append(_item("MINT" if mint_set else "MINT_OK"))
    if freeze_set is not None:
        items.append(_item("FREEZE" if freeze_set else "FREEZE_OK"))
    reason = not_credited_reason(is_lookalike, other_lookalike, circular, bool(other_real), share)
    if reason:
        items.append(_item("NOT_CREDITED", reason))
    else:
        gap = row.get("gap_max") if (unstable and row.get("gap_max") is not None) else row.get("gap_ratio")
        if gap is not None:
            items.append(_item(_gap_key(gap)))
        loss = row.get("sell_10k_loss_pct_main")
        if loss is not None:
            items.append(_item(_exit_key(loss)))
    if not items:   # nothing was measured: say so rather than award a perfect score
        return {"scored": False, "score": None, "band": "Not scored", "level": "grey", "items": [], "capped": False,
                "onchain": False, "line": UNSCORED_LINE}
    items.sort(key=lambda i: (i["points"], ORDER[i["key"]]))
    score = max(0, min(100, 100 + sum(i["points"] for i in items)))
    capped = False
    if is_lookalike and score > LOOKALIKE_CAP:
        score, capped = LOOKALIKE_CAP, True
    band, level = band_of(score)
    res = {"scored": True, "score": score, "band": band, "level": level, "items": items, "capped": capped,
           "onchain": mint_set is not None or freeze_set is not None}
    res["line"] = line_of(res)
    return res


def line_of(res):
    """One plain sentence, identical in the README, the Blink and the page's accessible text."""
    s = "Liquidity trust: %d/100 (%s)." % (res["score"], res["band"])
    moved = [i for i in res["items"] if i["points"] < 0]
    if moved:
        s += " Moved by: " + "; ".join("%s %s%d" % (i["label"].lower(), MINUS, -i["points"]) for i in moved) + "."
    else:
        s += " No deductions."
    if res["capped"]:
        s += " Capped at %d because it is a lookalike mint." % LOOKALIKE_CAP
    if not res["onchain"]:
        s += " On-chain authority checks not run."
    return s + " " + DISCLAIMER


def score_for(payload, row):
    """Score a payload row using the payload's own trust checks and lookalike list."""
    lk = {x.get("address") for x in payload.get("lookalikes") or []}
    return trust_score(row, (payload.get("trust") or {}).get(row.get("address")), row.get("address") in lk)


def rules_markdown():
    """The points table as it appears in METHODOLOGY.md (a test keeps the file and the code in step)."""
    out = ["| Rule | Points |", "|---|---|"]
    for key, label, pts, flag, _ in RULES:
        out.append("| %s | %s |" % (label, ("%s%d" % (MINUS, -pts)) if pts < 0 else ("0 (shown as a green check)" if key.endswith("_OK") else "0")))
    out.append("")
    out.append("Bands: " + "; ".join("%d\u2013%d %s" % (lo, hi, n) for (lo, n, _), hi in zip(BANDS, [100] + [b[0] - 1 for b in BANDS[:-1]])) + ".")
    return "\n".join(out)


def rules_html():
    """The points table for the page's methodology section (same rules, same numbers)."""
    import html as _h
    rows = []
    for key, label, pts, flag, _ in RULES:
        p = ("%s%d" % (MINUS, -pts)) if pts < 0 else "0"
        rows.append("<tr><td>%s</td><td>%s</td></tr>" % (_h.escape(label), p))
    bands = "; ".join("%d&ndash;%d %s" % (lo, hi, n) for (lo, n, _), hi in zip(BANDS, [100] + [b[0] - 1 for b in BANDS[:-1]]))
    return ('<table class="tmtbl"><tbody>%s</tbody></table><p class="note">Bands: %s. Only the largest valuation-gap tier and the largest '
            'exit-cost tier apply.</p>' % ("".join(rows), bands))
