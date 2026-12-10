"""
Lookalike / impersonation alert for Solana tokens.

A token is flagged when its symbol, once Unicode lookalike letters are folded to
Latin (e.g. Armenian "Ս", Cyrillic "Ѕ", Cherokee "Ꭰ", Cyrillic "Т" -> "USDT"),
matches a protected major asset, but its mint is NOT the canonical Solana mint
that CoinGecko lists for that asset (/coins/list?include_platform=true).

Educational screening only. A match is a reason to double-check a mint, not
proof that anyone intends to deceive.
"""
import unicodedata

# CoinGecko coin ids whose Solana mint is treated as canonical for the symbol.
PROTECTED = {
    "USDT": "tether",
    "USDC": "usd-coin",
    "SOL": "wrapped-solana",
    "JUP": "jupiter-exchange-solana",
    "BONK": "bonk",
    "WIF": "dogwifcoin",
    "JTO": "jito-governance-token",
    "PYTH": "pyth-network",
    "RAY": "raydium",
    "PYUSD": "paypal-usd",
    "TRUMP": "official-trump",
    "PUMP": "pump-fun",
}
# Used when /coins/list is not available (test mode). Verified against CoinGecko.
FALLBACK_CANONICAL = {
    "USDT": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "SOL": "So11111111111111111111111111111111111111112",
}

# Who issues each of the three assets the page marks "Official mint" (wording only: the mints themselves are FALLBACK_CANONICAL above,
# the detection is unchanged). Used for "lookalike, not the official Tether (USDT) token".
ISSUER = {"USDT": "Tether", "USDC": "Circle", "SOL": "Solana"}

# Lookalike letters -> Latin. Small, hand-checked subset of Unicode confusables.
CONFUSABLES = {
    # Cyrillic
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "І": "I", "Ј": "J", "К": "K", "М": "M",
    "О": "O", "Р": "P", "Ѕ": "S", "Т": "T", "Х": "X", "У": "Y", "Ү": "Y", "Ԍ": "G", "Ԁ": "D",
    "а": "a", "с": "c", "е": "e", "і": "i", "ј": "j", "о": "o", "р": "p", "ѕ": "s", "х": "x",
    "у": "y", "ԁ": "d", "ԛ": "q", "ԝ": "w", "һ": "h", "ӏ": "l",
    # Greek
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
    "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X", "ο": "o", "ν": "v", "υ": "u", "ρ": "p",
    "ι": "i", "κ": "k", "τ": "t",
    # Armenian
    "Ս": "U", "Օ": "O", "Ո": "N", "Տ": "S", "ս": "u", "օ": "o", "հ": "h", "ց": "g", "ո": "n",
    "զ": "q",
    # Cherokee
    "Ꭰ": "D", "Ꭱ": "R", "Ꭲ": "T", "Ꭺ": "A", "Ᏼ": "B", "Ꮯ": "C", "Ꭼ": "E", "Ꮐ": "G",
    "Ꮋ": "H", "Ꭻ": "J", "Ꮶ": "K", "Ꮮ": "L", "Ꮇ": "M", "Ꮲ": "P", "Ꮪ": "S", "Ꮩ": "V",
    "Ꮃ": "W", "Ꮓ": "Z", "Ꮤ": "T", "Ꮖ": "I",
    # Latin look-alikes outside ASCII
    "ı": "i", "ʟ": "L", "ꓴ": "U", "ꓢ": "S", "ꓓ": "D", "ꓔ": "T", "ꓚ": "C", "Ꞵ": "B",
}
ZERO_WIDTH = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"}


def skeleton(text):
    """Fold a ticker to plain upper-case Latin letters and digits."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text)
    out = []
    for ch in t:
        if ch in ZERO_WIDTH:
            continue
        ch = CONFUSABLES.get(ch, ch)
        if ch.isascii() and ch.isalnum():
            out.append(ch.upper())
    return "".join(out)


def non_latin_letters(text):
    """Describe each non-ASCII character, e.g. 'Ս U+054D ARMENIAN CAPITAL LETTER SEH'."""
    seen = []
    for ch in text or "":
        if ord(ch) > 127:
            d = "%s U+%04X %s" % (ch, ord(ch), unicodedata.name(ch, "UNKNOWN"))
            if d not in seen:
                seen.append(d)
    return seen


def canonical_from_coins_list(coins):
    """
    From /coins/list?include_platform=true return
      canonical: {SYMBOL: mint of the protected CoinGecko coin on Solana}
      listed:    {mint: (coin_id, symbol upper, name)} for every coin with a Solana platform
    """
    canonical, listed = {}, {}
    by_id = {}
    for c in coins or []:
        plat = (c.get("platforms") or {}).get("solana")
        by_id[c.get("id")] = plat
        if plat:
            listed[plat] = (c.get("id"), (c.get("symbol") or "").upper(), c.get("name") or "")
    for sym, cid in PROTECTED.items():
        if by_id.get(cid):
            canonical[sym] = by_id[cid]
    for sym, mint in FALLBACK_CANONICAL.items():
        canonical.setdefault(sym, mint)
    return canonical, listed


def classify(symbol, name, mint, canonical, listed):
    """Return None, or a dict describing why this token resembles a protected asset."""
    sk = skeleton(symbol)
    target = sk if sk in canonical else None
    if not target:
        return None
    if mint == canonical[target]:
        return None
    odd = non_latin_letters(symbol)
    cg = listed.get(mint)
    if cg and cg[1] == target and not odd:
        level = "same ticker, different coin listed on CoinGecko"
        severity = 1
    elif odd:
        level = "lookalike letters, not the canonical mint"
        severity = 3
    else:
        level = "same ticker, not the canonical mint, not in CoinGecko's coin list"
        severity = 2
    return {
        "looks_like": target, "canonical_mint": canonical[target], "level": level,
        "severity": severity, "letters": odd,
        "coingecko_listing": ("%s (%s)" % (cg[2], cg[0])) if cg else "",
    }


def issuer_name(symbol):
    """"Tether (USDT)" for the three assets with a known issuer, else just the ticker."""
    return "%s (%s)" % (ISSUER[symbol], symbol) if symbol in ISSUER else symbol


def marked_symbol(mint, symbol, looks_like=None, canonical=None, same_name=False):
    """The ticker as Blink text shows it. Plain text only (a Blink title cannot be styled), so the mark is a word plus a glyph:
    a lookalike never appears as a bare ticker, and the genuine SOL, USDC and USDT say "official mint".
    Driven by the detection's own output (`looks_like` is set only for tokens in the lookalike list) and the canonical mints."""
    canonical = canonical or FALLBACK_CANONICAL
    sym = symbol or (mint[:6] if mint else "")
    if looks_like:
        looks_like = looks_like if isinstance(looks_like, str) else "a major token"
        word = "SAME-NAME COPY" if same_name else "LOOKALIKE"   # same_name: the ticker is the real one's letters exactly (no lookalike letters)
        return "\u26a0 %s of %s, not the official %s token: \u201c%s\u201d (%s\u2026%s)" % (word, looks_like, issuer_name(looks_like), sym, mint[:4], mint[-4:])
    if mint in canonical.values():
        return "%s (\u2713 official mint)" % sym
    return sym
