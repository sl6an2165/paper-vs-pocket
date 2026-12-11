// Offline tests: run with `node --test test/` (no key, no network; fetch is mocked).
import test from "node:test";
import assert from "node:assert/strict";
import worker, { allowedCgPath, allowedRpc, takeToken, scoreWallet, b58, fmtUsd, prioritizeMints, parseSnapshot, headline, burnNote, BURN_ADDRESSES } from "../src/index.js";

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

const SITE = "https://sl6an2165.github.io/paper-vs-pocket/";
const WSOL = "So11111111111111111111111111111111111111112";

test("prioritizeMints: native SOL first, then largest raw balance, never account order", () => {
  const amounts = { A: 5n, B: 900n, C: 70n, D: 900n };
  assert.deepEqual(prioritizeMints(amounts, 1000), [WSOL, "B", "D", "C", "A"]);
  assert.deepEqual(prioritizeMints(amounts, 0), ["B", "D", "C", "A"]);
  assert.deepEqual(prioritizeMints({ ...amounts, [WSOL]: 3n }, 0)[0], WSOL);
});

function fakeMint(i) { const u = new Uint8Array(32); u[0] = 1 + (i % 250); u[1] = Math.floor(i / 250); u[31] = 7; return b58(u); }
function acct(mint, amount) {
  const raw = new Uint8Array(165);
  // decode base58 mint back to 32 bytes
  let n = 0n; for (const ch of mint) n = n * 58n + BigInt("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz".indexOf(ch));
  for (let i = 31; i >= 0; i--) { raw[i] = Number(n & 255n); n >>= 8n; }
  let a = BigInt(amount); for (let i = 0; i < 8; i++) { raw[64 + i] = Number(a & 255n); a >>= 8n; }
  return { account: { data: [Buffer.from(raw).toString("base64"), "base64"] } };
}

test("big wallet: SOL and the valuable token deep in account order are priced; batches stay inside limits", async () => {
  // 400 token accounts, the valuable one is the 351st in account order (the old code kept the first 150 and dropped SOL)
  const mints = Array.from({ length: 400 }, (_, i) => fakeMint(i));
  const rich = mints[350];
  const accounts = mints.map((m, i) => acct(m, m === rich ? 5_000_000_000 : 1 + (i % 50)));
  const cgUrls = [];
  globalThis.fetch = async (u, init) => {
    u = String(u);
    if (u.startsWith("https://rpc.test")) {
      const b = JSON.parse(init.body);
      let result;
      if (b.method === "getBalance") result = { value: 2_000_000_000 };           // 2 SOL
      else if (b.params[1].programId.startsWith("Tokenkeg")) result = { value: accounts };
      else result = { value: [] };
      return new Response(JSON.stringify({ jsonrpc: "2.0", id: 1, result }));
    }
    const m = new URL(u);
    cgUrls.push(m.pathname + m.search);
    const asked = m.pathname.split("/").pop().split(",");
    const data = asked.map((a) => ({ attributes: { address: a, decimals: a === WSOL ? 9 : 6, price_usd: a === WSOL ? "100" : (a === rich ? "0.5" : "0"), total_reserve_in_usd: a === WSOL ? "1000000" : "1000000" }, relationships: { top_pools: { data: [] } } }));
    return new Response(JSON.stringify({ data, included: [] }));
  };
  const env = { COINGECKO_DEMO_API_KEY: "k", SOLANA_RPC_URL: "https://rpc.test/x", SITE_URL: SITE, MAX_MINTS: "90" };
  const r = await worker.fetch(new Request("https://w/api/actions/liquidity-check?wallet=me", { method: "POST", body: JSON.stringify({ account: TOLY }) }), env, {});
  assert.equal(r.status, 200);
  const a = (await r.json()).links.next.action;
  // 2 SOL * $100 = $200, rich token 5e9 / 1e6 * 0.5 = $2,500 => paper about $2.7k, both present
  assert.match(a.title, /\$2\.70k on paper/);
  assert.match(a.description, /401 held; 90 checked \(SOL and largest first\), \d+ have a CoinGecko price; 311 not checked/);
  assert.equal(cgUrls.length, 3);                                                   // 90 mints = 3 batches of 30
  for (const u of cgUrls) {
    const [path, search] = u.split("?");
    assert.ok(allowedCgPath(path.replace(/^\/api\/v3/, ""), "?" + search), "batch must pass the CoinGecko allow-list: " + u);
    assert.ok(path.split("/").pop().split(",").length <= 30);
  }
  assert.ok(cgUrls[0].includes(WSOL), "native SOL is in the first batch");
  assert.ok(cgUrls[0].includes(rich), "the largest balance is in the first batch");
});

