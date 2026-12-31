"""Cash-only peer rotation kernel. Pure calculations, no networking or order APIs."""

from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import math
from statistics import median
from typing import Any

MARKETS = ("tw", "us", "crypto")
FAMILIES = ("residual", "underwater", "pressure")
WINDOWS = (42, 84)
US_T3_TO_T2_CUTOVER = "2017-09-05"
US_T2_TO_T1_CUTOVER = "2024-05-28"
TW_LIMIT_7_TO_10_CUTOVER = "2015-06-01"


def candidates():
    return [
        dict(
            id=f"rotation_{key}_{n}",
            family=f"rotation_{key}",
            rules={market: [key, n] for market in MARKETS},
        )
        for key in FAMILIES
        for n in WINDOWS
    ]


def ranks(ds, i, c):
    """Return a stable descending ranking at close i. Ties use symbol order."""
    key, n = c["rules"][ds["market"]]
    if key not in FAMILIES or n not in WINDOWS:
        raise ValueError("unknown ranking rule")
    if i < n:
        return []
    series = {}
    weights = {}
    for symbol in ds["members"]:
        t = ds["panel"][symbol]
        bars = t["bars"]
        returns = []
        turnover = []
        for j in range(i - n + 1, i + 1):
            ratio, cash, _ = t["actions"].get(ds["dates"][j], (1, 0, ""))
            close = bars[j][1]
            # Dividend is quoted per old share. Adjust total return only as of ex date.
            returns.append(math.log((close * ratio + cash) / bars[j - 1][1]))
            turnover.append(close * bars[j][2])
        series[symbol] = returns
        weights[symbol] = turnover

    common = [median(day) for day in zip(*series.values(), strict=True)]
    center = sum(common) / n
    variance = sum((r - center) ** 2 for r in common)
    scores = {}
    for symbol, x in series.items():
        if key == "residual":
            # Daily intercept against the equal-peer median return.
            if variance <= 1e-18:
                continue
            beta = (
                sum(r * (m - center) for r, m in zip(x, common, strict=True)) / variance
            )
            score = sum(x) / n - beta * center
        elif key == "underwater":
            # Smaller time-integrated drawdowns rank higher.
            level = peak = area = 0.0
            for r in x:
                level += r
                peak = max(peak, level)
                area += level - peak
            score = area / n
        else:
            # Signed traded value, a price/volume proxy, not identified investor flows.
            w = weights[symbol]
            total = sum(w)
            if total <= 0:
                continue
            score = (
                sum(v * ((r > 0) - (r < 0)) for r, v in zip(x, w, strict=True)) / total
            )
        if math.isfinite(score):
            scores[symbol] = round(score, 10)
    return sorted(scores, key=lambda s: (-scores[s], s))


def age(d, t):
    return (dt.date.fromisoformat(d) - dt.date.fromisoformat(t)).days


def schedule(ds, c, start, end, embargo=5):
    dates = ds["dates"]
    i0 = bisect.bisect_left(dates, start)
    last = bisect.bisect_right(dates, end) - 1
    if c["id"] == "buy_hold":
        return {}
    return {
        i: ranks(ds, i, c)
        for i in range(i0 + embargo, last)
        if i == i0 + embargo or dates[i][:7] != dates[i - 1][:7]
    }


def target(ds, ranked, held):
    n = ds["positions"]
    if len(ranked) < max(n + 1, math.ceil(0.75 * len(ds["members"]))):
        return None
    keep = [s for s in ranked[: n + (ds["market"] == "crypto")] if s in held]
    return (keep + [s for s in ranked if s not in keep])[:n]


