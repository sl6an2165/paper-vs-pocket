/*
 * Paper vs Pocket: keyless proxy + read-only Solana Action (Blink) on Cloudflare Workers.
 *
 *   GET  /health
 *   GET  /cg/onchain/networks/solana/tokens/multi/{mints}?include=top_pools&include_composition=true
 *   GET  /cg/onchain/networks/solana/tokens/{mint}[/info]
 *        -> CoinGecko with the server-side key (secret COINGECKO_DEMO_API_KEY). Allow-listed paths only,
 *           cached at the edge, rate-limited per client IP.
 *   POST /rpc   single JSON-RPC request; methods: getBalance, getTokenAccountsByOwner (base64),
 *               getAccountInfo (base64), getTokenLargestAccounts. Relayed to SOLANA_RPC_URL (optional secret) server-side.
 *   GET  /actions.json, GET|OPTIONS|POST /api/actions/liquidity-check   read-only Solana Action:
 *        ?mint=<mint> (token) or ?wallet=me (the account the Blink client sends). Nothing is ever signed.
 *
 * The key never leaves the Worker; responses never echo it. Educational, not investment advice.
 */
import { trustScore, TRUST_NOT_IN_SNAPSHOT } from "./trustmeter.js";
import { markedSymbol } from "./marks.js";
const CG_BASE = "https://api.coingecko.com/api/v3";
const ACTION_PATH = "/api/actions/liquidity-check";
const WSOL = "So11111111111111111111111111111111111111112";
const PROGRAMS = ["TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"];
const B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
/* Burn addresses: anything sent here is gone for good (nobody holds a key), so a paper or pocket value is not meaningful. Same list as wallet.py. */
export const BURN_ADDRESSES = {
  "11111111111111111111111111111111": "the Solana System Program address",
  "1nc1nerator11111111111111111111111111111111": "the Solana incinerator address",
};
export function burnNote(addr) {
  const who = Object.prototype.hasOwnProperty.call(BURN_ADDRESSES, addr) ? BURN_ADDRESSES[addr] : null;
  return who ? "This is " + who + ", a burn address. Tokens sent here cannot be moved by anyone, so a paper or pocket value is not meaningful. Nothing was checked." : null;
}
const ADDR_RE = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
const NOTE = " Educational, not investment advice. Data provided by CoinGecko.";
const DATA_NOTE = " Data provided by CoinGecko."; // token answers: the trust line already carries "Educational, not investment advice."
export const ACTION_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization, Content-Encoding, Accept-Encoding",
  "X-Action-Version": "2.4",
  "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
};

/* ---------- allow-lists ---------- */
export function allowedCgPath(path, search) {
  const q = new URLSearchParams(search || "");
  const keys = [...q.keys()];
  let m = path.match(/^\/onchain\/networks\/solana\/tokens\/multi\/([1-9A-HJ-NP-Za-km-z,]+)$/);
  if (m) {
    const mints = m[1].split(",");
    if (mints.length < 1 || mints.length > 30 || !mints.every((x) => ADDR_RE.test(x))) return null;
    if (!keys.every((k) => k === "include" || k === "include_composition")) return null;
    if (q.get("include") && q.get("include") !== "top_pools") return null;
    if (q.get("include_composition") && q.get("include_composition") !== "true") return null;
    return path + (search || "");
  }
  m = path.match(/^\/onchain\/networks\/solana\/tokens\/([1-9A-HJ-NP-Za-km-z]{32,44})(\/info)?$/);
  if (m && keys.length === 0) return path;
  return null;
}

export function allowedRpc(body) {
  if (!body || Array.isArray(body) || body.jsonrpc !== "2.0" || typeof body.method !== "string") return false;
  const p = body.params || [];
  switch (body.method) {
    case "getBalance":
      return ADDR_RE.test(p[0] || "");
    case "getTokenLargestAccounts":
      return ADDR_RE.test(p[0] || "") && p.length <= 2;
    case "getAccountInfo":
      return ADDR_RE.test(p[0] || "") && (p[1] || {}).encoding === "base64";
    case "getTokenAccountsByOwner":
      return ADDR_RE.test(p[0] || "") && PROGRAMS.includes((p[1] || {}).programId) && (p[2] || {}).encoding === "base64";
    default:
      return false;
  }
}

