"""Boundary isolation and fee-column regressions for trade-log analysis."""
from datetime import datetime, timedelta

import pytest

from core.analyzer import analyze_log
from core.backtest.validate import holdout_validate
from core.ingest.loader import load_trades
from core.models import Market, Side, Trade, TradeLog
from core.onboarding import append_beginner_row, build_beginner_row


def _trades(n=40):
    start = datetime(2020, 1, 1, 9)
    return [
        Trade(
            "AAPL", Market.US_STOCK, Side.LONG,
            start + timedelta(days=i), start + timedelta(days=i, hours=4),
            100, 110, 1, pnl=10 + i % 3, pnl_currency="USD",
        )
        for i in range(n)
    ]


@pytest.mark.parametrize("missing", [False, True])
def test_holdout_cannot_promote_unverifiable_boundaries(missing):
    trades = _trades()
    for trade in trades:
        if missing:
            trade.entry_time_known = False
        else:
            trade.entry_time = trades[0].entry_time
    result = analyze_log(TradeLog(trades), n_bootstrap=200)
    assert result.metrics.total_trades == 40
    assert result.metrics.total_pnl == sum(t.pnl for t in trades)
    assert not result.out_of_sample.available
    assert not result.out_of_sample.edge_persisted
    assert result.as_dict()["stage"]["code"] == "paper_until_oos"
    key = "進場時間" if missing else "持倉跨越切點"
    assert key in result.out_of_sample.unavailable_reason


def test_oos_excludes_every_crossing_and_tied_entry_in_sorted_suffix():
    trades = _trades()
    # 28 in, 12 later exits; only two of the latter actually started too soon.
    trades[29].entry_time = trades[27].exit_time
    trades[35].entry_time = trades[20].entry_time
    trades[29].pnl, trades[35].pnl = -10_000, 80_000
    log = TradeLog(trades[::-1])
    report = holdout_validate(log, n_bootstrap=100)
    assert report.available
    assert report.in_sample.n_trades == 28
    assert report.out_sample.n_trades == 10
    assert report.out_sample.total_pnl == sum(
        t.pnl for i, t in enumerate(trades) if i >= 28 and i not in (29, 35)
    )
    assert report.purged_indices == (29, 35)
    assert report.as_dict()["purged_indices"] == [29, 35]
    assert report.as_dict()["purged_count"] == 2
    assert "2 筆" in report.interpretation[0]
    assert len(log) == 40
    trades[29].pnl, trades[35].pnl = -80_000, -70_000
    changed = holdout_validate(log, n_bootstrap=100)
    assert changed.purged_indices == report.purged_indices
    assert changed.out_sample.total_pnl == report.out_sample.total_pnl


def test_oos_uses_nearest_valid_time_cut_without_losing_original_rows():
    trades = _trades(30)
    trades[25].entry_time = trades[19].exit_time
    report = holdout_validate(TradeLog(trades), n_bootstrap=100)
    assert report.available
    assert report.in_sample.n_trades == 19
    assert report.out_sample.n_trades == 11
    assert report.purged_indices == ()


@pytest.mark.parametrize("columns,values", [("fees,total_fee", "0.20,2.20"), ("total_fee,fees", "2.20,0.20")])
def test_fee_conflict_rejects_guessing_both_header_orders_and_allows_override(tmp_path, columns, values):
    path = tmp_path / "conflicting.csv"
    path.write_text(
        f"symbol,side,entry_price,exit_price,quantity,{columns}\n"
        f"AAPL,long,100,101,1,{values}\n", encoding="utf-8",
    )
    with pytest.raises(ValueError, match="總成本欄.*金額不一致"):
        load_trades(path)
    with pytest.raises(ValueError, match="指定的總成本欄"):
        load_trades(path, field_overrides={"fees": "missing"})
    trade = load_trades(path, field_overrides={"fees": "total_fee"}).trades[0]
    assert trade.fees == pytest.approx(2.2)
    assert trade.pnl == pytest.approx(-1.2)


def test_fee_aliases_coalesce_once_and_keep_explicit_net_rows(tmp_path):
    path = tmp_path / "totals.csv"
    path.write_text(
        "symbol,side,entry_price,exit_price,quantity,fees,total_fee,pnl,pnl_currency\n"
        "AAPL,long,100,101,1,0.2,0.20,,USD\n"
        "AAPL,long,100,101,1,,2.20,,USD\n"
        "AAPL,long,100,101,1,0.2,1.2,-9,USD\n"
        "AAPL,long,100,101,1,0.2,1.2,,USD\n", encoding="utf-8",
    )
    log = load_trades(path)
    assert [t.pnl for t in log] == pytest.approx([.8, -1.2, -9])
    assert [t.fees for t in log] == pytest.approx([.2, 2.2, 0])
    assert log.rejected_row_count == 1
    assert "總額衝突" in log.source
    assert not log.integrity_complete


def test_tw_beginner_total_cost_round_trip_and_generic_commission_guard(tmp_path):
    path = tmp_path / "beginner.csv"
    row = build_beginner_row(
        symbol="2330", side="long", entry_time="2026-07-01", exit_time="2026-07-03",
        entry_price=100, exit_price=101, quantity=1000, fees=400,
    )
    append_beginner_row(path, row)
    trade = load_trades(path).trades[0]
    assert trade.fees == 400 and trade.pnl == 600
    other = tmp_path / "commission.csv"
    other.write_text(
        "symbol,side,entry_price,exit_price,quantity,手續費\n2330,long,100,101,1000,400\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="部分成本"):
        load_trades(other)


def test_mixed_total_and_component_rows_do_not_double_count_aliases(tmp_path):
    path = tmp_path / "mixed-fees.csv"
    path.write_text(
        "symbol,side,entry_price,exit_price,quantity,total_fee,commission,手續費,證交稅,交易稅\n"
        "2330,long,100,101,1000,,100,100,300,300\n"
        "2330,long,100,101,1000,450,100,100,300,300\n"
        "2330,long,100,101,1000,,100,150,300,300\n"
        "2330,long,100,101,1000,,100,100,300,250\n",
        encoding="utf-8",
    )
    log = load_trades(path)
    assert [t.pnl for t in log] == [600, 550]
    assert log.rejected_row_count == 2
    assert all("金額不一致" in reason for reason in log.rejected_row_reasons)