def simulate(ds, c, start, end, cfg, mult, embargo, locked, delay):
    market = ds["market"]
    dates = ds["dates"]
    panel = ds["panel"]
    names = ds["members"]
    bench = c["id"] == "buy_hold"
    first = bisect.bisect_left(dates, start)
    stop = bisect.bisect_right(dates, end)
    if (
        stop - first <= embargo + 2
        or mult not in (1, 2)
        or ds["members"] != list(panel)
        or embargo != 5
    ):
        raise ValueError("invalid period, embargo, cost or member order")
    fee = cfg["fee_bps_each_side"] * mult / 10000
    slip = cfg["slippage_bps_each_side"] * mult / 10000
    tax = cfg["sell_tax_bps"] * mult / 10000
    lot = cfg["lot_size"]
    cash = initial = cfg["initial_equity"]
    want = []
    pending = []
    q = {}
    cost = {}
    entry = {}
    fills = []
    orders = []
    trades = []
    veto = set()
    commits = {s: 0 for s in names}
    fees = taxes = impact = 0.0
    prev = peak = initial
    dd = 0
    held = 0
    turn = 0.0
    equity = []
    rets = []
    decisions = schedule(ds, c, start, end, embargo)
    for i in range(first, stop):
        d = dates[i]
        k = i - first
        terminal = i == stop - 1
        for s in q:
            ratio, div, pay = panel[s]["actions"].get(d, (1, 0, ""))
            if div:
                pending.append((pay, div * q[s], True))
            q[s] *= ratio
        # Sale proceeds settle before first use. Dividends settle after trading.
        cash += sum(a for t, a, div in pending if not div and t <= d)
        pending = [p for p in pending if p[2] or p[0] > d]

        def price(s, buy):
            x = panel[s]
            op = x["bars"][i][0]
            prev = x["bars"][i - 1]
            ratio, div, _ = x["actions"].get(d, (1, 0, ""))
            if op <= 0:
                return 0, 0
            if market == "tw" and locked(
                dict(date=d, open=op),
                prev[1],
                "buy" if buy else "sell",
                ratio,
                div / ratio,
            ):
                return 0, 0
            return op, prev[2] * ratio * 0.01

        if terminal:
            want = []
        elif bench and k == embargo:
            want = names[:]
        for s in list(q):
            if s in want:
                continue
            op, cap = price(s, False)
            if not op:
                continue
            qty = q[s]
            px = op * (1 - slip)
            gross = qty * px
            net = gross * (1 - fee - tax)
            if qty > cap + 1e-7:
                veto.add("exit_above_1pct_previous_volume")
            if market == "tw" and abs(qty / lot - round(qty / lot)) > 1e-7:
                veto.add("bonus_odd_lot_liquidation_proxy")
            wait = delay(market, d)
            due = dates[i + wait] if i + wait < stop else "9999-12-31"
            if wait:
                pending.append((due, net, False))
            else:
                cash += net
            trades.append(
                dict(
                    symbol=s,
                    entry=entry.pop(s),
                    exit=d,
                    spent=cost.pop(s),
                    net_sale=net,
                )
            )
            fills.append(
                dict(
                    date=d,
                    symbol=s,
                    side="sell",
                    qty=qty,
                    price=px,
                    fee=gross * fee,
                    tax=gross * tax,
                    settle=due,
                )
            )
            fees += gross * fee
            taxes += gross * tax
            impact += op * qty * slip
            turn += gross / prev
            del q[s]
        funding = bench and embargo <= k < embargo + 20 and not terminal
        if (
            not terminal
            and want
            and (
                funding
                or (not bench and not pending_sales(pending) and not set(q) - set(want))
            )
        ):
            pending_names = [s for s in want if bench or s not in q]
            limit = initial / len(names) if bench else cash / max(1, len(pending_names))
            prices = {s: price(s, True) for s in pending_names}
            alloc = {}
            used = 0.0
            remaining = min(cash, initial - sum(commits.values())) if bench else cash
            for s, (op, cap) in prices.items():
                if not op:
                    continue
                unit = op * (1 + slip) * (1 + fee) * lot
                count = max(
                    0,
                    math.floor(
                        min(
                            cap / lot,
                            (limit - commits[s]) / unit,
                            (remaining - used) / unit,
                        )
                    ),
                )
                alloc[s] = count
                used += count * unit
            # Spend residual principal in board lots, nearest to an equal allocation.
            for s in sorted(
                alloc,
                key=lambda a: (
                    commits[a] + alloc[a] * lot * prices[a][0] * (1 + slip) * (1 + fee),
                    a,
                ),
            ):
                op, cap = prices[s]
                unit = op * (1 + slip) * (1 + fee) * lot
                if (
                    used + unit <= remaining
                    and (alloc[s] + 1) * lot <= cap
                    and commits[s] + alloc[s] * unit < limit
                ):
                    alloc[s] += 1
                    used += unit
            for s, count in alloc.items():
                if not count:
                    continue
                op = prices[s][0]
                qty = lot * count
                px = op * (1 + slip)
                gross = qty * px
                spent = gross * (1 + fee)
                if cash < spent - 1e-6:
                    raise ValueError("insufficient settled cash")
                cash -= spent
                fees += gross * fee
                impact += op * qty * slip
                turn += gross / prev
                q[s] = q.get(s, 0) + qty
                cost[s] = cost.get(s, 0) + spent
                entry.setdefault(s, d)
                if bench:
                    commits[s] += spent
                fills.append(
                    dict(
                        date=d,
                        symbol=s,
                        side="buy",
                        qty=qty,
                        price=px,
                        fee=gross * fee,
                        tax=0,
                    )
                )
        cash += sum(a for t, a, div in pending if div and t <= d)
        pending = [p for p in pending if p[0] > d]
        nav = (
            cash
            + sum(a for _, a, _ in pending)
            + sum(q[s] * panel[s]["bars"][i][1] for s in q)
        )
        if not (nav > 0 and math.isfinite(nav) and cash >= -1e-6):
            raise ValueError("invalid accounting")
        peak = max(peak, nav)
        dd = min(dd, nav / peak - 1)
        held += bool(q)
        rets.append(nav / prev - 1)
        equity.append(nav)
        prev = nav
        if i in decisions:
            new = target(ds, decisions[i], q)
            if new is not None:
                want = new
            orders.append(
                dict(
                    close=d,
                    next_open=dates[i + 1],
                    ranking=decisions[i],
                    target=want[:],
                    usable=new is not None,
                )
            )
    if q:
        veto.add("terminal_unclosed")
    metrics = dict(
        currency=cfg["currency"],
        initial_equity=initial,
        final_equity=prev,
        net_total_return=prev / initial - 1,
        max_drawdown=dd,
        exposure=held / len(rets),
        fees_paid=fees,
        taxes_paid=taxes,
        slippage_paid=impact,
        closed_trades=len(trades),
        annual_one_way_turnover=turn
        * 0.5
        * 365.25
        / (1 + age(dates[stop - 1], dates[first])),
        unsettled=sum(a for _, a, _ in pending),
    )
    if bench:
        total = sum(commits.values())
        metrics.update(
            benchmark_funding_sessions=20,
            benchmark_funding_floor=0.90,
            benchmark_funding_fraction=total / initial,
            benchmark_funding_principal_committed=total,
            by_member=commits,
        )
        if total / initial < 0.9:
            veto.add("benchmark_underfunded")
        if min(commits.values()) <= 0:
            veto.add("benchmark_missing_constituent")
    elif not orders or sum(o["usable"] for o in orders) < 0.75 * len(orders):
        veto.add("signal_coverage_below_75pct")
    return dict(
        dates=dates[first:stop],
        equity=equity,
        returns=rets,
        metrics=metrics,
        fills=fills,
        trades=trades,
        orders=orders,
        blockers=sorted(veto),
    )