test("Blink wallet answer says it is a live check that can differ from the saved check on the page", async () => {
  globalThis.fetch = async (u, init) => {
    u = String(u);
    if (u.startsWith("https://rpc.test")) {
      const b = JSON.parse(init.body);
      const result = b.method === "getBalance" ? { value: 1_000_000_000 } : { value: [] };
      return new Response(JSON.stringify({ jsonrpc: "2.0", id: 1, result }));
    }
    const asked = new URL(u).pathname.split("/").pop().split(",");
    const data = asked.map((a) => ({ attributes: { address: a, decimals: 9, price_usd: "100", total_reserve_in_usd: "1000000" }, relationships: { top_pools: { data: [] } } }));
    return new Response(JSON.stringify({ data, included: [] }));
  };
  const env = { COINGECKO_DEMO_API_KEY: "k", SOLANA_RPC_URL: "https://rpc.test/x", SITE_URL: SITE };
  const r = await worker.fetch(new Request("https://w/api/actions/liquidity-check?wallet=me", { method: "POST", body: JSON.stringify({ account: TOLY }) }), env, {});
  assert.equal(r.status, 200);
  const a = (await r.json()).links.next.action;
  assert.match(a.description, /Live check: balances, CoinGecko prices and pool depth are read now/);
  assert.match(a.description, /can differ from the saved wallet check on the page/);
  assert.match(a.description, /Educational, not investment advice\. Data provided by CoinGecko\.$/);
});

test("Blink freshness: reads docs/blink-data.json first, then the page, then goes live to CoinGecko", async () => {
  const env = { COINGECKO_DEMO_API_KEY: "k", SITE_URL: SITE };
  const call = () => worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + M, { method: "POST", body: "{}" }), env, {});
  const snap = (when, valuation) => JSON.stringify({ generated: when, rows: [{ address: M, symbol: "AAA", valuation_usd: valuation, token_side_reserve_all_pools_usd: 1000, gap_ratio: 10 }], trust: {} });
  const seen = [];
  // 1) small JSON present
  globalThis.fetch = async (u) => { seen.push(String(u)); return String(u).endsWith("blink-data.json") ? new Response(snap("2026-12-08 09:00", 5e6)) : new Response("no", { status: 500 }); };
  let a = (await (await call()).json()).links.next.action;
  assert.match(a.title, /AAA: \$5\.00M on paper/);
  assert.match(a.description, /snapshot 2026-12-08 09:00 UTC/);
  assert.deepEqual(seen, [SITE + "blink-data.json"]);
  // 2) JSON missing: falls back to the page's embedded payload
  globalThis.fetch = async (u) => String(u).endsWith("blink-data.json") ? new Response("nope", { status: 404 }) : new Response('<script type="application/json">' + snap("2026-12-07 13:31", 7e6) + "</script>");
  a = (await (await call()).json()).links.next.action;
  assert.match(a.title, /\$7\.00M on paper/);
  // 3) both unavailable: live CoinGecko answer, no crash
  globalThis.fetch = async (u) => {
    u = String(u);
    if (u.includes("api.coingecko.com")) return new Response(JSON.stringify({ data: [{ attributes: { symbol: "LIVE", market_cap_usd: "2000000", total_reserve_in_usd: "1000" } }] }));
    return new Response("down", { status: 503 });
  };
  a = (await (await call()).json()).links.next.action;
  assert.match(a.title, /LIVE: \$2\.00M on paper/);
  assert.match(a.description, /live CoinGecko data/);
  assert.equal(parseSnapshot({ rows: [], meta: { generated: "x" } }).when, "x");
});

test("UNSTABLE tokens lead with the lowest reading and the range, not the latest reading", async () => {
  const h = headline({ unstable: true, reserve_min: 6600, reserve_max: 8.4186e8, days_seen: 4, token_side_reserve_all_pools_usd: 8.4186e8, gap_ratio: 98, gap_min: 98, gap_max: 1.3e7 });
  assert.equal(h.pools, "as little as $6.60k in pools (UNSTABLE)");
  assert.match(h.lead, /ranged \$6\.60k to \$841\.86M over 4 daily runs \(latest \$841\.86M\)/);
  assert.equal(h.gap, "98x to 13,000,000x");
  assert.equal(headline({ token_side_reserve_all_pools_usd: 5e6, gap_ratio: 20 }).pools, "$5.00M in pools");
  const env = { SITE_URL: SITE };
  const payload = JSON.stringify({ generated: "2026-12-08 12:00", rows: [{ address: M, symbol: "USDT", valuation_usd: 8.3e10, token_side_reserve_all_pools_usd: 8.4186e8, unstable: true, reserve_min: 6600, reserve_max: 8.4186e8, days_seen: 4, gap_ratio: 98, gap_min: 98, gap_max: 1.3e7 }] });
  globalThis.fetch = async () => new Response(payload);
  const j = await (await worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + M, { method: "POST", body: "{}" }), env, {})).json();
  assert.match(j.links.next.action.title, /as little as \$6\.60k in pools \(UNSTABLE\)/);
  assert.doesNotMatch(j.links.next.action.title, /841/);
});

