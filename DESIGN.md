# Paper vs Pocket design system

Dark only, quiet, and data first. The page should read like a well-made trading terminal, not a template. Section 10 lists the references studied and which of their patterns were adopted, and why. Every rule below is a CSS custom property in `page.py` (`:root`), so the page has a single source of truth.

## 1. Principles
1. **The gap is the product.** Every view leads with two numbers: *paper* (what the headline valuation says) and *pocket* (what the pools could pay out), plus the % lost. Everything else is supporting evidence.
2. **Violet means you can click it; band colours mean concern; data is neutral.** Violet (`--acc`) is used only on things you can act on: links, buttons, the active control, the focus ring, and the progress of a check you started. The band colours (green, amber, orange, red, grey) mean *concern level* and nothing else. Data marks that carry no verdict (the pools dot, history lines, the wallet's pocket bar, the cheapest-pool chip) are near-white `--data`, with paper in grey `--paper`. Checked by script: no non-interactive element is violet (section 11).
3. **Short lines, details on demand.** A bold label plus 1–2 lines. The method sits behind collapsed `<details>`.
4. **Never colour alone.** Every coloured chip keeps its word or icon (✓ ▲ ✕ ○).
5. **Real numbers only.** The hero and charts read the page's own payload. Nothing is hard-coded.

## 2. Colour (dark)
| Token | Value | Use |
|---|---|---|
| `--bg` | `#0a0b0f` | page canvas |
| `--s1` | `#111319` | cards / sections |
| `--s2` | `#161922` | raised: table header, inputs, nested panels |
| `--s3` | `#1d212b` | hover, pressed |
| `--line` | `#232733` | 1px hairlines |
| `--line2` | `#323847` | stronger borders (inputs, focus-adjacent) |
| `--ink` | `#eceef3` | primary text |
| `--ink2` | `#b6bcc9` | secondary text |
| `--mut` | `#8f96a6` | captions, labels (≥ 4.5:1 on `--s2`) |
| `--acc` | `#a78bfa` | the single accent: links, focus ring, active tab, primary button |
| `--acc2` | `#c4b5fd` | accent hover, accent text on dark tints |
| `--data` | `#e3e6ee` | neutral data marks: the pools dot, history lines and points, the wallet pocket bar, the best pool's edge |
| `--paper` | `#8f96a6` | the paper ring, the cheapest-pool chip edge, the selected size's outline |
| input border | `#6b7385` | form-field edge, 3:1 or better on every surface |
| `--acc-ink` | `#0a0b0f` | text on an accent fill |

**Band colours** (same meaning as the light-mode bands set on fake-lists: green = lower concern, amber = mixed, orange = high, red = very high, grey = no data). Each has a foreground for text on dark and a tinted background (≈12% alpha) for chips:

| Band | Text | Chip bg |
|---|---|---|
| low (green) | `#4ade80` | `rgba(74,222,128,.12)` |
| mid (amber) | `#facc15` | `rgba(250,204,21,.12)` |
| high (orange) | `#fb923c` | `rgba(251,146,60,.13)` |
| vhigh (red) | `#f87171` | `rgba(248,113,113,.13)` |
| none (grey) | `#cbd5e1` | `rgba(203,213,225,.10)` |

Violet does not sit near any band hue, and it is never used on a mark that only shows data. That keeps "clickable", "concern" and "just a number" apart.

## 3. Type
- **Sans:** system stack `ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI Variable", "Segoe UI", Inter, Roboto, "Helvetica Neue", Arial, sans-serif`. No web-font download and no CDN.
- **Mono:** `ui-monospace, "SF Mono", "JetBrains Mono", "Cascadia Mono", Menlo, Consolas, monospace` for mints and addresses.
- **Numbers:** `font-variant-numeric: tabular-nums` on every table, stat and money figure, so columns line up.
- **Scale** (px, size/line-height/weight/tracking):

| Step | Use | Size | LH | Wt | Tracking |
|---|---|---|---|---|---|
| display | hero figures | clamp(40, 6vw, 64) | 1.0 | 650 | -0.035em |
| h1 | page title | clamp(28, 3.6vw, 40) | 1.1 | 650 | -0.03em |
| h2 | section title | 22 (19 on mobile) | 1.25 | 620 | -0.02em |
| h3 | card title | 16 | 1.3 | 600 | -0.01em |
| body | text | 15 | 1.55 | 400 | 0 |
| small | secondary | 13.5 | 1.5 | 400 | 0 |
| caption | labels, chips | 12 | 1.4 | 550 | 0.01em |
| eyebrow | section kicker | 11.5 | 1 | 600 | 0.08em, uppercase |

## 4. Space, radius, elevation
- **Spacing (4 pt):** 4 · 8 · 12 · 16 · 20 · 24 · 32 · 40 · 56 · 80. Sections are 24 px apart, card padding is 24 px (16 on mobile), and the inside rhythm is 8 and 12.
- **Radius:** `--r-sm` 6 (chips, inputs), `--r` 10 (buttons, nested panels), `--r-lg` 14 (cards), `--r-xl` 20 (sections, drawer), 999 for pills.
- **Elevation:** surfaces are separated by a 1 px `--line` border and a 1 px inner top highlight (`inset 0 1px 0 rgba(255,255,255,.04)`). Only floating layers (the drawer, tooltips and the sticky nav) get a real shadow: `0 24px 48px -12px rgba(0,0,0,.6)`.
- **Max width:** 1200 px content and 720 px text measure.

## 5. Tables and numbers
- Sticky header on `--s2`, with 12 px uppercase-free labels in `--mut` and a 1 px bottom line.
- Rows are 44 px or taller, with a hairline divider and `--s3` on hover. Numbers are right-aligned and tabular.
- Loss cells show the number in its band colour on a faint tint. They never rely on the tint alone.
- At ≤ 700 px every table becomes stacked cards (label left, value right). Nothing scrolls sideways.

## 6. Motion
- 160 ms for hover and focus colour, 200 ms for transforms and opacity, and 240 ms for the drawer slide. Easing is `cubic-bezier(.2,.8,.2,1)`.
- Only `opacity`, `transform` and colour are animated, never layout.
- `@media (prefers-reduced-motion: reduce)` drops every transition and animation to 0.01 ms, and skeletons stop shimmering.

## 7. Components
- **Hero:** title, a one-line promise, then the *gap card*, built from the headline case in the payload: the paper value and the pocket value as two big numbers, a dumbbell on a labelled log axis (a hollow ring for paper, a solid dot for the pools, the dashed gap between them; the ×-ratio is written on its own line above the track so it never collides with the dot labels), and the % a $10k sale would lose. When the headline token is UNSTABLE, the UNSTABLE chip sits under the pools figure with the latest reading and the range of daily readings, so a "107.0× to 14.97M×" range never appears without its reason. Under it, three snapshot stats that link to the table and the wallet check.
- **Band chip:** icon + score + word, tinted with its band colour.
- **Trust meter:** a 0–100 linear track with band segments matching `TRUST_BANDS` (0–24 and 25–49 both red, as the colour key says the trust meter's High and Very high bands are; 50–79 amber; 80–100 green), the filled score and the band word. Linear from zero, so a bar is the right mark here.
- **States:** loading shows a skeleton of the result plus the determinate progress bar; empty shows an icon, one line and one action ("Clear filters"); errors show a red-tinted panel with the reason in plain words, and the Check button stays ready to try again; an unknown `#token=` link opens a "Not in this snapshot" drawer with a GeckoTerminal link.
- **Tables on phones:** each row becomes a card; the token name is the card title, the rest are label/value pairs. The tables carry explicit ARIA table roles so screen readers keep rows and columns when CSS stacks them.
- **Focus:** a 2 px `--acc` ring with a 2 px offset on every interactive element (`:focus-visible`). Token rows (Top gaps and lookalikes) and the sort headers are in the tab order: Enter or Space opens the row's drawer or sorts, and the sorted header carries `aria-sort`.
- **Lookalike and official marks:** a ticker that comes from the lookalike detection is never shown bare. It is quoted and set in a lighter weight (`“USDT”`, which in the 9 Dec data is really four non-Latin letters that render like USDT), followed by a red badge `⚠ LOOKALIKE of USDT`, the sentence "not the official Tether (USDT) token", the short mint (`8dus…DzFv`) and a "How we know" disclosure (a native `<details>`, so it opens with Enter, Space or a tap and needs no hover). The genuine SOL, USDC and USDT (the canonical mints the detection itself compares against) carry a green `✓ OFFICIAL MINT`. Both marks are an icon, a word and a screen-reader sentence, so colour is never the only signal; the glyph is `aria-hidden` and the sentence ("Lookalike, not the official Tether (USDT) token. Its ticker reads USDT.") is read instead of the homoglyph letters. They appear in the hero, case file, Top gaps (table and phone cards), the lookalike section, the drawer, Best pair, History chart titles, the wallet holdings table, the tour and trust sentences (as `“…” (lookalike of USDT)`), the Blink text and `og.png`. Wording is "lookalike, not the official …", never "scam" or "fraud": the page labels tokens, not people.
- **Same-name copy (no lookalike letters):** a token whose ticker is exactly a protected asset's letters but whose mint is not the canonical one (the watchlist's 8ru8…Cvxz, a plain-letter "USDC") gets the same red badge with a different word: `⚠ SAME-NAME COPY of USDC`, "not the official Circle (USDC) token", the short mint, and a How-we-know line that says the letters are plain and that a name is easy to copy, so the mint is the thing to compare. The word is chosen by the data (empty `letters` list), not by a list. "Impersonator" was considered and left out: Phantom and Jupiter use it about the behaviour of tokens in general, but on a single mint it states an intent the detector cannot know; "same-name copy" states only what was measured. Blink text uses the same two words (`⚠ SAME-NAME COPY of USDC, not the official Circle (USDC) token: “USDC” (8ru8…Cvxz)`); `docs/blink-data.json` now carries `looks_like` and `letters` for lookalike rows (display only) so Blink can name the asset and pick the word.
- **Watchlist cards:** each watchlist entry is a card with the same mark as everywhere else (quoted ticker, badge, "not the official … token", short mint linking to GeckoTerminal, How we know, Which letters?), a status line ("Not detected as a lookalike in this run" or "Detected as a lookalike again in this run"), then three columns that stack on a phone: Seen ("In the top 60 on 9 published runs over 4 days (5 Dec – 9 Dec), detected as a lookalike each time"; no run total such as "of 10", because the file keeps that bookkeeping on quiet days and it would go stale, or for a mint found only by the extra USDT/USDC pool search "Detected as a lookalike on 5 Dec through the extra USDT/USDC pool search, outside that run’s top 60"; then first seen and last seen), Why (the generator's sentence, with the lookalike ticker quoted and hidden from screen readers) and Last figures (valuation, token in pools, gap, the frozen trust chip, "As of …"). An "Archived figures" tag says they are not today's. Under the cards a dashed note carries the coverage line ("We only check the top 60 tokens by 24h volume each run, plus a pool search for USDT and USDC, so lookalikes outside both are not covered.") with a neutral ⓘ, so the watchlist is never read as "everything we checked". The words are what happened: "detected", "seen", "in the top 60"; never "flagged", which implied a wider check than 60 tokens. Every number is the file's own value through the page's own formatters.
- **Empty state and short list:** "No lookalikes this run: none among today's top 60 by volume." is a quiet bordered note with a neutral ○ (never a green check: absence from the top 60 is not a clean bill). A short Best pair run says so in an amber note ("▲ Short list: 14 of 20 tokens this time …"), an icon, a word and the same sentence as before.
- **Pool fee line and footer:** the fee line keeps the page's own text (`Pool fee 0.04% (base fee, can be higher · read from the Meteora DLMM pool account on Solana)`) but sets the figure in the strong ink, where it was read from in the quieter ink, and "base fee, can be higher" and, when a pool could not be read this run, "older reading: read on-chain on 7 Dec 2026" in the amber note colour (words, not only colour; the closing bracket stays with the date so it never wraps alone). The footer's notes become one paragraph each (the template separated them with line breaks), and the keys-and-plans note sits in its own bordered box so judges can find it; the wording is untouched.
- **Navigation on phones:** below 900 px the inline section links give way to a "Jump to" menu (a native `<details>`, so it works with keyboard and screen readers; Escape closes it). Below 600 px "Report a fake" moves into that menu, so the header never scrolls sideways at 360 px.
- **Cards on phones:** the summary line, then Loss $10k (visible even when the card is collapsed), then the rest; trust chips wrap inside the card.

## 8. Charts
Each chart answers one question. Its caption is the answer, worked out from the page's own numbers, or, where the answer is already printed right above it, says what the chart compares (the Best pair box states the chosen size's loss once; the chart under it is captioned "Estimated loss by sale size"). Values sit on the marks, so no chart needs a legend.

**Bars only where the scale starts at zero.** Bar length encodes size from a zero baseline, and a log scale has no zero, so on a log scale bar length means nothing (Few's bullet-graph spec and most chart guides say the same: use a dot when the scale does not start at zero). So:
- **Paper vs pocket (hero): dumbbell, log axis.** Two dots on one axis ($1 · $1k · $1M · $1B), joined by a dashed line labelled "21.31M× apart". Paper is a hollow grey ring (a number, not money you can get) and the pools a solid near-white dot; the same two symbols mark the two figures above it. A line under it says where the pool dot would sit on a straight scale ("under 0.01% of the way"), so the log axis is announced, not hidden.
- **Loss by sale size (Best pair): dot plot, log axis.** One row per size ($1k, $10k, $100k, $1M, plus the chosen size) in the cheapest eligible pool at that size. The track is shaded into the four loss bands (under 1%, 1–3%, 3–10%, over 10%) as quiet grey steps, like a bullet graph's qualitative ranges; the step boundaries are labelled 1%, 3%, 10%, with 0.01% and 100% at the ends (on phones: 0.01%, 1%, 10%). The dot takes its band colour and the value is written beside the row in the same colour. The selected size is outlined.
- **Per-pool loss meter:** the same shaded log track and a band-coloured dot, so a pool reads against the chart above it. A pool with no estimate shows no meter, only the sentence saying why.
- **History and drawer trends: small multiples, log lines.** One token and one series per chart. The first value is written left of its point and the last value right of it, so the line never crosses a label; the highest and lowest readings in between are written above the peak or below the valley. Two dotted, unlabelled guides mark the lowest and highest reading. Dates at the ends. The caption says whether the money in the pools fell, rose, held or swung (with the ×-swing and the range), and the note says "Log scale (equal steps are equal multiples)". Charts are drawn only for tokens with two or more daily readings; the History section says how many tokens are still waiting for a second reading, and a drawer with one reading says so in a sentence instead of drawing a lone dot.
- **Wallet bar: part-to-whole, linear from zero, so a bar.** "Of $1.07M on paper, about $157.4k could come out · linear scale", the pocket share and the lost dollars labelled at each end.
- **Colour:** data marks use neutral `--data` (near-white) and `--paper` (grey); concern levels use the band colours and nothing else; violet is never used on a chart, because nothing on a chart is clickable. A history line is therefore never read as a verdict or as a link. Marks are 3:1 or better and text 4.5:1 or better against what they sit on, checked by script (section 11).

## 9. Light mode
None. The page ships dark only (`color-scheme: dark`). One consistent look, so judges and the demo video see the same thing.

## 10. Research and patterns adopted
| Reference | Pattern | Adopted here as | Why |
|---|---|---|---|
| Linear (2024 UI redesign write-up) | Themes from a few inputs (base, accent, contrast); hierarchy by brightness, not size; neutral chrome with very little accent | Four neutral surfaces stepped by lightness, three text greys, one violet accent used only for "interactive" | Keeps the band colours as the only loud colour on the page, so concern stands out |
| Stripe ("Designing accessible color systems", 2019) | Ramps tuned to equal perceived lightness so every hue at a step has about the same contrast | The band colours were picked at matched lightness on dark (green #4ade80, amber #facc15, orange #fb923c, red #f87171) with text variants one step lighter for 4.5:1 | No band looks "louder" just because of its hue |
| Vercel Geist | System font stack, tabular figures, tight negative tracking on large numbers | `font-variant-numeric: tabular-nums` everywhere numbers sit in columns; -0.035em on display figures; no web font, no CDN | Numbers line up; zero font download |
| Stephen Few, Bullet Graph Design Specification | Qualitative ranges as quiet shades of one hue behind the measure; a dot instead of a bar when the scale doesn't start at zero | Loss tracks shaded in four grey steps behind a band-coloured dot | The 1%/3%/10% bands are visible without competing with the value |
| Datawrapper and Amy Cesal ("Accessible data viz is better data viz") | Takeaway titles; label directly, not with a legend; repeat units on labels | Every chart caption is a sentence with the number; values on the marks; "$1k / $10k / $100k / $1M" and "%" on every label | Less eye travel, works without colour |
| Log-scale guidance (ONS service manual; "never put bars on a log axis") | Avoid log unless the range forces it; say "log scale" where the eye lands; round power-of-ten ticks | Log only where ratios reach millions (hero, loss, history), each says so in text, ticks at $1/$1k/$1M/$1B and 0.01%…100% | The gap is often over 1,000,000×; a straight scale would show one bar and nothing else |
| WCAG 2.2 SC 1.4.3 / 1.4.11, dark chart palettes (GitLab Pajamas, Colourwise) | Text 4.5:1, marks 3:1; lighten series on dark rather than reuse light-mode hues; quiet gridlines | Lightened band hues; gridlines only slightly above the surface and treated as decoration | Checked in both colour schemes by script |
| NN/g on mobile tables; responsive-table pattern guides | Sticky headers; on phones, turn a row that is "an object" into a card | Sticky table header on desktop; at ≤700 px each token row becomes a card with the name, the gap and the loss first | Rows here are tokens you look up one at a time, so cards beat sideways scrolling |
| DexScreener, Birdeye, Arkham token pages | Lead with a few headline stats, then the list; dense rows; mint shortened in mono | Hero stats strip, a dense ranked table, mints shortened in mono (`8ru8…Cvxz`) and linked to GeckoTerminal | Familiar to Solana users; the screener reads like the tools they already use |
| NN/g on skeleton screens vs progress bars | Skeleton for the shape of short loads; a determinate progress bar for waits over about 10 s | Wallet check shows a skeleton of the result plus the existing determinate progress bar (it can take longer than 10 s) | The wait shows what is coming and how far along it is |

### Research and why: marking lookalike and official tokens
| Reference | What it does | Taken | Not taken, and why |
|---|---|---|---|
| [Jupiter token verification](https://docs.jup.ag/user-docs/launch/vrfd/token-verification) and [token pages](https://docs.jup.ag/user-docs/trade/spot/token-page) | A green check next to the ticker marks "the canonical version of that token"; unverified tokens carry a "Not Verified" warning; clicking a ticker lists every token that uses it; a similar-icon caution badge is "not a scam verdict" | The green check on the one canonical mint ("Official mint"), the same wording of what it means: this is the right mint, not an endorsement. The sentence under a lookalike names the mint to compare | Jupiter marks every non-verified token. This page marks only tokens its own detector matched to a protected asset, so the red badge says something specific |
| [Phantom: verified and unverified tokens](https://help.phantom.com/articles/understand-verified-and-unverified-tokens-in-phantom-38425812822419) | A purple check on verified tokens; a warning icon plus a sentence ("This token is unverified. Only interact with tokens you trust.") on others; "does not guarantee safety" | Icon + word + sentence, never an icon alone; the same careful disclaimer (a mark is a reason to check the mint) | Phantom's "unverified" is generic and its criteria are private; ours states why (letters, ticker, mint) |
| [Solflare: unverified tokens](https://help.solflare.com/en/articles/18314249-unverified-tokens) | Names impersonation as a risk and tells the user to compare the contract address with the official source | The advice is the "How we know" line: compare the mint, not the ticker | Solflare's tag also covers brand-new and thin tokens; ours is only about impersonation |
| [Solscan token reputation](https://info.solscan.io/solscan-token-reputation/) | Labels such as Suspicious and Scam, set from reports | Showing the reason beside the label | Accusatory labels. A detector can say "reads as USDT, is not the USDT mint"; it cannot say anyone meant harm, so the wording stays "lookalike" |
| [Phantom: hidden or flagged as spam](https://help.phantom.com/articles/why-is-my-token-hidden-or-flagged-as-spam-51665009279251) | Says tokens "use familiar names or logos to impersonate" and that "the contract or mint address is the most reliable way to confirm" | Ticker text is the thing the attacker controls | The ticker is quoted and de-emphasised (it is the untrusted part), and the mint, which cannot be faked, is shown short next to it | Strikethrough on the ticker: it reads as "deleted", and a screen reader would skip the very thing being warned about |

Design choices that follow: (1) the badge sits right after the ticker, in the same line, because the ticker is what people read; (2) red is the band colour for very high concern and a lookalike is capped at 24 inside that band, so the badge reuses it; (3) "Official mint" uses the low-concern green because it answers the same question from the other side (is this the right mint?), and it appears on only the three assets the detector protects by name; (4) everything is driven by the existing lookalike list and its cap, with no list of fake tokens kept in the page, the Worker or the Python server, and no score changes; (5) the Blink title is plain text, so it carries the same words (`⚠ LOOKALIKE of USDT, not the official Tether (USDT) token: “USDT” (8dus…DzFv)`).

## 11. How it is checked
- Contrast: the fake-lists sweep in `/workspace/fakelists/contrast/` (every visible text node, SVG text and marks, bars, form fields, hover and focus, light and dark, 1280, 390 and 360, main, every drawer, Best pair at two sizes), plus a second sweep over 34 page states (wallet loading, error, burn and invalid; empty search; unknown token; every details open; tooltips).
- No horizontal scroll at 320, 360, 375, 390, 1280, 1440 and 1920 px in any view (closed, every details open, jump menu open, every drawer, Best pair at each size); no console errors and no external requests in demo, test and live-data builds.
- No table scrolls sideways inside its own box at 1280, 1440 or 1920 either (11 Dec, f11 review: the wallet table was 1127px in its 1092px box and Top gaps 1163px on lookalike days, cutting the Status column and the trust chip). The fix is in the columns, not in hiding anything: on wide screens headers may take two lines, the token cell wraps inside itself (the badge moves under its ticker), and in Top gaps a range breaks at "to" and "as little as" sits above its amount; single numbers, chips, badges, trust chips and short mints never break. `PageLayout.test_tables_fit_at_1280_1440_1920_and_390` checks every table, closed and with every details open, on the committed page and the pinned 9 Dec (lookalike) and 10 Dec snapshots.
- Live data first: every check also runs on a page built from the 9 Dec live payload with outside-list chips and the pairs fixture (`livebuild.py`), not only on demo data, because the live headline is UNSTABLE and has longer labels.
- The contrast sweep folds each element's effective opacity into its colour and measures once more with every details fade-in frozen at 90%, so text that dips under 4.5:1 while it fades in is caught.
- Violet audit: no element that is not a link, button, input, summary or focusable control may be violet (hue 245–285).
- Marks: `tests/test_lookalike_marks.py` pins that every token in the lookalike list gets the lookalike mark, the genuine SOL, USDC and USDT get the official mark, nothing else gets either, zero lookalikes means zero lookalike marks, the rendered page shows the badge in the hero, case file, lookalike section, Top gaps and drawer, and the Blink text (Python and Worker twins) says the same. Contrast of both badges is in the sweep (both themes, hover and focus).

## 12. Review fixes (f11, 11 Dec 2026)
- **Social card:** `docs/og.png` is evergreen: the wordmark, the one-line promise, "Data provided by CoinGecko" and a panel that explains what every token gets (paper vs pocket bars, marked as an illustration; the LOOKALIKE and Official mint marks; the three trust bands). No date, no figure and no token, so it never shows an old headline next to a newer page and needs no daily regeneration. Made by `ui-work/og_evergreen.py` from this stylesheet.
- **Drawer focus:** opening a token or wallet drawer moves focus to its Close button; Esc or Close returns focus to the row, link or card that opened it.
- **Phones:** the Top gaps cards have no headers, so "Click a header to sort" is not shown there. The sticky "Sell size" bar on Best pair is two short rows (label over value, the three presets beside them, the slider below): at most 96px instead of about 130px at 360px, with 36px buttons.
- **Wording:** the filter is "Red flags only" (these are rule flags, not lookalike coverage); the hero says "6 days of snapshots" so it does not read against the watchlist's published-run counts.