def pending_sales(items):
    return any(not div for _, _, div in items)


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _stable_seed(*parts: Any) -> int:
    raw = "|".join(str(p) for p in parts)
    return int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8], 16)


def holm(pvalues: list[float | None]) -> list[float]:
    """Holm-Bonferroni adjusted p-values. None/invalid -> treat as 1.0. Monotonic."""
    n = len(pvalues)
    if n == 0:
        return []
    cleaned = []
    for p in pvalues:
        if p is None or not _finite(float(p)) or float(p) < 0:
            cleaned.append(1.0)
        else:
            cleaned.append(min(1.0, float(p)))
    order = sorted(range(n), key=lambda i: cleaned[i])
    adj = [0.0] * n
    running = 0.0
    for rank, i in enumerate(order):
        factor = n - rank
        val = min(1.0, cleaned[i] * factor)
        if val < running:
            val = running
        running = val
        adj[i] = val
    # enforce monotonicity in sorted order (non-decreasing)
    for r in range(1, n):
        i_prev, i_cur = order[r - 1], order[r]
        if adj[i_cur] < adj[i_prev]:
            adj[i_cur] = adj[i_prev]
    return adj


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and _finite(value)
    )


def _settlement_delay(market: str, session_date: str) -> int:
    if market == "crypto":
        return 0
    if market == "tw":
        return 2
    if session_date < US_T3_TO_T2_CUTOVER:
        return 3
    if session_date < US_T2_TO_T1_CUTOVER:
        return 2
    return 1


def _tw_locked_limit(
    bar: dict[str, Any],
    prev_close: float | None,
    side: str,
    effective_split: float = 1.0,
    ex_dividend: float = 0.0,
) -> bool:
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    if (
        prev_close is None
        or not _finite(prev_close)
        or prev_close <= 0
        or not _finite(effective_split)
        or effective_split <= 0
        or not _finite(ex_dividend)
    ):
        return False
    reference = float(prev_close) / float(effective_split) - float(ex_dividend)
    if reference <= 0:
        return False
    opening = float(bar["open"])
    if bar.get("date", TW_LIMIT_7_TO_10_CUTOVER) < TW_LIMIT_7_TO_10_CUTOVER:
        return (
            opening >= reference * 1.065
            if side == "buy"
            else opening <= reference * 0.935
        )
    return (
        opening >= reference * 1.095 if side == "buy" else opening <= reference * 0.905
    )


