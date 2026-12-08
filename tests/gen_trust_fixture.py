"""Rewrites tests/trust_meter_cases.json from trustmeter.py. Only run it after changing a rule on purpose, then READ the diff:
the fixture is what keeps the Python and JavaScript scorers honest, so a blind regeneration defeats it."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import trustmeter as t

base = dict(main_pool_other_real=True, main_pool_other_is_lookalike=False, unstable=False, circular_tvl=False, flags="",
            gap_ratio=5.0, gap_max=None, sell_10k_loss_pct_main=0.4, main_pool_token_side_usd=9e6,
            token_side_reserve_all_pools_usd=1e7)
OK = {"mint_authority_set": False, "freeze_authority_set": False}


def r(**k):
    d = dict(base)
    d.update(k)
    return d


CASES = [
    ("clean_established", r(), OK, False),
    ("genuine_low_liquidity", r(gap_ratio=150, sell_10k_loss_pct_main=12, flags="CONCENTRATED", main_pool_token_side_usd=2e4,
                                token_side_reserve_all_pools_usd=3e4), {"mint_authority_set": False, "freeze_authority_set": True}, False),
    ("fake_high_liquidity", r(gap_ratio=0.8, sell_10k_loss_pct_main=0.1, main_pool_token_side_usd=5e8,
                              token_side_reserve_all_pools_usd=6e8), OK, True),
    ("fake_paired_with_fake_8dusxw_like", r(main_pool_other_real=False, main_pool_other_is_lookalike=True, unstable=True,
                                            gap_ratio=1.26e7, gap_max=1.298e7, sell_10k_loss_pct_main=60.18,
                                            flags="UNSTABLE | SUSPECT TOP POOL"), OK, True),
    ("fake_circular_6FUsoD_like", r(main_pool_other_real=False, main_pool_other_is_lookalike=True, unstable=True, circular_tvl=True,
                                    gap_ratio=4.8e9, gap_max=4.8e9, sell_10k_loss_pct_main=99.83, flags="UNSTABLE | CIRCULAR TVL"), None, True),
    ("circular_with_real_other_side_MONERO_like", r(circular_tvl=True, gap_ratio=2654.3, sell_10k_loss_pct_main=1.36,
                                                    flags="CIRCULAR TVL | CONCENTRATED"), OK, False),
    ("shared_pool_with_unlisted_token_SOL_like", r(main_pool_other_real=False, flags="CONCENTRATED | SUSPECT TOP POOL",
                                                   main_pool_token_side_usd=227.0, token_side_reserve_all_pools_usd=1.6e10,
                                                   gap_ratio=0.03, sell_10k_loss_pct_main=0.0), None, False),
    ("other_side_unreal_and_holds_all_liquidity", r(main_pool_other_real=False, main_pool_token_side_usd=9e4,
                                                    token_side_reserve_all_pools_usd=1e5, gap_ratio=3, sell_10k_loss_pct_main=2), None, False),
    ("other_side_unreal_share_unknown", r(main_pool_other_real=False, main_pool_token_side_usd=None,
                                          token_side_reserve_all_pools_usd=None), None, False),
    ("unstable_uses_worst_gap", r(unstable=True, flags="UNSTABLE", gap_ratio=3, gap_max=1500), None, False),
    ("gap_boundary_100", r(gap_ratio=100), None, False),
    ("gap_boundary_99_99", r(gap_ratio=99.99), None, False),
    ("gap_boundary_1000", r(gap_ratio=1000), None, False),
    ("gap_boundary_100000", r(gap_ratio=100000), None, False),
    ("exit_boundary_10", r(sell_10k_loss_pct_main=10), None, False),
    ("exit_boundary_50", r(sell_10k_loss_pct_main=50), None, False),
    ("nothing_measured_is_not_scored", r(gap_ratio=None, sell_10k_loss_pct_main=None), None, False),
    ("mint_and_freeze_set_established_issuer", r(), {"mint_authority_set": True, "freeze_authority_set": True}, False),
    ("not_scored_when_other_side_unknown", {"flags": "", "main_pool_other_real": None}, None, False),
    ("lookalike_with_unknown_other_side_is_still_scored", r(main_pool_other_real=None, gap_ratio=1, sell_10k_loss_pct_main=0), None, True),
    ("floor_at_zero", r(circular_tvl=True, unstable=True, flags="UNSTABLE | CIRCULAR TVL | SUSPECT TOP POOL | CONCENTRATED"),
     {"mint_authority_set": True, "freeze_authority_set": True}, False),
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