test("burn addresses get a plain note, not a dollar value", async () => {
  assert.match(burnNote("11111111111111111111111111111111"), /System Program.*burn address.*not meaningful/);
  assert.match(burnNote("1nc1nerator11111111111111111111111111111111"), /incinerator/);
  assert.equal(burnNote(TOLY), null);
  assert.equal(burnNote("toString"), null);       // inherited object keys must not count
  assert.equal(Object.keys(BURN_ADDRESSES).length, 2);
  // through the real handler, with every network call mocked to fail: a burn address must never reach RPC or CoinGecko
  const realFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls++; throw new Error("network must not be used"); };
  try {
    const req = new Request("https://w.example/api/actions/liquidity-check?wallet=me", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ account: "11111111111111111111111111111111" }) });
    const res = await worker.fetch(req, { SITE_URL: "https://s.example/" }, { waitUntil() {} });
    const j = await res.json();
    assert.equal(res.status, 200);
    assert.match(j.message, /Burn address/);
    assert.doesNotMatch(JSON.stringify(j), /on paper/);
    assert.equal(calls, 0);
  } finally { globalThis.fetch = realFetch; }
});

import { markedSymbol, OFFICIAL_MINTS } from "../src/marks.js";
test("Blink text: a lookalike never shows as a bare ticker; the genuine SOL, USDC and USDT say official mint; nothing else is marked", async () => {
  assert.equal(markedSymbol(M, "USDT", "USDT"), "\u26a0 LOOKALIKE of USDT, not the official Tether (USDT) token: \u201cUSDT\u201d (8dus\u2026DzFv)");
  assert.equal(markedSymbol(OFFICIAL_MINTS.USDC, "USDC", null), "USDC (\u2713 official mint)");
  assert.equal(markedSymbol(OFFICIAL_MINTS.SOL, "SOL", null), "SOL (\u2713 official mint)");
  assert.equal(markedSymbol(TOLY, "BONK", null), "BONK");
  assert.equal(markedSymbol("8ru8EnAh6g8S2rQWji5xtvbGzh7p8v66hrtkAa85Cvxz", "USDC", "USDC", true), "\u26a0 SAME-NAME COPY of USDC, not the official Circle (USDC) token: \u201cUSDC\u201d (8ru8\u2026Cvxz)");
  assert.doesNotMatch(markedSymbol(M, "USDT", "USDT"), /scam|fraud|impersonat/i);
  const env = { SITE_URL: SITE };
  const row = { address: M, symbol: "USDT", looks_like: "USDT", valuation_usd: 8.3e10, token_side_reserve_all_pools_usd: 6600, gap_ratio: 1.3e7, sell_1k_loss_pct_main: 13, sell_10k_loss_pct_main: 60 };
  globalThis.fetch = async () => new Response(JSON.stringify({ generated: "2026-12-09 17:23", rows: [], lookalikes: [row], trust: {} }));
  const j = await (await worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + M, { method: "POST", body: "{}" }), env, {})).json();
  assert.match(j.links.next.action.title, /^\u26a0 LOOKALIKE of USDT, not the official Tether \(USDT\) token/);
  const ru = "8ru8EnAh6g8S2rQWji5xtvbGzh7p8v66hrtkAa85Cvxz";
  globalThis.fetch = async () => new Response(JSON.stringify({ generated: "2026-12-09 17:23", rows: [], lookalikes: [{ ...row, address: ru, symbol: "USDC", looks_like: "USDC", letters: [] }], trust: {} }));
  const c = await (await worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + ru, { method: "POST", body: "{}" }), env, {})).json();
  assert.match(c.links.next.action.title, /^\u26a0 SAME-NAME COPY of USDC, not the official Circle \(USDC\) token: \u201cUSDC\u201d \(8ru8\u2026Cvxz\)/);
  const usdt = OFFICIAL_MINTS.USDT;
  globalThis.fetch = async () => new Response(JSON.stringify({ generated: "2026-12-09 17:23", rows: [{ ...row, address: usdt, looks_like: undefined }], lookalikes: [], trust: {} }));
  const k = await (await worker.fetch(new Request("https://w/api/actions/liquidity-check?mint=" + usdt, { method: "POST", body: "{}" }), env, {})).json();
  assert.match(k.links.next.action.title, /^USDT \(\u2713 official mint\): /);
});
