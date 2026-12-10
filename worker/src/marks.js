// Lookalike and official-mint marks for Blink text. JavaScript twin of lookalike.marked_symbol (lookalike.py): the mints are the
// canonical ones the lookalike detection compares against (lookalike.FALLBACK_CANONICAL), and a test pins the two lists together.
// A Blink title is plain text, so the mark is a word plus a glyph. Nothing here detects anything: `lookalikeOf` comes from the snapshot's lookalike list.
export const OFFICIAL_MINTS = {
  USDT: "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
  USDC: "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
  SOL: "So11111111111111111111111111111111111111112",
};
export const ISSUER = { USDT: "Tether", USDC: "Circle", SOL: "Solana" };
export function markedSymbol(mint, symbol, lookalikeOf, sameName) {
  const sym = symbol || mint.slice(0, 6);
  if (lookalikeOf) {
    const who = ISSUER[lookalikeOf] ? ISSUER[lookalikeOf] + " (" + lookalikeOf + ")" : lookalikeOf;
    return "\u26a0 " + (sameName ? "SAME-NAME COPY" : "LOOKALIKE") + " of " + lookalikeOf + ", not the official " + who + " token: \u201c" + sym + "\u201d (" + mint.slice(0, 4) + "\u2026" + mint.slice(-4) + ")";
  }
  if (Object.values(OFFICIAL_MINTS).includes(mint)) return sym + " (\u2713 official mint)";
  return sym;
}
