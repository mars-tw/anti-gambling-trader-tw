"""Reconcile sealed paper candidates on invocation. No scheduler or trading interface."""

from __future__ import annotations

import argparse
from copy import deepcopy
import datetime as dt
import json
import math
from pathlib import Path

import review_run as audit
import rotation as engine
from rotation_study import CONFIG, BENCH, check_pool, day, pinned, record
from review_run import require, sha, load


def read_source(root, pin):
    """Pin the original immutable admission. Recompute eligibility without executing research files."""
    if (root / "artifact-manifest.json").exists():
        report = audit.review_run(root, pin)
        require(
            report["status"] == "VERIFIED" and report["orders"] == 0, "未通過原始驗收"
        )
        basket = load(root / "results/paper-basket.json")
        plan = load(root / "run-plan.json")
        pools = {a["asset_id"]: a for a in plan["assets"]}
        require(
            sha(root / "artifact-manifest.json") == pin
            and sha(root / "results/paper-basket.json")
            == load(root / "verification.json")["basket_sha256"],
            "批次已改變",
        )
    else:
        from rotation_study import verify_validation, final_gates

        basket = pinned(root / "paper-basket.json", pin)
        final = pinned(root / "final.json", basket["final"])
        val = pinned(root / "validation.json", final["validation"])
        plan = pinned(root / "plan.json", val["plan_sha256"])
        chosen = verify_validation(plan, val)
        require(
            chosen == val["selected"]
            and set(final["markets"]) == {m for m, v in chosen.items() if v},
            "保留期選擇不符",
        )
        for m, r in final["markets"].items():
            audit.check_evidence(
                r, dict(config=CONFIG[m], required_blockers=set()), 3999
            )
            require(
                r["market"] == m
                and all(r[k] == chosen[m][k] for k in ("candidate", "asset_id")),
                "入籃身份不符",
            )
        require(final_gates(final["markets"]) == basket["entries"], "不合格的入籃紀錄")
        pools = {k: pinned(root / (k + ".json"), h) for k, h in plan["sha256"].items()}
    require(
        basket["orders"] == 0 and basket["live_execution"] is False, "只允許紙上研究"
    )
    entries = []
    for item in basket["entries"]:
        d = pools[item["asset_id"]]
        require(
            item["status"] == "PAPER_CANDIDATE"
            and item["candidate"] in engine.candidates()
            and item["market"] == d["market"]
            and item["asset_id"] == d["market"] + "_" + d["symbol"],
            "不是本版輪動規則",
        )
        if "config" in d:
            require(
                all(d["config"][k] == v for k, v in CONFIG[d["market"]].items()),
                "歷史成本不相容",
            )
        entries.append(
            dict(
                item,
                members=d["members"],
                positions=d["positions"],
                holdout_end=d["final_holdout"][1],
            )
        )
    return entries


def evaluate(entry, d, start, end):
    """Non-overlapping forward checkpoint. No repeated significance testing or promotion."""
    require(
        d["validation"] == [start, end]
        and check_pool(d) == entry["asset_id"]
        and d["members"] == entry["members"]
        and d["positions"] == entry["positions"],
        "觀察期間或成分錯置",
    )
    row = {"blockers": list(d["admission_blockers"])}
    for mult, prefix in [(1, ""), (2, "stress_")]:

        def run(rule):
            return engine.backtest(d, rule, start, end, CONFIG[d["market"]], mult)

        base = run(BENCH)
        strategy = run(entry["candidate"])
        row[prefix + "metrics"] = strategy["metrics"]
        row[prefix + "baseline_metrics"] = base["metrics"]
        row[prefix + "mean_daily_excess"] = math.fsum(
            x - y for x, y in zip(strategy["returns"], base["returns"], strict=True)
        ) / len(strategy["returns"])
        row["blockers"].extend(base["blockers"] + strategy["blockers"])
    return row


def advance(state, folder, today):
    """A suspension is terminal for this admission. Preserve both evidence and reasons."""
    result = deepcopy(state)
    result["active"] = []
    for entry in state["active"]:
        begin = day(entry["next_start"])
        # Begins on the first of the next full month. No accelerated clock.
        while begin.replace(year=begin.year + 2) <= today:
            following = begin.replace(year=begin.year + 2)
            end = str(following - dt.timedelta(days=1))
            proof = dict(start=str(begin), end=end)
            try:
                path = folder / end / (entry["asset_id"] + ".json")
                h = sha(path)
                proof["sha256"] = h
                row = evaluate(entry, pinned(path, h), str(begin), end)
                reasons = engine._final_point_gates(row) + engine.extra_failures(row)
                proof["metrics"] = row
            except (
                KeyError,
                ValueError,
                TypeError,
                ArithmeticError,
                OSError,
                IndexError,
            ) as exc:
                reasons = ["missing_or_invalid_data", type(exc).__name__]
            proof["reasons"] = reasons
            entry = dict(entry, checks=[*entry["checks"], proof])
            if reasons:
                result["suspended"].append(dict(entry, status="SUSPENDED"))
                break
            begin = following
            entry = dict(entry, status="FORWARD_PAPER", next_start=str(begin))
        else:
            result["active"].append(entry)
    return result


def reconcile(root, pin, folder, state):
    today = dt.datetime.now(dt.timezone.utc).date()
    entries = read_source(root, pin)
    require(
        not state.resolve().is_relative_to(root.resolve()), "監控紀錄必須在原始批次外"
    )
    state.mkdir(exist_ok=True, parents=True)
    binding = {
        p.name: sha(p)
        for p in (
            Path(__file__),
            Path(engine.__file__),
            Path(audit.__file__),
            Path(check_pool.__code__.co_filename),
        )
    }
    paths = sorted(state.iterdir())
    previous = None
    if not paths:
        first = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        require(
            all(first > day(e["holdout_end"]) for e in entries), "不得把保留期當成前瞻"
        )
        value = dict(
            source=pin,
            engine=binding,
            orders=0,
            live_execution=False,
            suspended=[],
            active=[dict(e, checks=[], next_start=str(first)) for e in entries],
        )
    else:
        for i, path in enumerate(paths):
            require(
                path.name == f"{i:06d}.json" and not path.is_symlink(), "監控序號錯誤"
            )
            h = sha(path)
            value = pinned(path, h)
            require(
                value["source"] == pin
                and value["engine"] == binding
                and value["previous"] == previous
                and value["orders"] == 0
                and value["live_execution"] is False,
                "監控鏈或版本變更",
            )
            previous = h
        require(day(value["as_of"]) <= today, "監控時間倒退")
        require(
            sorted(x["asset_id"] for x in entries)
            == sorted(x["asset_id"] for x in value["active"] + value["suspended"]),
            "監控策略缺漏",
        )
    updated = advance(value, folder, today)
    if not paths or updated != value:
        updated.update(as_of=str(today), previous=previous)
        previous = record(state / f"{len(paths):06d}.json", updated)
    return dict(
        active=len(updated["active"]),
        suspended=len(updated["suspended"]),
        orders=0,
        receipt=previous,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("run", type=Path)
    cli.add_argument("pin")
    cli.add_argument("--observations", type=Path, required=True)
    cli.add_argument("--state", type=Path, required=True)
    args = cli.parse_args()
    print(json.dumps(reconcile(args.run, args.pin, args.observations, args.state)))


if __name__ == "__main__":
    main()
