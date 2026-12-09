// Liquidity trust meter in the Worker: the JS scorer must match tests/trust_meter_cases.json (the same file the Python scorer is tested against).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import worker from "../src/index.js";
import { trustScore, TRUST_NOT_IN_SNAPSHOT, LOOKALIKE_CAP, UNCHECKED_CAP, trustBand } from "../src/trustmeter.js";

const fx = JSON.parse(readFileSync(new URL("../../tests/trust_meter_cases.json", import.meta.url), "utf8"));
const byName = (n) => fx.cases.find((c) => c.name === n);
const SITE = "https://site.example/";

test("every shared fixture case gives the same answer in JavaScript as in Python", () => {
  assert.ok(fx.cases.length >= 20);
  for (const c of fx.cases) assert.deepEqual(trustScore(c.row, c.trust, c.is_lookalike), c.expect, c.name);
});

test("a lookalike with huge liquidity scores below a genuine token with little, and stays in the red band", () => {
  const f = byName("fake_high_liquidity"), g = byName("genuine_low_liquidity");
  const fs = trustScore(f.row, f.trust, f.is_lookalike), gs = trustScore(g.row, g.trust, g.is_lookalike);
  assert.ok(fs.score < gs.score);
  assert.equal(fs.level, "red");
  assert.ok(fs.score <= LOOKALIKE_CAP);
  assert.deepEqual(fs.items.filter((i) => /^(GAP|EXIT)/.test(i.key)), []); // no credit for its liquidity
  assert.deepEqual([80, 79, 50, 49, 25, 24, 0].map((s) => trustBand(s)[0]), ["Lower concern", "Mixed", "Mixed", "High concern", "High concern", "Very high concern", "Very high concern"]);
});

test("audit regressions: unchecked tokens stay at Mixed or below; the fuzz cases are not in the top band; USDC is scored", () => {
  const s = (n) => { const c = byName(n); return trustScore(c.row, c.trust, c.is_lookalike); };
  assert.ok(s("regress_500m_fake_with_real_USDC_pair_unchecked_new_pool").score <= 49);
  assert.equal(s("regress_500m_fake_with_real_USDC_pair_unchecked_old_unflagged_is_capped").score, UNCHECKED_CAP);
  assert.ok(s("regress_fake_with_mint_freeze_active_and_top10_99").score <= 79);
  assert.ok(s("regress_thin_rug_loses_60_percent_unchecked").score <= 49);
  assert.ok(s("regress_unstable_with_real_pair_unchecked").score <= 79);
  assert.ok(s("regress_SATINU_like_young_thin_unchecked").score <= 49);
  for (const n of ["established_USDC_unchecked_waived", "established_USDT_with_authorities_set_waived", "established_SOL_native"]) assert.equal(s(n).scored, true, n);
  assert.equal(s("circular_top10_100_MONERO_like").score, 15);
  assert.equal(s("clean_but_unchecked_is_capped_at_mixed").unchecked, true);
});

test("young-pool row says the liquidity is untested, and the points did not move", () => {
  const c = byName("pool_age_boundary_6_99_days");
  const r = trustScore(c.row, c.trust, c.is_lookalike);
  const y = r.items.find((i) => i.key === "YOUNG");
  assert.equal(y.label, "Main pool under 7 days old (liquidity untested)");
  assert.equal(y.points, -10);
  assert.equal(r.score, 40);
});

test("Blink: a snapshot token's answer leads with the trust line; a token outside the snapshot says it is not scored", async () => {
  const M = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv", OTHER = "11111111111111111111111111111112";
  const c = byName("fake_paired_with_fake_8dusxw_like");
  const snap = JSON.stringify({ generated: "2026-12-08 12:44", rows: [], lookalikes: [{ address: M, symbol: "USDT", ...c.row }],
    trust: { [M]: c.trust } });
  const call = (m) => worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + m, { method: "POST", body: "{}" }), { SITE_URL: SITE, COINGECKO_DEMO_API_KEY: "k" }, {});
  globalThis.fetch = async (u) => String(u).endsWith("blink-data.json") ? new Response(snap) : new Response(JSON.stringify({ data: [{ attributes: { symbol: "NEW", market_cap_usd: "1000000", total_reserve_in_usd: "5000" } }] }));
  let a = (await (await call(M)).json()).links.next.action;
  assert.match(a.description, /^Liquidity trust: 0\/100 \(Very high concern\)\. Moved by: .*lookalike of a major token \u221235.*Educational, not investment advice\./);
  assert.match(a.description, /Data provided by CoinGecko\./);
  assert.equal((a.description.match(/Educational, not investment advice/g) || []).length, 1);
  a = (await (await call(OTHER)).json()).links.next.action;
  assert.ok(a.description.startsWith(TRUST_NOT_IN_SNAPSHOT));
  assert.match(a.description, /live CoinGecko data/);
  for (const w of [/\bsafe\b/i, /\bbuy\b/i, /\bavoid\b/i]) assert.doesNotMatch(a.description, w);
});
