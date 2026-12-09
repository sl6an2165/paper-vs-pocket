"""Liquidity trust meter: a rule-based 0-100 data-quality score for a Solana token.

Not a verdict and not advice: it only summarises the flags this project already computes (CIRCULAR TVL, UNSTABLE, CONCENTRATED,
SUSPECT TOP POOL, THIN POOL, UNUSUAL SYMBOL, lookalike mint, mint/freeze authority, top-10 holders, pool age, the paper-to-pocket
gap, EXIT10k). Start at 100, deduct the points in RULES, clamp to 0-100. Every point is shown to the reader.

Rules that go beyond plain deductions:
  1. A lookalike or impostor mint is hard-capped at LOOKALIKE_CAP (inside the red band), however much liquidity it shows.
  2. A token without the on-chain check (mint/freeze authority, holders) can never score above UNCHECKED_CAP (the Mixed band).
     Established assets (wrapped SOL, USDC, USDT) are exempt: their authorities are known by design.
  3. Pool liquidity is only credited when it can be trusted. It is NOT credited when the mint is a lookalike, the pool's other
     side is another lookalike, the pool's TVL is circular, the main pool is under 7 days old or thin (under $50k), or the other
     side is not a real asset while that pool holds most of the token's liquidity. Then the gap and exit-cost checks are replaced
     by one flat deduction (never smaller than what those checks could cost), so liquidity can never rescue a fake.
  The "real asset" fact (`main_pool_other_real`) is decided when the data is built (pvp.py): wrapped SOL, USDC and USDT, or a
  CoinGecko-listed Solana token with a market cap of at least OTHER_SIDE_MIN_MCAP_USD.

The same function exists in JavaScript (worker/src/trustmeter.js). tests/trust_meter_cases.json pins both to the same
answers, so the page, README, Blink and Worker cannot drift apart.
"""

import math

MINUS = "\u2212"
LOOKALIKE_CAP = 24
UNCHECKED_CAP = 79          # without on-chain mint/freeze/holder checks a token can never reach the top band
MATERIAL_POOL_SHARE = 0.5   # the main pool "carries" the token if it holds at least this share of its all-pool liquidity
YOUNG_POOL_DAYS = 7         # a main pool younger than this has not been tested by time
THIN_POOL_USD = 50000       # same bar as the THIN POOL flag
TOP10_PCT = 90              # top-10 holders at or above this share of supply
OTHER_SIDE_MIN_MCAP_USD = 10000000   # a listed (non-core) token must be worth at least this to count as a real other side

# Assets the meter treats as established: the check for mint/freeze authority is not needed for them.
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
ESTABLISHED = {WSOL: "NATIVE_OK", USDC: "ISSUER_OK", USDT: "ISSUER_OK"}
CORE_REAL_MINTS = (WSOL, USDC, USDT)   # the only other sides that count as real without a market-cap check

