// Offline tests: run with `node --test test/` (no key, no network; fetch is mocked).
import test from "node:test";
import assert from "node:assert/strict";
import worker, { allowedCgPath, allowedRpc, takeToken, scoreWallet, b58, fmtUsd } from "../src/index.js";

const M = "8dusxw3ypZFFQ8Cv5eSY7QqrcyN3JtyEeeQKS5y3DzFv";
const TOLY = "86xCnPeV69n6t3DnyGvkKobf9FdN2H9oiVDdaMpo2MMY";

test("CoinGecko allow-list", () => {
  assert.ok(allowedCgPath("/onchain/networks/solana/tokens/multi/" + M, "?include=top_pools&include_composition=true"));
  assert.ok(allowedCgPath("/onchain/networks/solana/tokens/" + M + "/info", ""));
  assert.equal(allowedCgPath("/coins/markets", ""), null);
  assert.equal(allowedCgPath("/onchain/networks/solana/tokens/multi/" + M, "?x_cg_demo_api_key=abc"), null);
  assert.equal(allowedCgPath("/onchain/networks/eth/tokens/" + M, ""), null);
});

test("RPC allow-list", () => {
  assert.ok(allowedRpc({ jsonrpc: "2.0", method: "getBalance", params: [TOLY] }));
  assert.ok(allowedRpc({ jsonrpc: "2.0", method: "getTokenAccountsByOwner", params: [TOLY, { programId: "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA" }, { encoding: "base64" }] }));
  assert.equal(allowedRpc({ jsonrpc: "2.0", method: "sendTransaction", params: ["x"] }), false);
  assert.equal(allowedRpc([{ jsonrpc: "2.0", method: "getBalance", params: [TOLY] }]), false);
  assert.equal(allowedRpc({ jsonrpc: "2.0", method: "getAccountInfo", params: [M, { encoding: "jsonParsed" }] }), false);
});

test("rate limit", () => {
  let ok = 0;
  for (let i = 0; i < 10; i++) if (takeToken("1.2.3.4", 5, 1000)) ok++;
  assert.equal(ok, 5);
  assert.ok(takeToken("1.2.3.4", 5, 1000 + 60000));
});

test("scoring caps at the other side of the pool", () => {
  const s = scoreWallet({ A: 1000000n }, { A: { decimals: 0, price_usd: "1", total_reserve_in_usd: "1000000", _tok: 1000000, _quo: 100 } });
  assert.equal(Math.round(s.paper_usd), 1000000);
  assert.equal(Math.round(s.pocket_usd), 100);
  assert.equal(b58(new Uint8Array([0, 1])), "12");
  assert.equal(fmtUsd(1.5e9), "$1.50B");
});

test("proxy never forwards a disallowed path and never leaks the key", async () => {
  const env = { COINGECKO_DEMO_API_KEY: "test-key-not-a-real-one", SITE_URL: "https://sl6an2165.github.io/paper-vs-pocket/" };
  let seen = [];
  globalThis.fetch = async (u, init) => { seen.push([String(u), init]); return new Response(JSON.stringify({ data: [] }), { status: 200 }); };
  const bad = await worker.fetch(new Request("https://w/cg/coins/list"), env, {});
  assert.equal(bad.status, 403);
  assert.equal(seen.length, 0);
  const ok = await worker.fetch(new Request("https://w/cg/onchain/networks/solana/tokens/" + M + "/info"), env, {});
  assert.equal(ok.status, 200);
  assert.equal(seen[0][1].headers["x-cg-demo-api-key"], env.COINGECKO_DEMO_API_KEY);
  assert.ok(!(await ok.text()).includes(env.COINGECKO_DEMO_API_KEY));
});

test("Blink metadata and CORS headers", async () => {
  const env = { SITE_URL: "https://sl6an2165.github.io/paper-vs-pocket/" };
  const r = await worker.fetch(new Request("https://w/api/actions/liquidity-check"), env, {});
  assert.equal(r.headers.get("Access-Control-Allow-Origin"), "*");
  assert.equal(r.headers.get("X-Action-Version"), "2.4");
  const j = await r.json();
  assert.equal(j.links.actions.length, 2);
  assert.equal(j.links.actions[1].href, "/api/actions/liquidity-check?wallet=me");
});

test("Blink token check answers from the published snapshot", async () => {
  const env = { SITE_URL: "https://sl6an2165.github.io/paper-vs-pocket/" };
  const payload = JSON.stringify({ rows: [{ address: M, symbol: "USDT", valuation_usd: 8.6e10, token_side_reserve_all_pools_usd: 6600, gap_ratio: 1.3e7, sell_1k_loss_pct_main: 13.2, sell_10k_loss_pct_main: 60.3 }], trust: { [M]: { red_flags: ["Top 10 holders own 99.4% of supply."] } }, meta: { generated: "2026-12-07 11:33" } });
  globalThis.fetch = async () => new Response('<script id="payload" type="application/json">' + payload + "</script>");
  const r = await worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + M, { method: "POST", body: JSON.stringify({ account: TOLY }) }), env, {});
  const j = await r.json();
  assert.equal(j.links.next.action.type, "completed");
  assert.match(j.links.next.action.title, /\$86\.00B on paper, \$6\.60k in pools/);
  assert.match(j.links.next.action.description, /red flags/);
});
