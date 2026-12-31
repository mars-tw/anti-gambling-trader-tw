"""Read a sealed, staged research batch. Separate strategy outcomes from the Holm family."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import review_run as audit
from review_run import require

DROP = "diagnostic_exclusion_only"
CASH = "cash_control_only"


def economic(row):
    """Both costs, both return measures, strictly positive net, and both trade floors."""
    return (audit.prospective(row) and row["mean_daily_excess"] > 0
            and row["stress_mean_daily_excess"] > 0)


def split(plan, rows):
    assets = {a["asset_id"]: a for a in plan["assets"]}
    full, dropped = {}, {}
    for key, asset in assets.items():
        gone = asset.get("excluded")
        require((gone is not None) == (DROP in asset.get("additional_admission_blockers", [])),
                f"剔除用途與計畫不符 {key}")
        members = asset.get("members", [asset["symbol"]])
        require(isinstance(members, list) and members and len(set(members)) == len(members)
                and all(isinstance(s, str) and s for s in members), f"成分清單有誤 {key}")
        if gone is None:
            full[key] = members
            continue
        parent = f"{asset['market']}_{asset['parent']}"
        source = assets[parent]
        require(source.get("excluded") is None and gone in source["members"]
                and members == [s for s in source["members"] if s != gone]
                and all(asset[k] == source[k] for k in
                        ("config", "positions", "warmup", "development", "validation", "final_holdout"))
                and (parent, gone) not in dropped, f"剔除池與原池不匹配 {key}")
        dropped[parent, gone] = key
    if dropped or "deletion" in plan.get("rules", {}):
        require(set(dropped) == {(key, s) for key in full for s in full[key]}, "逐股剔除清單不完整")

    groups = {"strategy": [], "control": [], "deletion": []}
    for r in rows:
        key = r["asset_id"]
        family = r["candidate"]["family"]
        flags = plan.get("signal_blockers", {}).get(family, {}).get(r["market"], [])
        control = CASH in flags
        if family == "cash_segregated_control":
            require(control, "留現金對照缺少用途標記")
        require((CASH in r["blockers"]) == control and (DROP in r["blockers"]) == (key not in full),
                f"試驗用途與凍結計畫不符 {r['trial_id']}")
        # Deleting a member of a cash-control pool is one diagnostic, never two trials.
        role = "deletion" if key not in full else "control" if control else "strategy"
        require(role == "strategy" or not r["eligible"], "診斷或對照不得晉級")
        groups[role].append(r)
    return full, dropped, groups


def contributors(row, members, prefix):
    books = []
    for field in ("metrics", "baseline_metrics"):
        m = row[prefix + field]
        book = m["pnl_by_stock"]
        require(set(book) == set(members) and math.isclose(
            math.fsum(audit.number(v) for v in book.values()), m["final_equity"] - m["initial_equity"],
            rel_tol=1e-10, abs_tol=1e-5), "逐股損益無法對回淨值")
        books.append(book)
    pnl, baseline = books
    excess = {s: pnl[s] - baseline[s] for s in members}
    scenario = row["concentration"]["cost2x" if prefix else "base"]
    for field, book in (("profit", pnl), ("excess", excess)):
        positive = sorted((s for s in book if book[s] > 1e-7), key=lambda s: (-book[s], s))
        recorded = scenario[field]
        require(recorded["stock"] == next(iter(positive), None), "最大貢獻股不符")
        if not positive:
            require(all(recorded[k] is None for k in ("top", "top3", "hhi")), "無正獲利卻宣稱有集中度")
            continue
        total = math.fsum(book[s] for s in positive)
        weights = [book[s] / total for s in positive]
        for key, expected in (("top", weights[0]), ("top3", math.fsum(weights[:3])),
                              ("hhi", math.fsum(w*w for w in weights))):
            require(math.isclose(expected, audit.number(recorded[key]), abs_tol=1e-10),
                    f"集中度不符 {row['trial_id']} {prefix}{field} {key}")
    return scenario


def verify_removals(full, dropped, groups):
    by_rule = {(r["asset_id"], r["candidate"]["id"]): r for r in groups["deletion"]}
    members = dict(full)
    for (parent, gone), key in dropped.items():
        members[key] = [s for s in full[parent] if s != gone]
    for r in groups["deletion"] + groups["control"]:
        for prefix in ("", "stress_"):
            contributors(r, members[r["asset_id"]], prefix)
    peers = {}
    for row in groups["deletion"]:
        peers.setdefault(row["asset_id"], []).append(row)
    result = dict(top_profit_retained=0, all_critical_retained=0, every_deletion_retained=0,
                  critical_original_gates=0)
    for row in groups["strategy"]:
        key, rule = row["asset_id"], row["candidate"]["id"]
        base, stress = (contributors(row, full[key], p) for p in ("", "stress_"))
        names = {sc[k]["stock"] for sc in (base, stress) for k in ("profit", "excess")} - {None}
        checks = row["removal_checks"]
        require(set(checks) == names, "重大貢獻股剔除核對缺漏")
        tests = {s: by_rule[dropped[key, s], rule] for s in full[key]}
        for s in names:
            alt = tests[s]
            clean = dict(alt, blockers=[v for v in alt["blockers"] if v != DROP])
            ok = economic(alt) and not audit.reasons(clean, peers[alt["asset_id"]])
            check = checks[s]
            require(check["trial"] == alt["trial_id"] and check["economic"] is economic(alt)
                    and check["passed"] is ok, "剔除結果與實算試驗不符")
        passed = bool(names) and all(checks[s]["passed"] for s in names)
        require(not row["eligible"] or passed, "重大貢獻股剔除未通過卻晉級")
        if economic(row):
            first = base["profit"]["stock"]
            result["top_profit_retained"] += economic(tests[first])
            result["all_critical_retained"] += bool(names) and all(economic(tests[s]) for s in names)
            result["every_deletion_retained"] += all(economic(t) for t in tests.values())
            result["critical_original_gates"] += passed
    return result


def breakdown(plan, rows):
    full, dropped, groups = split(plan, rows)
    main = groups["strategy"]
    unique = {(a["market"], s) for a in plan["assets"] for s in full.get(a["asset_id"], [])}
    result = {
        "full_units": len(full), "deletion_units": len(dropped), "distinct_instruments": len(unique),
        "roles": {k: len(v) for k, v in groups.items()},
        "strategy_only": {
            "trade_floor_both": sum(map(audit.both_trade_floor, main)),
            "daily_wins_both": sum(min(r["mean_daily_excess"], r["stress_mean_daily_excess"]) > 0 for r in main),
            "cumulative_wins_both": sum(map(audit.combined_wins, main)),
            "economic": sum(map(economic, main)),
            "economic_and_drawdown": sum(economic(r) and r["metrics"]["max_drawdown"] + 1e-12
                                         >= r["baseline_metrics"]["max_drawdown"] for r in main),
            "raw_significant": sum(r["p_raw"] <= .05 for r in main),
            "holm_significant": sum(r["p_holm_cumulative"] <= .05 for r in main),
            "terminal_unclosed": sum(any(x.endswith(":terminal_unclosed") for x in r["blockers"]) for r in main),
        },
    }
    if dropped:
        result["removals_among_economic"] = verify_removals(full, dropped, groups)
    roles = {(r["asset_id"], r["candidate"]["id"]): k for k, trials in groups.items() for r in trials}
    return result, roles


def review(directory, pin=None):
    root = Path(directory).resolve(strict=True)
    manifest = audit.resolve_file(root, "artifact-manifest.json")
    digest = audit.sha(manifest)
    report = audit.review_run(root, digest if pin is None else pin)
    require(pin is None or pin.lower() == digest, "清單指紋與指定版本不符")
    files = {f["path"]: f["sha256"] for f in audit.load(manifest)["files"]}
    require(audit.sha(manifest) == digest, "複核期間清單改變")

    def read(name):
        data = audit.resolve_file(root, name).read_bytes()
        require(hashlib.sha256(data).hexdigest() == files[name], f"複核期間資料改變 {name}")
        return audit.parse(data.decode("utf-8-sig"))

    plan = read("run-plan.json")
    rows = read("results/validation.json")["trials"]
    scope, roles = breakdown(plan, rows)
    require(sum(scope["roles"].values()) == report["counts"]["trials"], "試驗分類總數錯誤")
    for entry in report["comparisons"]:
        entry["role"] = roles[entry["asset_id"], entry["candidate"]]
    report["breakdown"] = scope
    return report


def human(report):
    scope, totals = report["breakdown"], report["counts"]
    n, checks = scope["roles"], scope["strategy_only"]
    holdout = "已使用" if report["holdout_tested"] else "未使用"
    lines = [
        f"已核對 {report['run_id']}。紙上籃 {totals['admitted']} 筆，保留期{holdout}，下單 {report['orders']} 筆。",
        f"原始標的或股票池 {scope['full_units']} 個，剔除池 {scope['deletion_units']} 個。"
        f"按市場與代號去重共 {scope['distinct_instruments']} 檔。",
        f"正式策略 {n['strategy']} 組，留現金對照 {n['control']} 組，逐檔剔除 {n['deletion']} 組。"
        f"本輪 {totals['trials']} 筆加歷史 {totals['prior_trials']} 筆，共校正 {totals['holm_family']} 筆。",
        f"以下只計正式策略。兩種成本都滿 20 趟有 {checks['trade_floor_both']} 組，"
        f"日均勝持有 {checks['daily_wins_both']} 組，累計勝持有 {checks['cumulative_wins_both']} 組。",
        f"兩種成本都達趟數、淨利、日均及累計超額要求共 {checks['economic']} 組，"
        f"再檢查回撤剩 {checks['economic_and_drawdown']} 組。",
    ]
    if "removals_among_economic" in scope:
        r = scope["removals_among_economic"]
        lines.append(f"從報酬與趟數達標的 {checks['economic']} 組分別檢查，移除正常成本最大獲利股後仍達標 "
                     f"{r['top_profit_retained']} 組，逐一移除任一股票都達標 {r['every_deletion_retained']} 組。"
                     f"重要個股剔除後通過原驗證門檻 {r['critical_original_gates']} 組。")
    if n["control"]:
        lines.append("再投入與留現金的差額包含資金曝險和複利影響，無法單獨證明選股優勢。")
    if checks["terminal_unclosed"]:
        lines.append(f"策略或基準有期末未平倉的共 {checks['terminal_unclosed']} 組，帳面估值不能算作已完成交易。")
    lines.append(f"正式策略原始 p ≤ 0.05 有 {checks['raw_significant']} 組，Holm 校正後 "
                 f"{checks['holm_significant']} 組，原驗證合格 {totals['validated']} 組。")
    mismatches = [r for r in report["daily_compound_disagreements"] if r["role"] == "strategy"]
    if mismatches:
        lines.append(f"日均和累計判斷不同的正式策略有 {len(mismatches)} 組，差額單位為百分點。")
        for r in mismatches:
            for scenario, label in (("base", "正常"), ("stress", "雙倍")):
                day, total = r[scenario + "_daily_excess"], r[scenario + "_cumulative_excess"]
                if (day > 0) != (total > 0):
                    lines.append(f"{r['asset_id']} / {r['candidate']}（{label}）日均 {100*day:+.5f}，累計 {100*total:+.2f}。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="唯讀核對策略、對照與剔除試驗。")
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = review(args.run_directory, args.manifest_sha256)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError, csv.Error) as error:
        report = {"status": "BLOCKED", "error": f"無法核對試驗分類或證據。{error}"}
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False) if args.json
          else report["error"] if "error" in report else human(report))
    return 0 if report["status"] == "VERIFIED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