# (key, label, points, flag, help). `flag` names the page's existing tooltip; `help` is used when there is none.
RULES = [
    ("LOOKALIKE", "Lookalike of a major token", -35, "",
     "The ticker reads like a major asset (USDT, USDC, SOL and others) but the mint is not the one CoinGecko lists. Compare the mint, not the ticker. Scores for lookalikes are capped inside the red band."),
    ("NOT_CREDITED", "Pool liquidity not counted", -50, "",
     "Liquidity only counts when it can be trusted: a real other side, a pool that is not circular, thin or brand new. Here it is not, so the gap and exit-cost checks get no credit."),
    ("UNSTABLE", "Liquidity swings wildly", -25, "UNSTABLE", ""),
    ("CIRCULAR", "Pool value is circular", -20, "CIRCULAR TVL", ""),
    ("TOP10", "Top 10 holders own 90%+", -10, "",
     "Ten wallets hold at least 90% of the supply (one of them may be a pool). Needs the on-chain holder check."),
    ("OTHER_LOOKALIKE", "Paired with another lookalike", -10, "",
     "The other token in its main pool is itself a lookalike with no real value, so that side is not money a seller could receive."),
    ("SUSPECT", "Top pool is mostly the other token", -10, "SUSPECT TOP POOL", ""),
    ("THIN", "Thin main pool", -10, "THIN POOL", ""),
    ("YOUNG", "Main pool under 7 days old (liquidity untested)", -10, "",
     "The main pool was created less than 7 days ago, so its liquidity has not been tested by time. New pools can be filled and drained quickly. Deducted when this is why liquidity is not counted."),
    ("UNUSUAL", "Ticker uses unusual letters", -10, "UNUSUAL SYMBOL", ""),
    ("MINT", "Mint authority still set", -10, "",
     "More of this token can still be created. Needs the on-chain check."),
    ("FREEZE", "Freeze authority still set", -10, "",
     "Balances can still be frozen by the authority. Needs the on-chain check."),
    ("CONCENTRATED", "Concentrated-liquidity pool", -5, "CONCENTRATED", ""),
    ("GAP_100000", "Valuation 100,000\u00d7+ the money in pools", -25, "GAP>", ""),
    ("GAP_1000", "Valuation 1,000\u00d7+ the money in pools", -20, "GAP>", ""),
    ("GAP_100", "Valuation 100\u00d7+ the money in pools", -10, "GAP>", ""),
    ("EXIT_50", "Selling $10k loses 50%+", -25, "EXIT10k>", ""),
    ("EXIT_10", "Selling $10k loses 10%+", -10, "EXIT10k>", ""),
    ("MINT_OK", "Mint authority revoked", 0, "", "Supply is fixed: no more of this token can be created."),
    ("FREEZE_OK", "No freeze authority", 0, "", "Nobody can freeze balances of this token."),
    ("GAP_OK", "Valuation under 100\u00d7 the pools", 0, "GAP>", ""),
    ("EXIT_OK", "Selling $10k loses under 10%", 0, "EXIT10k>", ""),
    ("ISSUER_OK", "Stablecoin issuer keeps authority by design", 0, "",
     "The issuer keeps mint and freeze authority by design (as Circle does for USDC and Tether for USDT), so these are not penalised and the on-chain check is not needed."),
    ("NATIVE_OK", "Native asset, no mint or freeze authority", 0, "",
     "Wrapped SOL is the native asset: its mint has no mint authority and no freeze authority by design, so the on-chain check is not needed."),
]
RULE = {r[0]: r for r in RULES}
ORDER = {r[0]: i for i, r in enumerate(RULES)}
NEUTRAL = ("ISSUER_OK", "NATIVE_OK")   # zero points, shown as a grey note rather than a green check
BANDS = [(80, "Lower concern", "green"), (50, "Mixed", "amber"), (25, "High concern", "red"), (0, "Very high concern", "red")]
DISCLAIMER = "Educational, not investment advice."
UNSCORED_LINE = "Liquidity trust: not scored (not enough data for this token). " + DISCLAIMER
NOT_IN_SNAPSHOT_LINE = ("Liquidity trust: not scored (this token is not in the latest snapshot, so its pools and on-chain checks were not analysed). "
                        + DISCLAIMER)
REASONS = {
    "lookalike": "this mint is a lookalike",
    "other_lookalike": "the other side of its main pool is another lookalike",
    "circular": "its main pool's TVL is circular",
    "young": "its main pool is under 7 days old, so the liquidity is untested",
    "thin": "its main pool holds under $50,000 (THIN POOL)",
    "other_unreal": "the other side of its main pool is not a real asset and that pool holds most of its liquidity",
}


def band_of(score):
    for lo, name, level in BANDS:
        if score >= lo:
            return name, level
    return BANDS[-1][1], BANDS[-1][2]


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _item(key, detail=""):
    _, label, pts, flag, hlp = RULE[key]
    level = "grey" if key in NEUTRAL else ("green" if pts == 0 else ("red" if pts <= -20 else "amber"))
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


def not_credited_reason(is_lookalike, other_lookalike, circular, young, thin, other_real, share):
    if is_lookalike:
        return REASONS["lookalike"]
    if other_lookalike:
        return REASONS["other_lookalike"]
    if circular:
        return REASONS["circular"]
    if young:
        return REASONS["young"]
    if thin:
        return REASONS["thin"]
    if not other_real and (share is None or share >= MATERIAL_POOL_SHARE):
        return REASONS["other_unreal"]
    return ""


def _unscored():
    return {"scored": False, "score": None, "band": "Not scored", "level": "grey", "items": [], "capped": False, "cap": None,
            "cap_reason": "", "onchain": False, "unchecked": False, "line": UNSCORED_LINE}