def backtest(
    dataset, candidate, start, end, config, cost_multiplier=1, embargo_sessions=5
):
    return simulate(
        dataset,
        candidate,
        start,
        end,
        config,
        cost_multiplier,
        embargo_sessions,
        _tw_locked_limit,
        _settlement_delay,
    )


def bootstrap_excess(
    excess: list[float],
    block_length: int,
    reps: int,
    seed: int,
) -> dict[str, Any]:
    """Centered circular moving-block bootstrap, one-sided p for mean excess > 0.
    Uncentered 95% CI for mean excess. Flat/empty => p=1, CI unavailable.
    """

    def unavailable(reason: str) -> dict[str, Any]:
        return {
            "mean_excess": None,
            "p_one_sided": 1.0,
            "ci_low": None,
            "ci_high": None,
            "available": False,
            "blocker": reason,
        }

    if not _positive_int(block_length):
        return unavailable("invalid_block_length")
    if not _positive_int(reps):
        return unavailable("invalid_bootstrap_replicates")
    if not _positive_int(seed):
        return unavailable("invalid_bootstrap_seed")
    try:
        x = [float(v) for v in excess]
    except (TypeError, ValueError):
        return unavailable("non_numeric_excess")
    if not all(_finite(v) for v in x):
        return unavailable("nonfinite_excess")
    n = len(x)
    if n == 0:
        return unavailable("empty_excess")
    mean_x = sum(x) / n
    if all(abs(v - x[0]) < 1e-18 for v in x):
        # flat series: conservative
        p = 1.0 if mean_x <= 0 else 1.0  # centered null on flat => no evidence
        return {
            "mean_excess": mean_x,
            "p_one_sided": p,
            "ci_low": mean_x,
            "ci_high": mean_x,
            "available": True,
            "note": "flat_null_conservative",
        }

    # deterministic LCG
    state = seed & 0xFFFFFFFF

    def rnd() -> float:
        nonlocal state
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        return state / 4294967296.0

    # centered residuals
    resid = [v - mean_x for v in x]
    boot_means: list[float] = []
    boot_uncentered: list[float] = []
    n_blocks = int(math.ceil(n / block_length))
    tail_length = n - (n_blocks - 1) * block_length
    circular_centered = resid + resid
    circular_raw = x + x
    centered_blocks = [circular_centered[i : i + block_length] for i in range(n)]
    raw_blocks = [circular_raw[i : i + block_length] for i in range(n)]
    centered_tails = [circular_centered[i : i + tail_length] for i in range(n)]
    raw_tails = [circular_raw[i : i + tail_length] for i in range(n)]

    def draw_mean(blocks, tails):
        sample = []
        for _b in range(n_blocks - 1):
            sample.extend(blocks[int(rnd() * n) % n])
        sample.extend(tails[int(rnd() * n) % n])
        return sum(sample) / n

    for _ in range(reps):
        boot_means.append(draw_mean(centered_blocks, centered_tails))
        boot_uncentered.append(draw_mean(raw_blocks, raw_tails))

    # one-sided: proportion of centered bootstrap means >= observed mean
    ge = sum(1 for m in boot_means if m >= mean_x)
    p = (ge + 1) / (reps + 1)
    p = min(1.0, max(0.0, p))

    boot_uncentered.sort()
    lo_i = int(math.floor(0.025 * (reps - 1)))
    hi_i = int(math.ceil(0.975 * (reps - 1)))
    lo_i = max(0, min(reps - 1, lo_i))
    hi_i = max(0, min(reps - 1, hi_i))

    return {
        "mean_excess": mean_x,
        "p_one_sided": p,
        "ci_low": boot_uncentered[lo_i],
        "ci_high": boot_uncentered[hi_i],
        "available": True,
    }


def _scenario_blockers(dataset, base, stress, baseline_base, baseline_stress):
    result = list(dataset.get("admission_blockers") or [])
    for name, outcome in (
        ("base", base),
        ("cost2x", stress),
        ("baseline_base", baseline_base),
        ("baseline_cost2x", baseline_stress),
    ):
        result.extend(
            f"{name}:{blocker}" for blocker in (outcome.get("blockers") or [])
        )
    return list(dict.fromkeys(result))


def _positive_net_and_excess(row: dict[str, Any]) -> bool:
    metrics = row.get("metrics")
    return (
        isinstance(metrics, dict)
        and _finite_number(metrics.get("net_total_return"))
        and float(metrics["net_total_return"]) > 0
        and _finite_number(row.get("mean_daily_excess"))
        and float(row["mean_daily_excess"]) > 0
    )