/* ---------- rate limit (per isolate; optional Cloudflare RATE_LIMITER binding wins) ---------- */
const buckets = new Map();
export function takeToken(ip, perMin, now = Date.now()) {
  const b = buckets.get(ip) || { t: now, n: perMin };
  b.n = Math.min(perMin, b.n + ((now - b.t) / 60000) * perMin);
  b.t = now;
  if (b.n < 1) { buckets.set(ip, b); return false; }
  b.n -= 1;
  buckets.set(ip, b);
  if (buckets.size > 5000) buckets.clear();
  return true;
}
async function limited(request, env) {
  const ip = request.headers.get("cf-connecting-ip") || "local";
  if (env.RATE_LIMITER && env.RATE_LIMITER.limit) {
    const { success } = await env.RATE_LIMITER.limit({ key: ip });
    return !success;
  }
  return !takeToken(ip, parseInt(env.RATE_PER_MIN || "30", 10));
}

/* ---------- helpers ---------- */
function corsFor(env, request) {
  const origin = request.headers.get("Origin") || "";
  const site = (env.SITE_URL || "").replace(/\/paper-vs-pocket\/?$/, "").replace(/\/$/, "");
  const ok = !origin || origin === site || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin);
  return {
    "Access-Control-Allow-Origin": ok ? (origin || "*") : site,
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Accept",
    Vary: "Origin",
  };
}
function json(obj, status = 200, headers = {}) {
  return new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", ...headers } });
}
export function fmtUsd(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "n/a";
  const a = Math.abs(v);
  for (const [d, s] of [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "k"]]) if (a >= d) return "$" + (v / d).toFixed(2) + s;
  return "$" + v.toFixed(2);
}
export function b58(bytes) {
  let n = 0n;
  for (const x of bytes) n = n * 256n + BigInt(x);
  let s = "";
  while (n > 0n) { s = B58[Number(n % 58n)] + s; n /= 58n; }
  for (let i = 0; i < bytes.length && bytes[i] === 0; i++) s = "1" + s;
  return s;
}
function b64(s) { const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u; }
function u64(u, o) { let v = 0n; for (let i = 7; i >= 0; i--) v = v * 256n + BigInt(u[o + i]); return v; }

