"""Offline controls. Artificial prices test routing only and are never research evidence."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import sys

import pytest

SCRIPTS = (
    Path(__file__).resolve().parents[1] / ".agents/skills/ai-strategy-discovery/scripts"
)
sys.path.insert(0, str(SCRIPTS))
try:
    import rotation as rot
    import rotation_study as study
    import paper_review as monitor
    import review_run as audit
finally:
    sys.path.pop(0)


def toy(extended=False, market="crypto"):
    # Two artificial cohorts swap every month. A conspicuous first-day mark
    # makes the next episode predictable. This is deliberately unrealistic.
    start = dt.date(2018, 7, 1)
    stop = dt.date(2022 if extended else 2020, 12, 31)
    days = [start + dt.timedelta(days=i) for i in range((stop - start).days + 1)]
    members = list("ABCDEF")
    cfg = study.CONFIG[market]
    d = dict(
        market=market,
        symbol="TEST",
        currency=cfg["currency"],
        lot_size=cfg["lot_size"],
        members=members,
        positions=3,
        panel={},
        dates=list(map(str, days)),
        warmup=["2018-07-01", "2018-10-31"],
        development=["2018-11-01", "2018-12-31"],
        validation=["2019-01-01", "2020-12-31"],
        final_holdout=["2021-01-01", "2022-12-31"],
        admission_blockers=[],
    )
    for j, name in enumerate(members):
        q = d["panel"][name] = dict(
            bars=[], actions={}, sources=[dict(path="synthetic", sha256="a" * 64)]
        )
        price = 10.0
        for t in days:
            opening = price
            index = 12 * (t.year - 2018) + t.month
            sign = 1 if (index % 2 == j // 3) else -1
            price *= 1 + sign * (0.0001 if t.day == 1 else 0.005)
            amount = 1e12 * 3**index if t.day == 1 else 1e9
            q["bars"].append([opening, price, amount / price])
    return d


@pytest.mark.parametrize("market", rot.MARKETS)
def test_causal_monthly_rotations_and_costs(market):
    d = toy(market=market)
    assert study.check_pool(d) == market + "_TEST"
    for rule in rot.candidates():
        order = rot.ranks(d, 210, rule)
        assert set(order) == set(d["members"])
        d["panel"]["C"]["bars"][211][1] *= 2
        assert rot.ranks(d, 210, rule) == order
        d["panel"]["C"]["bars"][211][1] /= 2

    def run(mult):
        return rot.backtest(
            d, rot.candidates()[-1], *d["validation"], study.CONFIG[market], mult
        )

    base = run(1)
    assert (
        base["fills"][0]["date"]
        == base["orders"][0]["next_open"]
        > base["orders"][0]["close"]
    )
    assert len(base["orders"]) == 24
    assert base["metrics"]["closed_trades"] >= 20
    assert run(2)["metrics"]["fees_paid"] > base["metrics"]["fees_paid"] > 0
    assert sum(x["side"] == "sell" for x in base["fills"]) == len(base["trades"])


def test_reject_data_and_history_before_scoring(tmp_path):
    d = toy()
    rule = rot.candidates()[0]
    with pytest.raises(ValueError, match="禁止重跑"):
        study.validate(
            {"crypto_TEST": d},
            {"previous:crypto_TEST:" + rule["id"]: 0.4},
            tmp_path / "new",
        )
    assert not (tmp_path / "new").exists()
    with pytest.raises(ValueError):
        study.check_pool(toy(True))
    full = toy(True)
    full["panel"]["A"]["bars"][3][1] += 1
    with pytest.raises(ValueError, match="過往"):
        study.check_pool(full, "final_holdout", d)
    d["validation"][0] = d["development"][-1]
    with pytest.raises(ValueError, match="重疊"):
        study.check_pool(d)


def test_holdout_tripwire_and_portable_admission(tmp_path):
    out = tmp_path / "portable"
    validation = study.validate({"crypto_TEST": toy()}, {"other": 1.0}, out)
    val = audit.load(out / "validation.json")
    assert len(val["ledger"]) == 7
    assert val["selected"]["crypto"] is not None
    with pytest.raises(ValueError, match="指紋"):
        study.finish(out, "0" * 64, tmp_path)
    assert not (out / "final-consumed.json").exists()
    (tmp_path / "crypto_TEST.json").write_text(json.dumps(toy(True)), encoding="utf8")
    pin = study.finish(out, validation, tmp_path)
    with pytest.raises(ValueError, match="已使用"):
        study.finish(out, validation, tmp_path)
    assert len(monitor.read_source(out, pin)) == 1
    folder = tmp_path / "state"
    summary = monitor.reconcile(out, pin, tmp_path, folder)
    assert summary["active"] == 1 and summary["suspended"] == summary["orders"] == 0
    assert monitor.reconcile(out, pin, tmp_path, folder) == summary
    assert len(list(folder.iterdir())) == 1


def test_no_selection_does_not_open_final(tmp_path, monkeypatch):
    # Prevent synthetic successes from entering any real study.
    def conservative(x, block, n, seed):
        return dict(
            available=True,
            p_one_sided=1.0,
            mean_excess=sum(x) / len(x),
            ci_low=-0.1,
            ci_high=0.1,
        )

    monkeypatch.setattr(rot, "bootstrap_excess", conservative)
    out = tmp_path / "failed"
    pin = study.validate({"crypto_TEST": toy()}, {}, out)
    receipt = study.finish(out, pin, None)
    assert not (out / "final-consumed.json").exists()
    assert monitor.read_source(out, receipt) == []
    assert all(
        r["status"] == "REJECTED" for r in audit.load(out / "validation.json")["trials"]
    )


def test_retire_only_once_at_due_checkpoint(tmp_path):
    d = toy()
    entry = dict(
        asset_id="crypto_TEST",
        market="crypto",
        members=d["members"],
        positions=3,
        candidate=rot.candidates()[-1],
        status="PAPER_CANDIDATE",
        checks=[],
        next_start="2019-01-01",
    )
    state = dict(active=[entry], suspended=[])
    due = dt.date(2021, 1, 1)
    assert monitor.advance(state, tmp_path, due - dt.timedelta(days=1)) == state
    missing = monitor.advance(state, tmp_path, due)
    assert (
        missing["suspended"][0]["checks"][0]["reasons"][0] == "missing_or_invalid_data"
    )
    path = tmp_path / "2020-12-31" / "crypto_TEST.json"
    path.parent.mkdir()
    path.write_text(json.dumps(d), encoding="utf8")
    assert (
        monitor.advance(state, tmp_path, due)["active"][0]["status"] == "FORWARD_PAPER"
    )
    for q in d["panel"].values():
        q["bars"] = [[10, 10, 10**8] for _ in d["dates"]]
    path.write_text(json.dumps(d), encoding="utf8")
    stopped = monitor.advance(state, tmp_path, due)
    assert not stopped["active"]
    (suspended,) = stopped["suspended"]
    assert suspended["status"] == "SUSPENDED"
    assert "stress_incomplete_20" in suspended["checks"][0]["reasons"]
    assert monitor.advance(stopped, tmp_path, dt.date(2025, 1, 1)) == stopped


def test_strict_extra_gates():
    row = {}
    for prefix in ("", "stress_"):
        row[prefix + "metrics"] = dict(
            net_total_return=0.3, closed_trades=20, max_drawdown=-0.1
        )
        row[prefix + "baseline_metrics"] = dict(net_total_return=0.2, max_drawdown=-0.2)
        row[prefix + "mean_daily_excess"] = 0.001
    row.update(
        market="us",
        asset_id="us_SYNTH",
        candidate=rot.candidates()[0],
        blockers=[],
        p_raw=0.017,
    )
    assert not study.final_gates({"us": row}) and row["p_holm"] == pytest.approx(0.051)
    row["p_raw"] = 0.001
    row["stress_metrics"]["closed_trades"] = 19
    assert not study.final_gates({"us": row})
    row["stress_metrics"]["closed_trades"] = 20
    row["stress_mean_daily_excess"] = 0
    assert not study.final_gates({"us": row})
    row["stress_mean_daily_excess"] = 0.0001
    assert len(study.final_gates({"us": row})) == 1
