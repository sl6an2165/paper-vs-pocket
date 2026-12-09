"""Rewrites tests/trust_meter_cases.json from trustmeter.py. Only run it after changing a rule on purpose, then READ the diff:
the fixture is what keeps the Python and JavaScript scorers honest, so a blind regeneration defeats it."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import trustmeter as t

gen_usdc, gen_usdt, gen_sol = t.USDC, t.USDT, t.WSOL

base = dict(main_pool_other_real=True, main_pool_other_is_lookalike=False, unstable=False, circular_tvl=False, flags="",
            gap_ratio=5.0, gap_max=None, sell_10k_loss_pct_main=0.4, main_pool_token_side_usd=9e6,
            token_side_reserve_all_pools_usd=1e7, pool_age_days=30.0)
OK = {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 40.0}
SET = {"mint_authority_set": True, "freeze_authority_set": True, "top10_pct": 99.0}


def r(**k):
    d = dict(base)
    d.update(k)
    return d


CASES = [
    ("clean_checked_established_token", r(), OK, False),
    ("clean_but_unchecked_is_capped_at_mixed", r(), None, False),
    ("genuine_low_liquidity", r(gap_ratio=150, sell_10k_loss_pct_main=12, flags="CONCENTRATED", main_pool_token_side_usd=2e4,
                                token_side_reserve_all_pools_usd=3e4), {"mint_authority_set": False, "freeze_authority_set": True, "top10_pct": 30.0}, False),
    ("fake_high_liquidity", r(gap_ratio=0.8, sell_10k_loss_pct_main=0.1, main_pool_token_side_usd=5e8,
                              token_side_reserve_all_pools_usd=6e8), OK, True),
    ("fake_paired_with_fake_8dusxw_like", r(main_pool_other_real=False, main_pool_other_is_lookalike=True, unstable=True,
                                            gap_ratio=1.26e7, gap_max=1.298e7, sell_10k_loss_pct_main=60.18,
                                            flags="UNSTABLE | SUSPECT TOP POOL | UNUSUAL SYMBOL"), {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 99.3}, True),
    ("fake_circular_6FUsoD_like", r(main_pool_other_real=False, main_pool_other_is_lookalike=True, unstable=True, circular_tvl=True,
                                    gap_ratio=4.8e9, gap_max=4.8e9, sell_10k_loss_pct_main=99.83, flags="UNSTABLE | CIRCULAR TVL"), None, True),
    ("circular_top10_100_MONERO_like", r(circular_tvl=True, gap_ratio=2654.3, sell_10k_loss_pct_main=1.36,
                                         flags="CIRCULAR TVL | CONCENTRATED"), {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 100.0}, False),
    ("shared_pool_with_unlisted_token_checked", r(main_pool_other_real=False, flags="CONCENTRATED | SUSPECT TOP POOL",
                                                  main_pool_token_side_usd=227.0, token_side_reserve_all_pools_usd=1.6e10,
                                                  gap_ratio=0.03, sell_10k_loss_pct_main=0.0), OK, False),
    ("other_side_unreal_and_holds_all_liquidity", r(main_pool_other_real=False, main_pool_token_side_usd=9e4,
                                                    token_side_reserve_all_pools_usd=1e5, gap_ratio=3, sell_10k_loss_pct_main=2), OK, False),
    ("other_side_unreal_share_unknown", r(main_pool_other_real=False, main_pool_token_side_usd=None,
                                          token_side_reserve_all_pools_usd=None), OK, False),
    # Auditor Bot's fuzz cases, as regression tests
    ("regress_500m_fake_with_real_USDC_pair_unchecked_new_pool", r(gap_ratio=0.8, sell_10k_loss_pct_main=0.1, pool_age_days=2.0,
                                                                 main_pool_token_side_usd=5e8, token_side_reserve_all_pools_usd=5e8), None, False),
    ("regress_500m_fake_with_real_USDC_pair_unchecked_old_unflagged_is_capped", r(gap_ratio=0.8, sell_10k_loss_pct_main=0.1, pool_age_days=90.0,
                                                                                 main_pool_token_side_usd=5e8, token_side_reserve_all_pools_usd=5e8), None, False),
    ("regress_fake_with_mint_freeze_active_and_top10_99", r(gap_ratio=0.8, sell_10k_loss_pct_main=0.1, main_pool_token_side_usd=5e8,
                                                           token_side_reserve_all_pools_usd=5e8), SET, False),
    ("regress_thin_rug_loses_60_percent_unchecked", r(gap_ratio=40, sell_10k_loss_pct_main=60.0, pool_age_days=1.0, flags="THIN POOL | EXIT10k>10%",
                                                      main_pool_token_side_usd=1.5e4, token_side_reserve_all_pools_usd=1.5e4), None, False),
    ("regress_thin_rug_loses_60_percent_checked_old", r(gap_ratio=40, sell_10k_loss_pct_main=60.0, pool_age_days=60.0, flags="THIN POOL | EXIT10k>10%",
                                                        main_pool_token_side_usd=1.5e4, token_side_reserve_all_pools_usd=1.5e4), OK, False),
    ("regress_unstable_with_real_pair_unchecked", r(unstable=True, flags="UNSTABLE", gap_ratio=3, gap_max=40), None, False),
    ("regress_unstable_with_real_pair_checked", r(unstable=True, flags="UNSTABLE", gap_ratio=3, gap_max=40), OK, False),
    ("regress_SATINU_like_young_thin_unchecked", r(gap_ratio=900, sell_10k_loss_pct_main=35.0, pool_age_days=0.5, flags="GAP>100x | EXIT10k>10% | THIN POOL",
                                                   main_pool_token_side_usd=3e4, token_side_reserve_all_pools_usd=3e4), None, False),
    ("unusual_symbol_only", r(flags="UNUSUAL SYMBOL"), OK, False),
    ("top10_boundary_89_9", r(), {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 89.9}, False),
    ("top10_boundary_90", r(), {"mint_authority_set": False, "freeze_authority_set": False, "top10_pct": 90.0}, False),
    ("pool_age_boundary_7_days", r(pool_age_days=7.0), OK, False),
    ("pool_age_boundary_6_99_days", r(pool_age_days=6.99), OK, False),
    ("pool_age_unknown_is_not_penalised", r(pool_age_days=""), OK, False),
    ("unstable_uses_worst_gap", r(unstable=True, flags="UNSTABLE", gap_ratio=3, gap_max=1500), OK, False),
    ("gap_boundary_100", r(gap_ratio=100), OK, False),
    ("gap_boundary_99_99", r(gap_ratio=99.99), OK, False),
    ("gap_boundary_1000", r(gap_ratio=1000), OK, False),
    ("gap_boundary_100000", r(gap_ratio=100000), OK, False),
    ("exit_boundary_10", r(sell_10k_loss_pct_main=10), OK, False),
    ("exit_boundary_50_cannot_reach_top_band", r(sell_10k_loss_pct_main=50), OK, False),
    ("worst_credited_case_costs_no_more_than_not_credited", r(gap_ratio=1e6, sell_10k_loss_pct_main=90), OK, False),
    ("nothing_measured_is_not_scored", r(gap_ratio=None, sell_10k_loss_pct_main=None), None, False),
    ("mint_and_freeze_set_unknown_token", r(), SET, False),
    ("not_scored_when_other_side_unknown", {"flags": "", "main_pool_other_real": None}, None, False),
    ("established_USDC_unchecked_waived", r(address=gen_usdc, main_pool_other_real=None, flags="CONCENTRATED | SUSPECT TOP POOL",
                                           gap_ratio=28.4, sell_10k_loss_pct_main=0.003), None, False),
    ("established_USDT_with_authorities_set_waived", r(address=gen_usdt), {"mint_authority_set": True, "freeze_authority_set": True, "top10_pct": 60.0}, False),
    ("established_SOL_native", r(address=gen_sol, main_pool_other_real=False, flags="CONCENTRATED", main_pool_token_side_usd=227.0,
                                 token_side_reserve_all_pools_usd=1.6e10, gap_ratio=0.05, sell_10k_loss_pct_main=0.0), None, False),
    ("lookalike_with_unknown_other_side_is_still_scored", r(main_pool_other_real=None, gap_ratio=1, sell_10k_loss_pct_main=0), None, True),
    ("floor_at_zero", r(circular_tvl=True, unstable=True, flags="UNSTABLE | CIRCULAR TVL | SUSPECT TOP POOL | CONCENTRATED | THIN POOL | UNUSUAL SYMBOL",
                        pool_age_days=1.0), SET, False),
]

if __name__ == "__main__":
    out = [{"name": n, "row": row, "trust": tr, "is_lookalike": lk, "expect": t.trust_score(row, tr, lk)} for n, row, tr, lk in CASES]
    path = os.path.join(os.path.dirname(__file__), "trust_meter_cases.json")
    with open(path, "w") as f:
        json.dump({"about": "Shared fixture: trustmeter.py and worker/src/trustmeter.js must both return `expect` for every case.",
                   "cases": out}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    for c in out:
        e = c["expect"]
        print("%-45s %s %s" % (c["name"], e["score"], e["band"]))