async function cgFetch(env, pathAndQuery, ctx) {
  if (!env.COINGECKO_DEMO_API_KEY) throw new Error("server has no CoinGecko key configured");
  const url = CG_BASE + pathAndQuery;
  const cache = typeof caches !== "undefined" ? caches.default : null;
  const cacheKey = new Request("https://cache.paper-vs-pocket/cg" + pathAndQuery);   // key-free cache key
  if (cache) { const hit = await cache.match(cacheKey); if (hit) return hit.json(); }
  const r = await fetch(url, { headers: { "x-cg-demo-api-key": env.COINGECKO_DEMO_API_KEY, accept: "application/json" } });
  if (!r.ok) throw new Error("CoinGecko answered HTTP " + r.status);
  const body = await r.json();
  if (cache) {
    const ttl = pathAndQuery.endsWith("/info") ? 43200 : 300;
    const put = cache.put(cacheKey, new Response(JSON.stringify(body), { headers: { "Cache-Control": "max-age=" + ttl, "Content-Type": "application/json" } }));
    if (ctx && ctx.waitUntil) ctx.waitUntil(put); else await put;
  }
  return body;
}
async function rpcCall(env, method, params) {
  const r = await fetch(env.SOLANA_RPC_URL || "https://api.mainnet-beta.solana.com", {
    method: "POST", headers: { "Content-Type": "application/json", "user-agent": "paper-vs-pocket-worker/1.0" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const j = await r.json().catch(() => ({ error: { message: "HTTP " + r.status } }));
  if (j.error) {
    const hint = env.SOLANA_RPC_URL ? "" : " (the public mainnet endpoint refuses Cloudflare Workers; set the SOLANA_RPC_URL secret to a provider URL, see DEPLOY.md)";
    throw new Error("RPC " + method + " refused: " + j.error.message + hint);
  }
  return j.result;
}

/* ---------- scoring (same model as wallet.py / the page) ---------- */
export function scoreWallet(amounts, tokens, lamports) {
  let paper = 0, pocket = 0, priced = 0;
  const mints = Object.keys(amounts);
  for (const m of mints) {
    const a = tokens[m];
    if (!a) continue;
    const price = parseFloat(a.price_usd);
    if (a.decimals === null || a.decimals === undefined || !(price > 0)) continue;
    const amt = Number(amounts[m]) / Math.pow(10, a.decimals);
    const p = amt * price;
    const R = parseFloat(a.total_reserve_in_usd) || 0;
    let get = R >= 1 ? (R * p) / (R + p) : 0;
    const ld = a.launchpad_details;
    if (ld && ld.completed === false && R < 10000) get = 0;
    if (R >= 1 && a._tok >= 1 && a._quo >= 0) get = Math.min(get, (a._quo * R) / a._tok);
    paper += p; pocket += get; priced += 1;
  }
  return { paper_usd: paper, pocket_usd: pocket, priced, held: mints.length, kept_pct: paper > 0 ? (100 * pocket) / paper : null };
}
export function absorbTokens(j, into) {
  const pools = {};
  (j.included || []).forEach((p) => { pools[p.id] = p; });
  (j.data || []).forEach((t) => {
    const a = t.attributes;
    try {
      const pid = t.relationships.top_pools.data[0].id, p = pools[pid];
      if (p) {
        const isBase = p.relationships.base_token.data.id === "solana_" + a.address;
        const tk = parseFloat(isBase ? p.attributes.base_token_liquidity_usd : p.attributes.quote_token_liquidity_usd);
        const qu = parseFloat(isBase ? p.attributes.quote_token_liquidity_usd : p.attributes.base_token_liquidity_usd);
        if (tk >= 1 && qu >= 0) { a._tok = tk; a._quo = qu; }
      }
    } catch (e) { /* no pool composition */ }
    into[a.address] = a;
  });
  return into;
}
/* Which mints to price first. Account order is arbitrary: cutting at N accounts used to drop native SOL and most of
 * the value of a big wallet. Native SOL (as wrapped SOL) first, then the largest raw balances (a heuristic: it ignores
 * decimals and price, but the value sits in the largest balances in practice). Same rule as wallet.prioritize(). */
export function prioritizeMints(amounts, lamports) {
  const rest = Object.keys(amounts).filter((m) => m !== WSOL).sort((a, b) => (amounts[a] > amounts[b] ? -1 : amounts[a] < amounts[b] ? 1 : a < b ? -1 : 1));
  const head = lamports > 0 || amounts[WSOL] ? [WSOL] : [];
  return head.concat(rest);
}
async function walletCheck(env, owner, ctx) {
  const lam = (await rpcCall(env, "getBalance", [owner])).value;
  const amounts = {};
  for (const prog of PROGRAMS) {
    const res = await rpcCall(env, "getTokenAccountsByOwner", [owner, { programId: prog }, { encoding: "base64" }]);
    for (const acc of res.value) {
      const d = b64(acc.account.data[0]);
      if (d.length < 72) continue;
      const mint = b58(d.slice(0, 32)), amt = u64(d, 64);
      if (amt === 0n) continue;
      amounts[mint] = (amounts[mint] || 0n) + amt;
    }
  }
  if (lam > 0) amounts[WSOL] = (amounts[WSOL] || 0n) + BigInt(lam);
  const max = parseInt(env.MAX_MINTS || "300", 10);
  const all = prioritizeMints(amounts, lam);
  const mints = all.slice(0, max);
  const tokens = {};
  for (let i = 0; i < mints.length; i += 30) {
    const path = "/onchain/networks/solana/tokens/multi/" + mints.slice(i, i + 30).join(",") + "?include=top_pools&include_composition=true";
    absorbTokens(await cgFetch(env, path, ctx), tokens);
  }
  const sel = {};
  mints.forEach((m) => { sel[m] = amounts[m]; });
  const s = scoreWallet(sel, tokens, lam);
  s.held = all.length;
  s.not_priced_over_limit = all.length - mints.length;
  return s;
}
/* Latest published numbers, read at request time (10 min edge cache) so no redeploy is needed after the daily run.
 * 1) docs/blink-data.json (small, written by pvp.py)  2) the page's embedded JSON  3) null: the caller asks CoinGecko live. */
// UNSTABLE numbers lead with the lowest daily reading and the range, never the latest reading alone.
export function headline(r) {
  const xr = (v) => (v ? Math.round(v).toLocaleString("en-US") + "x" : "n/a");
  if (r.unstable && r.reserve_min !== null && r.reserve_min !== undefined && r.reserve_max) {
    return {
      pools: "as little as " + fmtUsd(r.reserve_min) + " in pools (UNSTABLE)",
      lead: "UNSTABLE: pool liquidity ranged " + fmtUsd(r.reserve_min) + " to " + fmtUsd(r.reserve_max) + " over " + (r.days_seen || "several") + " daily runs (latest " + fmtUsd(r.token_side_reserve_all_pools_usd) + "), so no single reading is reliable. ",
      gap: (r.gap_min && r.gap_max) ? xr(r.gap_min) + " to " + xr(r.gap_max) : xr(r.gap_ratio),
    };
  }
  return { pools: fmtUsd(r.token_side_reserve_all_pools_usd) + " in pools", lead: "", gap: r.gap_ratio ? Math.round(r.gap_ratio) + "x" : "n/a" };
}
export function parseSnapshot(d) {
  const rows = {};
  (d.rows || []).forEach((x) => { rows[x.address] = x; });
  (d.lookalikes || []).forEach((x) => { if (!rows[x.address]) rows[x.address] = x; });
  const lk = {};
  (d.lookalikes || []).forEach((x) => { lk[x.address] = true; });
  return { rows, trust: d.trust || {}, lookalikes: lk, when: d.generated || (d.meta || {}).generated || "" };
}
async function snapshotRows(env) {
  const base = (env.SITE_URL || "").replace(/\/?$/, "/");
  try {
    const r = await fetch(base + "blink-data.json", { cf: { cacheEverything: true, cacheTtlByStatus: { "200-299": 600, "300-599": -1 } } });
    if (r.ok) return parseSnapshot(await r.json());
  } catch (e) { /* fall through to the page */ }
  try {
    const r = await fetch(env.SITE_URL, { cf: { cacheEverything: true, cacheTtlByStatus: { "200-299": 600, "300-599": -1 } } });
    const s = await r.text();
    return parseSnapshot(JSON.parse(s.split('type="application/json">')[1].split("</script>")[0]));
  } catch (e) { return null; }
}
function actionMeta(env, base) {
  return {
    type: "action", icon: (env.SITE_URL || base).replace(/\/?$/, "/") + "icon.png",
    title: "Paper vs Pocket: liquidity check",
    description: "What a Solana token or wallet is worth on paper vs what its pools could pay out. Read-only: nothing to sign." + NOTE,
    label: "Check",
    links: { actions: [
      { type: "post", label: "Check token", href: ACTION_PATH + "?mint={mint}", parameters: [{ name: "mint", label: "Token mint address", required: true }] },
      { type: "post", label: "Check my wallet", href: ACTION_PATH + "?wallet=me" },
    ] },
  };
}
function completed(env, title, description) {
  return { type: "post", message: title, links: { next: { type: "inline", action: {
    type: "completed", icon: (env.SITE_URL || "").replace(/\/?$/, "/") + "icon.png", label: "Done", title, description } } } };
}
async function tokenAction(env, mint, ctx) {
  const snap = (await snapshotRows(env)) || { rows: {}, trust: {}, lookalikes: {}, when: "" };
  let r = snap.rows[mint], src = "snapshot " + snap.when + " UTC";
  const trustLineText = r ? trustScore(r, snap.trust[mint], !!snap.lookalikes[mint]).line : TRUST_NOT_IN_SNAPSHOT;
  if (!r) {
    const j = await cgFetch(env, "/onchain/networks/solana/tokens/multi/" + mint + "?include=top_pools", ctx);
    const t = (j.data || [])[0];
    if (!t) throw new Error("CoinGecko has no onchain data for this mint");
    const a = t.attributes, R = parseFloat(a.total_reserve_in_usd) || 0;
    const v = parseFloat(a.market_cap_usd) || parseFloat(a.fdv_usd) || null;
    r = { symbol: a.symbol, valuation_usd: v, token_side_reserve_all_pools_usd: R, gap_ratio: v && R ? v / R : null,
      sell_1k_loss_pct_main: R >= 1 ? (100 * 1000) / (R + 1000) : null, sell_10k_loss_pct_main: R >= 1 ? (100 * 10000) / (R + 10000) : null };
    src = "live CoinGecko data";
  }
  const h = headline(r);
  const title = markedSymbol(mint, r.symbol, snap.lookalikes[mint] ? (r.looks_like || "a major token") : null, !!snap.lookalikes[mint] && Array.isArray(r.letters) && r.letters.length === 0) + ": " + fmtUsd(r.valuation_usd) + " on paper, " + h.pools;
  const pc = (x) => (x === null || x === undefined ? "n/a" : x.toFixed(2) + "%");
  let desc = h.lead + "Gap " + h.gap + ". Estimated loss selling $1k: " + pc(r.sell_1k_loss_pct_main) + "; selling $10k: " + pc(r.sell_10k_loss_pct_main) + "." + DATA_NOTE + " (" + src + ")";
  const t = snap.trust[mint];
  if (t && (t.red_flags || []).length) desc = "On-chain red flags: " + t.red_flags.join(" ") + " " + desc;
  if (r.flags) desc = "Flags: " + r.flags + ". " + desc;
  return completed(env, title, trustLineText + " " + desc);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const isAction = url.pathname === ACTION_PATH || url.pathname === "/actions.json";
    const cors = isAction ? ACTION_HEADERS : corsFor(env, request);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    try {
      if (url.pathname === "/health") return json({ ok: true, key_configured: !!env.COINGECKO_DEMO_API_KEY, rpc_configured: !!env.SOLANA_RPC_URL }, 200, cors);
      if (url.pathname === "/actions.json")
        return json({ rules: [{ pathPattern: "/liquidity-check", apiPath: ACTION_PATH }, { pathPattern: "/api/actions/**", apiPath: "/api/actions/**" }] }, 200, cors);
      if (await limited(request, env)) return json({ message: "Too many requests, try again in a minute." }, 429, cors);
      if (url.pathname.startsWith("/cg/") && request.method === "GET") {
        const p = allowedCgPath(url.pathname.slice(3), url.search);
        if (!p) return json({ message: "path not allowed" }, 403, cors);
        return json(await cgFetch(env, p, ctx), 200, { ...cors, "Cache-Control": "public, max-age=60" });
      }
      if (url.pathname === "/rpc" && request.method === "POST") {
        const body = await request.json().catch(() => null);
        if (!allowedRpc(body)) return json({ jsonrpc: "2.0", id: body && body.id, error: { code: -32601, message: "method or params not allowed" } }, 403, cors);
        const result = await rpcCall(env, body.method, body.params);
        return json({ jsonrpc: "2.0", id: body.id, result }, 200, cors);
      }
      if (url.pathname === ACTION_PATH && request.method === "GET") return json(actionMeta(env, url.origin), 200, cors);
      if (url.pathname === ACTION_PATH && request.method === "POST") {
        const body = await request.json().catch(() => ({}));
        if (url.searchParams.get("wallet") === "me") {
          const acct = (body && body.account) || "";
          if (!ADDR_RE.test(acct)) return json({ message: "No valid wallet account in the request." }, 400, cors);
          const burn = burnNote(acct);
          if (burn) return json(completed(env, "Burn address: no wallet value", burn + " Educational, not investment advice."), 200, cors);
          const s = await walletCheck(env, acct, ctx);
          return json(completed(env, "Your wallet: " + fmtUsd(s.paper_usd) + " on paper, about " + fmtUsd(s.pocket_usd) + " you could get out",
            s.held.toLocaleString("en-US") + " held; " + (s.held - s.not_priced_over_limit).toLocaleString("en-US") + " checked (SOL and largest first), " + s.priced.toLocaleString("en-US") + " have a CoinGecko price; " + s.not_priced_over_limit.toLocaleString("en-US") + " not checked. Kept if everything were sold: " + (s.kept_pct === null ? "n/a" : s.kept_pct.toFixed(1) + "%") + ". Live check: balances, CoinGecko prices and pool depth are read now, so it can differ from the saved wallet check on the page, which is from an earlier run (CoinGecko can start or stop pricing a token, and a price with almost nothing in the pools still counts on paper but gives about $0 in the pocket)." + NOTE), 200, cors);
        }
        const mint = (url.searchParams.get("mint") || "").trim();
        if (!ADDR_RE.test(mint)) return json({ message: "That is not a valid Solana mint address." }, 400, cors);
        return json(await tokenAction(env, mint, ctx), 200, cors);
      }
      return json({ message: "not found" }, 404, cors);
    } catch (e) {
      return json({ message: String(e.message || e).replace(/CG-[A-Za-z0-9]+/g, "[key]").slice(0, 200) }, 502, cors);
    }
  },
};
