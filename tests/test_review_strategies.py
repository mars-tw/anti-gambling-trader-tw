"""Strategy reporting must not change the size of the correction family or any admission."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/ai-strategy-discovery/scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import review_strategies as report
finally:
    sys.path.pop(0)


def asset(symbol, members, excluded=None):
    return dict(asset_id=f"tw_{symbol}", symbol=symbol, market="tw", members=members,
                excluded=excluded, parent="P", positions=1, config={"initial_equity": 100},
                warmup=["1", "2"], development=["3", "4"], validation=["5", "6"],
                final_holdout=["7", "8"],
                additional_admission_blockers=[report.DROP] if excluded else [])


def trial(a, control=False):
    key = a["asset_id"]
    candidate = dict(id="cash" if control else "main", family="cash_segregated_control" if control else "signal")
    blockers = list(a["additional_admission_blockers"]) + ([report.CASH] if control else [])
    r = dict(asset_id=key, market="tw", trial_id=key+candidate["id"], candidate=candidate, blockers=blockers,
             p_raw=.01, p_holm_cumulative=.8, eligible=False, concentration={}, removal_checks={})
    for prefix, scenario in (("", "base"), ("stress_", "cost2x")):
        stock = a["members"][-1 if prefix else 0]
        for base in (True, False):
            amount = 5 if base else 10
            r[prefix + ("baseline_metrics" if base else "metrics")] = dict(
                closed_trades=20, initial_equity=100, final_equity=100+amount, net_total_return=amount/100,
                pnl_by_stock={s: amount if s == stock else 0 for s in a["members"]}, max_drawdown=-.1)
        r[prefix+"mean_daily_excess"] = .002
        r["concentration"][scenario] = {key: dict(stock=stock, top=1, top3=1, hhi=1) for key in ("profit", "excess")}
    return r


def packet():
    pools = [asset("P", ["A", "B"]), asset("PA", ["B"], "A"), asset("PB", ["A"], "B")]
    plan = dict(assets=pools, rules={"deletion": "all"},
                signal_blockers={"cash_segregated_control": {"tw": [report.CASH]}})
    rows = [trial(a, cash) for a in pools for cash in (False, True)]
    for i, name in ((2, "A"), (4, "B")):
        rows[0]["removal_checks"][name] = dict(economic=True, passed=False, trial=rows[i]["trial_id"])
    return plan, rows


def test_control_removal_counted_once_and_never_inflates_outcomes():
    plan, rows = packet()
    scope, roles = report.breakdown(plan, rows)
    assert len(roles) == 6 and roles["tw_PB", "cash"] == "deletion"
    assert scope["roles"] == {"strategy": 1, "control": 1, "deletion": 4}
    assert scope["distinct_instruments"] == 2
    assert scope["strategy_only"]["economic"] == 1
    assert scope["strategy_only"]["holm_significant"] == 0
    assert scope["removals_among_economic"] == dict(
        top_profit_retained=1, all_critical_retained=1, every_deletion_retained=1, critical_original_gates=0)


def test_different_winner_at_double_cost_and_19_exits():
    plan, rows = packet()
    rows[4]["stress_metrics"]["closed_trades"] = 19
    rows[0]["removal_checks"]["B"]["economic"] = False
    counts = report.breakdown(plan, rows)[0]["removals_among_economic"]
    assert counts["top_profit_retained"] == 1
    assert counts["all_critical_retained"] == counts["every_deletion_retained"] == 0
    rows[0]["stress_metrics"]["closed_trades"] = 19
    counts = report.breakdown(plan, rows)[0]["strategy_only"]
    assert counts["trade_floor_both"] == counts["economic"] == 0


@pytest.mark.parametrize("error", ["missing", "identity", "cost", "stock", "net", "pass", "admission", "purpose", "concentration", "leaked_stock"])
def test_invalid_comparison_must_stop(error):
    plan, rows = packet()
    if error == "missing":
        plan["assets"].pop()
    if error == "identity":
        rows[0]["removal_checks"]["A"]["trial"] = rows[4]["trial_id"]
    if error == "cost":
        plan["assets"][1]["config"]["initial_equity"] += 1
    if error == "stock":
        rows[0]["concentration"]["cost2x"]["profit"]["stock"] = "A"
    if error == "net":
        rows[0]["metrics"]["pnl_by_stock"]["A"] -= 1
    if error == "pass":
        rows[0]["removal_checks"]["B"]["passed"] = True
    if error == "admission":
        rows[1]["eligible"] = True
    if error == "purpose":
        rows[3]["blockers"].remove(report.CASH)
    if error == "concentration":
        rows[0]["concentration"]["base"]["profit"]["hhi"] = 22
    if error == "leaked_stock":
        rows[2]["stress_metrics"]["pnl_by_stock"]["A"] = 0
    with pytest.raises(report.audit.Invalid):
        report.breakdown(plan, rows)


def test_previous_layout_has_no_implied_removal_success_or_daily_win():
    a = asset("P", ["A", "B"])
    r = trial(a)
    r["stress_mean_daily_excess"] = 0
    scope, _ = report.breakdown(dict(assets=[a]), [r])
    assert "removals_among_economic" not in scope
    assert scope["strategy_only"]["cumulative_wins_both"] == 1
    assert scope["strategy_only"]["daily_wins_both"] == scope["strategy_only"]["economic"] == 0


def test_unverified_packet_does_not_return_empty_basket(tmp_path):
    result = subprocess.run([sys.executable, "-B", str(SCRIPTS/"review_strategies.py"), str(tmp_path), "--json"],
                            capture_output=True, check=False)
    reply = json.loads(result.stdout)
    assert result.returncode == 2 and reply["status"] == "BLOCKED"
    assert "basket_status" not in reply and "breakdown" not in reply
    assert not list(tmp_path.iterdir())