def extra_failures(row):
    reasons = []
    for prefix in ("", "stress_"):
        values = row[prefix + "metrics"]
        base = row[prefix + "baseline_metrics"]
        if values["closed_trades"] < 20:
            reasons.append(prefix + "incomplete_20")
        if not values["net_total_return"] > 0:
            reasons.append(prefix + "nonpositive_net")
        if not values["net_total_return"] > base["net_total_return"]:
            reasons.append(prefix + "cumulative_not_above_hold")
        if not row[prefix + "mean_daily_excess"] > 0:
            reasons.append(prefix + "daily_not_above_hold")
    return reasons


def _gate_reasons(row: dict[str, Any], asset_rows: list[dict[str, Any]]) -> list[str]:
    if row.get("data_rejected_before_performance"):
        return ["data_rejected_before_performance"]
    metrics = row.get("metrics") or {}
    benchmark = row.get("baseline_metrics") or {}
    reasons: list[str] = []
    if row.get("blockers"):
        reasons.append(
            "admission_blockers:" + ",".join(str(item) for item in row["blockers"])
        )
    if (
        not _finite_number(metrics.get("net_total_return"))
        or float(metrics["net_total_return"]) <= 0
    ):
        reasons.append("net_total_return_not_positive")
    if (
        not _finite_number(row.get("mean_daily_excess"))
        or float(row["mean_daily_excess"]) <= 0
    ):
        reasons.append("mean_daily_excess_not_positive")
    if (
        not _finite_number(row.get("p_holm_cumulative"))
        or float(row["p_holm_cumulative"]) > 0.05
    ):
        reasons.append(f"holm_p={row.get('p_holm_cumulative')}")
    if (
        not _finite_number(metrics.get("closed_trades"))
        or float(metrics["closed_trades"]) < 20
    ):
        reasons.append("closed_trades_lt_20")
    if (
        not _finite_number(metrics.get("max_drawdown"))
        or not _finite_number(benchmark.get("max_drawdown"))
        or float(metrics["max_drawdown"]) < float(benchmark["max_drawdown"]) - 1e-12
    ):
        reasons.append("drawdown_worse_than_buy_hold")
    if (
        not _finite_number(row.get("stress_mean_daily_excess"))
        or float(row["stress_mean_daily_excess"]) <= 0
    ):
        reasons.append("stress_excess_not_positive")
    peers = [
        peer
        for peer in asset_rows
        if peer.get("candidate", {}).get("family") == row["candidate"]["family"]
        and peer["candidate"].get("id") != row["candidate"]["id"]
    ]
    if not any(_positive_net_and_excess(peer) for peer in peers):
        reasons.append("same_family_other_variant_not_positive")
    return reasons


def _selected_from_rows(
    plan: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, dict[str, Any] | None]:
    selected: dict[str, dict[str, Any] | None] = {market: None for market in MARKETS}
    for market in MARKETS:
        eligible = [
            row
            for row in rows
            if row.get("market") == market and row.get("eligible") is True
        ]
        eligible.sort(
            key=lambda row: (
                -float(row["mean_daily_excess"]),
                row["asset_id"],
                row["candidate"]["id"],
            )
        )
        if eligible:
            row = eligible[0]
            selected[market] = {
                "asset_id": row["asset_id"],
                "candidate": dict(row["candidate"]),
            }
    return selected


def _final_point_gates(row: dict[str, Any]) -> list[str]:
    metrics = row.get("metrics") or {}
    baseline = row.get("baseline_metrics") or {}
    failures: list[str] = []
    if row.get("blockers"):
        failures.append("admission_blockers")
    if (
        not _finite_number(metrics.get("net_total_return"))
        or float(metrics["net_total_return"]) <= 0
    ):
        failures.append("net_total_return")
    if (
        not _finite_number(row.get("mean_daily_excess"))
        or float(row["mean_daily_excess"]) <= 0
    ):
        failures.append("mean_daily_excess")
    if (
        not _finite_number(metrics.get("max_drawdown"))
        or not _finite_number(baseline.get("max_drawdown"))
        or float(metrics["max_drawdown"]) < float(baseline["max_drawdown"]) - 1e-12
    ):
        failures.append("drawdown")
    if (
        not _finite_number(row.get("stress_mean_daily_excess"))
        or float(row["stress_mean_daily_excess"]) <= 0
    ):
        failures.append("stress_excess")
    if (
        not _finite_number(metrics.get("closed_trades"))
        or float(metrics["closed_trades"]) < 20
    ):
        failures.append("closed_trades_lt_20")
    return failures
