#!/usr/bin/env python3
"""Creates the SYNTHETIC sample files used by test mode. Shapes follow CoinGecko's documented responses
(https://docs.coingecko.com/demo/reference/tokens-data-contract-addresses). The numbers are INVENTED for testing."""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

def pool(addr, base, quote, dex, tvl, base_liq, quote_liq, vol24, buys, sells, created, fdv, mc):
    return {
        "id": "solana_" + addr, "type": "pool",
        "attributes": {
            "address": addr, "name": "SYNTHETIC POOL", "pool_created_at": created,
            "fdv_usd": None if fdv is None else str(fdv), "market_cap_usd": None if mc is None else str(mc),
            "reserve_in_usd": str(tvl),
            "base_token_liquidity_usd": None if base_liq is None else str(base_liq),
            "quote_token_liquidity_usd": None if quote_liq is None else str(quote_liq),
            "volume_usd": {"h24": str(vol24)},
            "transactions": {"h24": {"buys": buys, "sells": sells, "buyers": buys // 2, "sellers": sells // 2}},
        },
        "relationships": {
            "base_token": {"data": {"id": "solana_" + base, "type": "token"}},
            "quote_token": {"data": {"id": "solana_" + quote, "type": "token"}},
            "dex": {"data": {"id": dex, "type": "dex"}},
        },
    }

def token(addr, sym, name, price, fdv, mc, reserve_all, vol24, top_pool_id, launchpad=None):
    attrs = {"address": addr, "name": name, "symbol": sym, "decimals": 6, "price_usd": str(price),
             "fdv_usd": None if fdv is None else str(fdv), "market_cap_usd": None if mc is None else str(mc),
             "total_reserve_in_usd": str(reserve_all), "volume_usd": {"h24": str(vol24)}}
    if launchpad:
        attrs["launchpad_details"] = launchpad
    return {"id": "solana_" + addr, "type": "token", "attributes": attrs,
            "relationships": {"top_pools": {"data": [{"id": "solana_" + top_pool_id, "type": "pool"}]}}}

M = {k: "SYNTHETIC%s%s" % (k, "x" * (30 - len(k))) for k in "ABCDEFGH"}
P = {k: "SYNTHPOOL%s%s" % (k, "y" * (30 - len(k))) for k in "ABCDEFGHS"}
t = "2026-06-01T00:00:00Z"
pools = [
    pool(P["S"], SOL, USDC, "raydium", 90e6, 45e6, 45e6, 900e6, 50000, 50000, t, None, None),   # SOL/USDC: both money tokens -> skipped
    pool(P["A"], M["A"], SOL, "raydium", 30e6, 15e6, 15e6, 80e6, 20000, 21000, t, 500e6, 480e6),
    pool(P["B"], M["B"], SOL, "pumpswap", 200e3, 100e3, 100e3, 3e6, 9000, 12000, "2026-11-28T00:00:00Z", 20e6, None),
    pool(P["C"], M["C"], USDC, "orca", 4e6, 2e6, 2e6, 9e6, 3000, 2800, t, 80e6, None),
    pool(P["D"], M["D"], SOL, "pump-fun", 5e3, 2.5e3, 2.5e3, 100e3, 300, 200, "2026-12-04T00:00:00Z", 5e3, None),
    pool(P["E"], M["E"], SOL, "raydium", 1.2e6, 0.6e6, 0.6e6, 1.5e6, 900, 950, t, None, None),
    pool(P["F"], USDC, M["F"], "raydium", 600e3, 300e3, 300e3, 700e3, 400, 380, t, 60e6, 55e6),   # token of interest is the QUOTE side
    pool(P["G"], M["G"], SOL, "meteora-dlmm", 25e3, None, None, 400e3, 1500, 1700, "2026-12-01T00:00:00Z", 4e6, None),  # no composition
    pool(P["H"], M["H"], SOL, "raydium", 60e3, 30e3, 30e3, 250e3, 800, 900, t, 1e6, None),
]
tokens = [
    token(M["A"], "SAMA", "Sample Token A", 1.5, 500e6, 480e6, 40e6, 80e6, P["A"]),
    token(M["B"], "SAMB", "Sample Token B (thin)", 0.02, 20e6, None, 150e3, 3e6, P["B"]),
    token(M["C"], "SAMC", "Sample Token C (concentrated)", 0.8, 80e6, None, 3e6, 9e6, P["C"]),
    token(M["D"], "SAMD", "Sample Token D (bonding curve)", 5e-6, 5e3, None, 5e3, 100e3, P["D"],
          {"graduation_percentage": 2.16, "completed": False, "completed_at": None, "migrated_destination_pool_address": None}),
    token(M["E"], "SAME", "Sample Token E (no valuation)", 0.1, None, None, 1e6, 1.5e6, P["E"]),
    token(M["F"], "SAMF", "Sample Token F (quote side)", 3.0, 60e6, 55e6, 800e3, 700e3, P["F"]),
    token(M["G"], "SAMG", "Sample Token G (no composition)", 0.004, 4e6, None, 90e3, 400e3, P["G"]),
    token(M["H"], "=SAMH", "<img src=x onerror=alert(1)>", 0.001, 1e6, None, 40e3, 250e3, P["H"]),
]
json.dump({"data": pools, "included": []}, open(os.path.join(HERE, "pools_top.json"), "w"), indent=1)
json.dump({"data": tokens, "included": pools}, open(os.path.join(HERE, "tokens_multi.json"), "w"), indent=1)
print("fixtures written")