def trust_score(row, trust=None, is_lookalike=False):
    """Score one token row (a dict from the page payload) with its on-chain check (`trust`) and lookalike status.

    Returns {scored, score, band, level, items, capped, cap, cap_reason, onchain, unchecked, line}. `items` are sorted by points
    (worst first). A row whose pool partner is unknown (no `main_pool_other_real`) and that has no lookalike/circular flag, or with
    nothing measured at all, is returned unscored (never a default 100). Established assets (wrapped SOL, USDC, USDT) do not need the
    pool-partner fact or the on-chain check. A token without the on-chain check can never score above UNCHECKED_CAP."""
    row = row or {}
    trust = trust or {}
    flags = set(f for f in (row.get("flags") or "").split(" | ") if f)
    established = ESTABLISHED.get(row.get("address"))
    other_real = True if established else row.get("main_pool_other_real")
    unstable = bool(row.get("unstable"))
    circular = bool(row.get("circular_tvl")) or "CIRCULAR TVL" in flags
    other_lookalike = bool(row.get("main_pool_other_is_lookalike"))
    is_lookalike = bool(is_lookalike)
    if other_real is None and not (is_lookalike or other_lookalike or circular):
        return _unscored()   # we cannot tell whether the liquidity is real, so we do not guess
    ts, ra = row.get("main_pool_token_side_usd"), row.get("token_side_reserve_all_pools_usd")
    share = (ts / ra) if (ts is not None and ra is not None and ra > 0) else None
    age = row.get("pool_age_days")
    matters = share is None or share >= MATERIAL_POOL_SHARE   # a young or thin main pool only counts when it carries the token's liquidity
    young = _num(age) and age < YOUNG_POOL_DAYS and matters
    thin = "THIN POOL" in flags and matters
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
    if thin:
        items.append(_item("THIN"))
    if "UNUSUAL SYMBOL" in flags:
        items.append(_item("UNUSUAL"))
    top10 = trust.get("top10_pct")
    if _num(top10) and top10 >= TOP10_PCT:
        items.append(_item("TOP10"))
    mint_set, freeze_set = trust.get("mint_authority_set"), trust.get("freeze_authority_set")
    if established:
        items.append(_item(established))
    else:
        if mint_set is not None:
            items.append(_item("MINT" if mint_set else "MINT_OK"))
        if freeze_set is not None:
            items.append(_item("FREEZE" if freeze_set else "FREEZE_OK"))
    reason = not_credited_reason(is_lookalike, other_lookalike, circular, young, thin, bool(other_real), share)
    if reason:
        items.append(_item("NOT_CREDITED", reason))
        if reason == REASONS["young"]:   # not stacked on lookalike / circular reasons, which already remove the credit
            items.append(_item("YOUNG"))
    else:
        gap = row.get("gap_max") if (unstable and row.get("gap_max") is not None) else row.get("gap_ratio")
        if gap is not None:
            items.append(_item(_gap_key(gap)))
        loss = row.get("sell_10k_loss_pct_main")
        if loss is not None:
            items.append(_item(_exit_key(loss)))
    if not items:   # nothing was measured: say so rather than award a perfect score
        return _unscored()
    items.sort(key=lambda i: (i["points"], ORDER[i["key"]]))
    score = max(0, min(100, 100 + sum(i["points"] for i in items)))
    onchain = mint_set is not None or freeze_set is not None
    unchecked = not onchain and not established
    cap, cap_reason = None, ""
    if is_lookalike and score > LOOKALIKE_CAP:
        score, cap, cap_reason = LOOKALIKE_CAP, LOOKALIKE_CAP, "lookalike"
    if unchecked and score > UNCHECKED_CAP:
        score, cap, cap_reason = UNCHECKED_CAP, UNCHECKED_CAP, "unchecked"
    band, level = band_of(score)
    res = {"scored": True, "score": score, "band": band, "level": level, "items": items, "capped": cap is not None, "cap": cap,
           "cap_reason": cap_reason, "onchain": onchain, "unchecked": unchecked}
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
    if res["cap_reason"] == "lookalike":
        s += " Capped at %d because it is a lookalike mint." % LOOKALIKE_CAP
    if res["unchecked"]:
        s += " Unchecked: on-chain checks were not run, so the score cannot exceed %d." % UNCHECKED_CAP
    return s + " " + DISCLAIMER


def score_for(payload, row):
    """Score a payload row using the payload's own trust checks and lookalike list."""
    lk = {x.get("address") for x in payload.get("lookalikes") or []}
    return trust_score(row, (payload.get("trust") or {}).get(row.get("address")), row.get("address") in lk)


def rules_markdown():
    """The points table as it appears in METHODOLOGY.md (a test keeps the file and the code in step)."""
    out = ["| Rule | Points |", "|---|---|"]
    for key, label, pts, flag, _ in RULES:
        out.append("| %s | %s |" % (label, ("%s%d" % (MINUS, -pts)) if pts < 0 else ("0 (grey note)" if key in NEUTRAL else ("0 (shown as a green check)" if key.endswith("_OK") else "0"))))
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
