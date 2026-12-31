"""Offline grouped research. Freeze all pools, count every trial and open the final data at most once."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import math
from pathlib import Path
import re

import rotation as kernel
import review_run as audit
from review_run import require, canonical, load, sha

COSTS = {
    "tw": ("TWD", 1_000_000, 1000, 14.25, 10, 30),
    "us": ("USD", 100_000, 1, 5, 5, 0),
    "crypto": ("USDT", 10_000, 0.000001, 10, 10, 0),
}
FIELDS = (
    "currency",
    "initial_equity",
    "lot_size",
    "fee_bps_each_side",
    "slippage_bps_each_side",
    "sell_tax_bps",
)
CONFIG = {k: dict(zip(FIELDS, v, strict=True)) for k, v in COSTS.items()}
PERIODS = ("warmup", "development", "validation", "final_holdout")
BENCH = {"id": "buy_hold"}
SEED = 20261103


def record(path, obj):
    payload = (canonical(obj) + "\n").encode()
    with path.open("xb") as out:
        out.write(payload)
    require(path.read_bytes() == payload, "寫入核對失敗")
    return sha(path)


def pinned(path, pin):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin, "資料指紋不符")
    value = audit.parse(raw.decode("utf-8-sig"))
    require(isinstance(value, dict), "需要 JSON 物件")
    return value


def day(s):
    require(dt.date.fromisoformat(s).isoformat() == s, "日期格式錯誤")
    return dt.date.fromisoformat(s)


def check_pool(d, period="validation", previous=None):
    m = d["market"]
    cfg = CONFIG[m]
    require(
        re.fullmatch("[A-Za-z0-9_-]{1,48}", d["symbol"])
        and d["currency"] == cfg["currency"]
        and d["lot_size"] == cfg["lot_size"],
        "標的池識別、幣別或交易單位錯誤",
    )
    members = d["members"]
    require(
        members == list(d["panel"])
        and all(isinstance(x, str) and x for x in members)
        and type(d["positions"]) is int
        and 1 <= d["positions"] < len(members),
        "成分或部位數錯誤",
    )
    require(
        isinstance(d["admission_blockers"], list)
        and all(isinstance(z, str) and z for z in d["admission_blockers"]),
        "未列入籃限制",
    )
    prev_end = None
    for field in PERIODS:
        start, end = map(day, d[field])
        require(start <= end and (prev_end is None or prev_end < start), "分期重疊")
        prev_end = end
    dates = d["dates"]
    calendar = list(map(day, dates))
    require(
        dates == sorted(set(dates))
        and dates[0] >= d["warmup"][0]
        and dates[-1] <= d[period][1],
        "日期重複、越界或讀到未來",
    )
    allowed = 1 if m == "crypto" else 14
    require(
        all((b - a).days <= allowed for a, b in zip(calendar, calendar[1:])),
        "日曆有重大缺口",
    )
    for field in PERIODS[: PERIODS.index(period) + 1]:
        a, b = map(day, d[field])
        days = [t for t in calendar if a <= t <= b]
        require(
            len(days) >= (max(kernel.WINDOWS) if field == "warmup" else 8)
            and (days[0] - a).days < allowed
            and (b - days[-1]).days < allowed,
            "期間資料不足",
        )
    if previous is not None:
        require(
            all(
                d[k] == previous[k]
                for k in (*PERIODS, "market", "symbol", "positions", "members")
            )
            and dates[: len(previous["dates"])] == previous["dates"]
            and set(previous["admission_blockers"]) <= set(d["admission_blockers"]),
            "保留期變更原始資料或限制",
        )
    for symbol, q in d["panel"].items():
        require(
            isinstance(q["sources"], list)
            and q["sources"]
            and len(q["bars"]) == len(dates),
            "缺少資料來源或行情",
        )
        for source in q["sources"]:
            require(
                isinstance(source, dict)
                and (source.get("url") or source.get("path"))
                and re.fullmatch("[0-9a-f]{64}", source["sha256"]),
                "來源或指紋缺漏",
            )
        for op, close, volume in q["bars"]:
            require(
                all(
                    type(v) in (int, float) and math.isfinite(v)
                    for v in (op, close, volume)
                )
                and op >= 0
                and close > 0
                and volume >= 0,
                "日價或成交量錯誤",
            )
        for ex, (ratio, cash, pay) in q["actions"].items():
            require(
                day(ex)
                and audit.number(ratio) > 0
                and audit.number(cash) >= 0
                and (not cash or day(pay) >= day(ex)),
                "公司行動錯誤",
            )
        if previous is not None:
            old = previous["panel"][symbol]
            require(
                q["bars"][: len(old["bars"])] == old["bars"]
                and {
                    k: v
                    for k, v in q["actions"].items()
                    if k <= previous["validation"][1]
                }
                == {
                    k: v
                    for k, v in old["actions"].items()
                    if k <= previous["validation"][1]
                },
                "修改過往價格或公司行動",
            )
    return m + "_" + d["symbol"]


def score(d, rule, period, out):
    market = d["market"]
    aid = market + "_" + d["symbol"]
    cfg = CONFIG[market]
    validation = period == "validation"
    row = dict(
        asset_id=aid,
        market=market,
        candidate=rule,
        trial_id=f"{aid}:{rule['id']}",
        blockers=list(d["admission_blockers"]),
    )

    def replay(c, phase, mult):
        data = kernel.backtest(d, c, *d[phase], cfg, mult)
        if out is not None:
            path = out / f"{aid}.{c['id']}.{phase}.{mult}.json"
            if path.exists():
                require(c == BENCH and load(path) == data, "重複或基準不一致")
            else:
                record(path, data)
        return data

    if validation:
        row["development_metrics"] = replay(rule, "development", 1)["metrics"]
    for mult, prefix in [(1, ""), (2, "stress_")]:
        strategy = replay(rule, period, mult)
        hold = replay(BENCH, period, mult)
        require(strategy["dates"] == hold["dates"], "基準日期不符")
        delta = [
            a - b for a, b in zip(strategy["returns"], hold["returns"], strict=True)
        ]
        row[prefix + "metrics"] = strategy["metrics"]
        row[prefix + "baseline_metrics"] = hold["metrics"]
        row[prefix + "mean_daily_excess"] = sum(delta) / len(delta)
        for label, result in (("strategy", strategy), ("hold", hold)):
            row["blockers"].extend(f"{prefix}{label}:{b}" for b in result["blockers"])
        if mult == 1:
            parts = () if validation else ("final",)
            reps = 49999 if validation else 3999
            seed = kernel._stable_seed(SEED, *parts, aid, rule["id"])
            boot = kernel.bootstrap_excess(
                delta, 30 if market == "crypto" else 21, reps, seed
            )
            row.update(bootstrap=boot, p_raw=boot["p_one_sided"])
    audit.check_evidence(
        row, dict(config=cfg, required_blockers=set(d["admission_blockers"])), reps
    )
    return row


def verdicts(rows, old):
    adjusted = audit.holm([*old, *(r["p_raw"] for r in rows)])
    for r, p in zip(rows, adjusted[len(old) :], strict=True):
        r["p_holm_cumulative"] = p
        peers = [q for q in rows if q["asset_id"] == r["asset_id"]]
        failures = kernel._gate_reasons(r, peers) + kernel.extra_failures(r)
        r.update(
            gate_reasons=failures,
            eligible=not failures,
            status="ELIGIBLE_VALIDATION" if not failures else "REJECTED",
        )
    return kernel._selected_from_rows({}, rows)


def final_gates(scored):
    adjusted = audit.holm([scored.get(m, {}).get("p_raw", 1.0) for m in kernel.MARKETS])
    entries = []
    for m, p in zip(kernel.MARKETS, adjusted, strict=True):
        if m not in scored:
            continue
        r = scored[m]
        failures = kernel._final_point_gates(r) + kernel.extra_failures(r)
        if p > 0.05:
            failures.append("final_holm")
        r.update(
            p_holm=p,
            gate_reasons=failures,
            status="REJECTED" if failures else "PAPER_CANDIDATE",
        )
        if not failures:
            require(not audit.reasons(r) and audit.prospective(r), "入籃獨立檢查失敗")
            entries.append(
                {k: r[k] for k in ("market", "asset_id", "candidate", "status")}
            )
    return entries


def validate(pools, prior, out):
    """Prior values are mandatory, including failed tests. Reserve failures as p=1 before scoring."""
    require(pools and len(pools) <= 6, "每批限一至六池")
    require(all(check_pool(d) == aid for aid, d in pools.items()), "輸入識別錯誤")
    require(len(set(k.lower() for k in pools)) == len(pools), "重複標的池")
    rules = kernel.candidates()
    require(
        not {":".join(key.split(":")[-2:]) for key in prior}.intersection(
            f"{k}:{c['id']}" for k in pools for c in rules
        ),
        "禁止重跑已登記試驗",
    )
    raw = [audit.p_value(p) for p in prior.values()]
    out.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for k, d in pools.items():
        # Record explicit member order. JSON object order is not part of canonical JSON.
        hashes[k] = record(out / (k + ".json"), d)
    reserved = {**prior, **{f"{k}:{c['id']}": 1.0 for k in pools for c in rules}}
    plan = dict(
        sha256=hashes,
        prior=prior,
        reserved=reserved,
        rules=rules,
        costs=CONFIG,
        seed=SEED,
        engine={
            p.name: sha(p)
            for p in [Path(__file__), Path(kernel.__file__), Path(audit.__file__)]
        },
        embargo=5,
        replicates=[49999, 3999],
        floor=20,
        alpha=0.05,
        orders=0,
    )
    freeze = record(out / "plan.json", plan)
    rows = [score(d, c, "validation", out) for d in pools.values() for c in rules]
    chosen = verdicts(rows, raw)
    ledger = {**prior, **{r["trial_id"]: r["p_raw"] for r in rows}}
    return record(
        out / "validation.json",
        dict(plan_sha256=freeze, trials=rows, selected=chosen, ledger=ledger),
    )


def verify_validation(plan, validation):
    rows = validation["trials"]
    ids = {
        f"{aid}:{rule['id']}" for aid in plan["sha256"] for rule in kernel.candidates()
    }
    require(
        plan["rules"] == kernel.candidates()
        and plan["costs"] == CONFIG
        and len(rows) == len(ids)
        and {r["trial_id"] for r in rows} == ids,
        "試驗清單不完整",
    )
    expected = dict(plan["prior"])
    for r in rows:
        require(
            r["candidate"] in kernel.candidates()
            and r["asset_id"] in plan["sha256"]
            and r["trial_id"] == r["asset_id"] + ":" + r["candidate"]["id"]
            and r["market"] == r["asset_id"].split("_")[0],
            "試驗識別錯誤",
        )
        audit.check_evidence(
            r, dict(config=CONFIG[r["market"]], required_blockers=set()), 49999
        )
        expected[r["trial_id"]] = r["p_raw"]
    require(expected == validation["ledger"], "歷史帳本不完整")
    snapshot = canonical(rows)
    selected = verdicts(rows, list(plan["prior"].values()))
    require(
        canonical(rows) == snapshot and selected == validation["selected"],
        "樣本外驗證決策不符",
    )
    return selected


def finish(out, pin, extensions):
    """Only call with an independently checked validation pin. Never touch unused final files."""
    validation = pinned(out / "validation.json", pin)
    plan = pinned(out / "plan.json", validation["plan_sha256"])
    require(
        all(
            sha(p) == plan["engine"][p.name]
            for p in (Path(__file__), Path(kernel.__file__), Path(audit.__file__))
        ),
        "程式已改版",
    )
    chosen = verify_validation(plan, validation)
    scored = {}
    if any(chosen.values()):
        require(extensions is not None, "需獨立保留期資料")
        require(not (out / "final-consumed.json").exists(), "保留期已使用")
        record(out / "final-consumed.json", dict(validation=pin, selected=chosen))
        for m, c in chosen.items():
            if not c:
                continue
            aid = c["asset_id"]
            old = pinned(out / (aid + ".json"), plan["sha256"][aid])
            old["panel"] = {s: old["panel"][s] for s in old["members"]}
            require(
                not old["admission_blockers"] and check_pool(old) == aid,
                "驗證資料有限制",
            )
            d = load(extensions / (aid + ".json"))
            require(check_pool(d, "final_holdout", old) == aid, "保留期配對錯誤")
            record(out / (aid + ".extension.json"), d)
            scored[m] = score(d, c["candidate"], "final_holdout", out)
    entries = final_gates(scored)
    final = record(
        out / "final.json",
        dict(validation=pin, markets=scored, holdout_tested=bool(scored)),
    )
    return record(
        out / "paper-basket.json",
        dict(entries=entries, final=final, orders=0, live_execution=False),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    v = modes.add_parser("validate")
    v.add_argument(
        "history",
        type=Path,
        help="JSON object with complete ledger of trial ID to raw p",
    )
    v.add_argument("pools", type=Path, nargs="+")
    f = modes.add_parser("finish")
    f.add_argument("pin", help="reviewed validation.json SHA256")
    f.add_argument("--extensions", type=Path)
    for sub in (v, f):
        sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "validate":
        datasets = [load(p) for p in args.pools]
        pools = {check_pool(d): d for d in datasets}
        require(len(pools) == len(datasets), "標的池重複")
        pin = validate(pools, load(args.history)["ledger"], args.out)
        print("validation", pin)
        if any(load(args.out / "validation.json")["selected"].values()):
            return
    else:
        pin = args.pin
    receipt = finish(args.out, pin, getattr(args, "extensions", None))
    print("paper-basket", receipt)
    from paper_review import reconcile

    print(
        reconcile(
            args.out,
            receipt,
            args.out.parent / "observations",
            args.out.with_name(args.out.name + "-monitor"),
        )
    )


if __name__ == "__main__":
    main()
