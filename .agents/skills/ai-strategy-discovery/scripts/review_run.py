"""Read and reconcile a completed staged paper packet. Python 3.10+, offline, stdlib only.

The caller chooses a run directory. Price references may point into a sibling
run under the same research folder. No code from the evidence tree is loaded.
An external manifest pin is optional; local hashes alone do not prove authorship.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re
import sys


MARKETS = ("tw", "us", "crypto")
SOURCES = {
    "plan_sha256": "run-plan.json", "prior_trials_sha256": "prior-trials.json",
    "engine_sha256": "runner.py", "batch_runner_sha256": "batch_runner.py",
    "history_signals_sha256": "history_signals.py", "prepare_sha256": "prepare.py",
    "paper_basket_sha256": "paper_basket.py", "legacy_test_sha256": "test_runner.py",
    "test_batch_runner_sha256": "test_batch_runner.py",
    "test_staged_funding_sha256": "test_staged_funding.py",
    "test_paper_basket_sha256": "test_paper_basket.py",
}


class Invalid(ValueError):
    """Malformed, unsupported or inconsistent evidence."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def canonical(value):
    # Unlike Python equality, JSON distinguishes false from 0 and true from 1.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def parse(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "JSON 欄位重複")
        return obj

    def finite(token):
        value = float(token)
        require(math.isfinite(value), "JSON 含非有限數字")
        return value

    return json.loads(text, parse_constant=finite, parse_float=finite, object_pairs_hook=unique)


def load(path):
    value = parse(path.read_text(encoding="utf-8-sig"))
    require(isinstance(value, dict), f"{path.name} 必須為 JSON 物件")
    return value


def sha(path):
    checksum = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def resolve_file(base, name, *, sibling=False):
    require(isinstance(name, str) and not any(c in name for c in ("\\", ":", "\x00")),
            "證據路徑格式錯誤")
    parts = name.split("/")
    if sibling and parts[:1] == [".."]:
        base, parts = base.parent, parts[1:]
    require(parts and all(part not in ("", ".", "..") for part in parts), "證據路徑超出範圍")
    path = base.joinpath(*parts)
    resolved = path.resolve(strict=True)
    require(resolved.is_relative_to(base) and resolved == path and resolved.is_file(),
            f"缺檔或有重新導向：{name}")
    return resolved


def number(value):
    require(type(value) in (int, float) and math.isfinite(value), "預期為有限數值")
    return value


def integer(value):
    require(type(value) is int and value >= 0, "預期為非負整數")
    return value


def p_value(value):
    require(0 < number(value) <= 1, "p 值必須大於 0 且不超過 1")
    return value


def holm(raw):
    """Holm step-down: monotonise in sorted order, then restore each slot."""
    result = [0.0] * len(raw)
    running = 0.0
    for i, index in enumerate(sorted(range(len(raw)), key=raw.__getitem__)):
        running = max(running, (len(raw) - i) * p_value(raw[index]))
        result[index] = min(1.0, running)
    return result


def verify_manifest(root, verification, pin):
    path = resolve_file(root, "artifact-manifest.json")
    expected = verification["artifact_manifest"]
    actual = sha(path)
    require(actual == expected["sha256"] and (pin is None or actual == pin.lower()), "正式清單雜湊不符")
    manifest = load(path)
    files, size = {}, 0
    for item in manifest["files"]:
        name = item["path"]
        require(name not in files, "清單檔名重複")
        member = resolve_file(root, name)
        require(member.stat().st_size == integer(item["bytes"]) and sha(member) == item["sha256"],
                f"大小或雜湊不符：{name}")
        size += item["bytes"]
        files[name] = item["sha256"]
    for evidence in (manifest, expected):
        require(integer(evidence["file_count"]) == len(files) and integer(evidence["bytes"]) == size,
                "正式清單檔數或總大小錯誤")
    return files


def verify_plan(root, read, files, verification):
    plan, design, armed = read("run-plan.json"), read("design.json"), read("armed.json")
    require(root.name == plan["run_id"] == design["run_id"], "研究編號不一致")
    require(canonical(design["candidates"]) == canonical(plan["candidates"]) and not armed["data_rejections"],
            "不支援缺少實算資料或規則不一致的批次")
    require(plan["profile"]["live_orders_authorized"] is False and plan["execution"]["long_only"] is True
            and plan["execution"]["leverage"] is False, "超出只做多的紙上範圍")
    for key, filename in SOURCES.items():
        require(files[filename] == armed[key], f"凍結檔案不符：{filename}")
    freeze = read("input-freeze.json")
    require(canonical(freeze) == canonical(verification.get("input_freeze", verification.get("freeze")))
            and freeze["armed_sha256"] == files["armed.json"]
            and freeze["design_sha256"] == plan["design_sha256"] == files["design.json"]
            and freeze.get("data_sha256", freeze.get("data_hashes")) == armed["data_sha256"]
            and any(freeze.get(k) is True for k in ("original_gates_equal", "original_acceptance", "acceptance_unchanged"))
            and plan["engine_snapshot_sha256"] == armed["engine_sha256"]
            and verification["original_gates_unchanged"] is True, "凍結證據不符")
    expected = {
        "closed_trades_min": 20, "cost_stress_multiplier": 2, "holm_adjusted_p_max": .05,
        "net_total_return_positive": True, "mean_daily_excess_positive": True,
        "drawdown_no_worse_than_buy_hold": True, "stress_excess_mean_positive": True,
        "same_family_other_variant_positive_net_and_excess": True,
        "no_data_or_execution_admission_blockers": True,
    }
    gates = plan["acceptance"]["validation"]
    require(canonical({k: gates[k] for k in expected}) == canonical(expected), "原驗證門檻變更")
    stats, baseline = plan["statistics"], plan["baseline_definition"]
    require(canonical(plan["cost_multipliers"]) == "[1,2]" and plan["embargo_sessions"] == 5
            and baseline["funding_sessions"] == 20 and baseline["funding_floor"] == .90
            and stats["block_sessions"] == {"tw":21, "us":21, "crypto":30}
            and stats["bootstrap_replicates"] == 49999 and stats["final_bootstrap_replicates"] == 3999
            and stats["seed"] == 20261103, "成本、分批基準或統計設定不符")
    allowed = {f"{market}_{symbol}" for market, symbols in design["markets"].items() for symbol in symbols}
    assets = {a["asset_id"]: a for a in plan["assets"]}
    require(set(design["markets"]) == set(MARKETS) and len(assets) == len(plan["assets"])
            and allowed == set(assets) == set(armed["data_sha256"]) == set(plan["data_inputs"]), "標的清單不符")
    for key, asset in assets.items():
        require(key == f"{asset['market']}_{asset['symbol']}" and asset["data_rejected_before_performance"] is False,
                f"標的身分不符：{key}")
        config = asset["config"]
        require(number(config["initial_equity"]) > 0 and number(config["lot_size"]) > 0
                and number(config["fee_bps_each_side"]) > 0 and number(config["slippage_bps_each_side"]) > 0
                and number(config["sell_tax_bps"]) >= 0, f"本金、交易單位或成本設定不符：{key}")
        windows = [asset[k] for k in ("warmup","development","validation","final_holdout")]
        require(all(len(w) == 2 and date.fromisoformat(w[0]) <= date.fromisoformat(w[1]) for w in windows)
                and all(a[1] < b[0] for a, b in zip(windows, windows[1:]))
                and windows[-1] == ["2024-01-01","2025-12-31"] and windows[-2][1] == "2023-12-31",
                f"時序切分錯誤：{key}")
        info = plan["data_inputs"][key]
        name = asset["data_path"]
        require(name == info["source"] and name.endswith("/bars.json") and "/data/" in "/" + name,
                f"行情路徑不符：{key}")
        path = resolve_file(root, name, sibling=True)
        require(sha(path) == armed["data_sha256"][key] == info["sha256"], f"行情雜湊不符：{key}")
        raw = load(path)
        require(raw.get("data_status") != "data_rejected" and raw["symbol"] == asset["symbol"]
                and raw["market"] == asset["market"] and raw["currency"] == asset["config"]["currency"]
                and number(raw["lot_size"]) == number(asset["config"]["lot_size"]), f"行情或單位不符：{key}")
        asset["required_blockers"] = set(raw.get("admission_blockers", [])) | set(asset.get("additional_admission_blockers", []))
    return plan, armed, assets


def verify_prior(root, prior, plan):
    old = prior["tests"]
    require(old and len(old) == len({row["trial_id"] for row in old}), "歷史試驗缺漏或重複")
    previous = old[-1]["trial_id"].split(":", 1)[0]
    require(re.fullmatch(r"\d{8}-[A-Za-z0-9_-]+", previous) and previous != root.name, "無法辨識前輪")
    ledger = resolve_file(root, f"../{previous}/prior-trials.json", sibling=True)
    results = resolve_file(root, f"../{previous}/results/validation.json", sibling=True)
    require(sha(ledger) == prior.get("inherited_ledger_sha256", prior.get("previous_ledger_sha256"))
            and sha(results) == prior["source_validation_sha256"] == plan["legacy_validation_sha256"],
            "前輪試驗或驗證檔雜湊不符")
    previous_result = load(results)
    require(previous_result["run_id"] == previous and previous_result["status"] == "completed"
            and canonical(old) == canonical(load(ledger)["tests"] + previous_result["trials"]),
            "前輪原始試驗未完整承接")
    return [p_value(row["p_raw"]) for row in old]


def metrics(value, config, benchmark=False):
    require(value["currency"] == config["currency"] and number(value["initial_equity"]) == config["initial_equity"] > 0,
            "資金或幣別不符")
    require(math.isclose(number(value["net_total_return"]), number(value["final_equity"]) / value["initial_equity"] - 1,
                         rel_tol=1e-12, abs_tol=1e-12), "累計淨報酬與期末資金不符")
    require(-1 <= number(value["max_drawdown"]) <= 0 and 0 <= number(value["exposure"]) <= 1
            and min(number(value["fees_paid"]), number(value["taxes_paid"])) >= 0, "回撤、曝險或成本不合理")
    integer(value["closed_trades"])
    if benchmark:
        require(value["benchmark_funding_sessions"] == 20 and value["benchmark_funding_floor"] == .90
                and 0 <= number(value["benchmark_funding_fraction"]) <= 1+1e-12
                and math.isclose(number(value["benchmark_funding_principal_committed"]) / value["initial_equity"],
                                 value["benchmark_funding_fraction"], abs_tol=1e-12), "分批基準資金不符")


def check_evidence(row, asset, replicates):
    for key in ("metrics","stress_metrics","baseline_metrics","stress_baseline_metrics"):
        metrics(row[key], asset["config"], "baseline" in key)
    boot = row["bootstrap"]
    p = p_value(row["p_raw"])
    require(boot["available"] is True and number(boot["ci_low"]) <= number(boot["ci_high"])
            and number(boot["mean_excess"]) == number(row["mean_daily_excess"])
            and p == p_value(boot["p_one_sided"])
            and p >= 1 / (replicates + 1)
            and abs(p * (replicates+1) - round(p * (replicates+1))) <= 1e-8,
            "重抽樣 p 值、區間、解析度或平均日超額不符")
    number(row["stress_mean_daily_excess"])
    require(isinstance(row["blockers"], list) and all(isinstance(v,str) and v for v in row["blockers"])
            and asset["required_blockers"] <= set(row["blockers"]), "資料限制未完整保留")
    for key in ("baseline_metrics","stress_baseline_metrics"):
        require(row[key]["benchmark_funding_fraction"] >= .90 or any("benchmark_underfunded" in v for v in row["blockers"]),
                "分批買進持有未達 90% 投入卻缺少限制標記")


def combined_wins(row):
    return all(row[prefix+"metrics"]["net_total_return"] > row[prefix+"baseline_metrics"]["net_total_return"]
               for prefix in ("", "stress_"))


def both_trade_floor(row):
    return min(row["metrics"]["closed_trades"], row["stress_metrics"]["closed_trades"]) >= 20


def prospective(row):
    """Additional plain-language tests, never a rewrite of the historical verdict."""
    return (both_trade_floor(row) and combined_wins(row)
            and min(row[k]["net_total_return"] for k in ("metrics", "stress_metrics")) > 0)


def reasons(row, peers=None):
    final = peers is None
    result = []
    base = row["metrics"]
    if row["blockers"]:
        result.append("admission_blockers" if final else "admission_blockers:" + ",".join(row["blockers"]))
    if base["net_total_return"] <= 0:
        result.append("net_total_return" if final else "net_total_return_not_positive")
    if row["mean_daily_excess"] <= 0:
        result.append("mean_daily_excess" if final else "mean_daily_excess_not_positive")
    if not final:
        if row["p_holm_cumulative"] > .05:
            result.append(f"holm_p={row['p_holm_cumulative']}")
        if base["closed_trades"] < 20:
            result.append("closed_trades_lt_20")
    if base["max_drawdown"] < row["baseline_metrics"]["max_drawdown"] - 1e-12:
        result.append("drawdown" if final else "drawdown_worse_than_buy_hold")
    if row["stress_mean_daily_excess"] <= 0:
        result.append("stress_excess" if final else "stress_excess_not_positive")
    if final:
        if base["closed_trades"] < 20:
            result.append("closed_trades_lt_20")
    elif not any(other["candidate"]["family"] == row["candidate"]["family"]
                 and other["candidate"]["id"] != row["candidate"]["id"]
                 and other["metrics"]["net_total_return"] > 0 and other["mean_daily_excess"] > 0
                 for other in peers):
        result.append("same_family_other_variant_not_positive")
    return result


def verify_rows(plan, assets, armed, validation, prior_p):
    run_id = plan["run_id"]
    rows = validation["trials"]
    candidates = {c["id"]: c for c in plan["candidates"]}
    expected = {(asset, c) for asset in assets for c in candidates}
    require(bool(expected) and len(candidates) == len(plan["candidates"]) and len(rows) == len(expected),
            "目前試驗數或候選規則有誤")
    family = len(rows) + len(prior_p)
    cumulative = validation["cumulative_holm"]
    require(plan["cumulative_tests"] == {"prior_tests":len(prior_p), "declared_new_tests":len(rows),
                                         "family_size":family}
            and plan["statistics"]["family_size"] == cumulative["family_size"] == family
            and plan["statistics"]["prior_actual_search_trials"] == cumulative["prior_trial_count"] == len(prior_p)
            and cumulative["new_trial_count"] == len(rows) and cumulative["prior_raw_p"] == prior_p
            and integer(cumulative["new_data_rejected_p1_slots"]) == 0, "Holm 分母或原始 p 值清單不一致")
    adjusted = holm(prior_p + [row["p_raw"] for row in rows])
    require(cumulative["prior_holm_cumulative"] == adjusted[:len(prior_p)], "前輪 Holm 校正值錯誤")
    groups = {key: [] for key in assets}
    for row, corrected in zip(rows, adjusted[len(prior_p):], strict=True):
        key = row["asset_id"]
        candidate = row["candidate"]["id"]
        require((key,candidate) in expected, "重複或未預先登記的試驗")
        expected.remove((key,candidate))
        asset = assets[key]
        trial = f"{run_id}:{key}:{candidate}"
        require(row["trial_id"] == trial and row["market"] == asset["market"] and row["symbol"] == asset["symbol"]
                and canonical(row["candidate"]) == canonical(candidates[candidate])
                and row["windows"] == {name:asset[name] for name in ("development","validation")}
                and canonical(row["hashes"]) == canonical(armed) and row["data_rejected_before_performance"] is False
                and "failure" not in row, f"試驗身分、階段或雜湊有誤：{trial}")
        metrics(row["development_metrics"], asset["config"])
        check_evidence(row, asset, plan["statistics"]["bootstrap_replicates"])
        require(math.isclose(p_value(row["p_holm_cumulative"]), corrected, rel_tol=0, abs_tol=1e-15),
                f"Holm 校正不符：{trial}")
        groups[key].append(row)
    for asset_id, peers in groups.items():
        for row in peers:
            rejection = reasons(row, peers)
            require(row["eligible"] is (not rejection) and row["gate_reasons"] == rejection
                    and row["status"] == ("REJECTED" if rejection else "ELIGIBLE_VALIDATION"),
                    f"原驗證裁決錯誤：{row['trial_id']}")
            for key in ("baseline_metrics","stress_baseline_metrics"):
                require(row[key] == peers[0][key], f"同標的基準不一致：{asset_id}")
    selected = {}
    for market in MARKETS:
        ranked = [row for row in rows if row["market"] == market and row["eligible"]]
        ranked.sort(key=lambda row: (-row["mean_daily_excess"], row["asset_id"], row["candidate"]["id"]))
        selected[market] = ({key:ranked[0][key] for key in ("asset_id","candidate")} if ranked else None)
    require(canonical(selected) == canonical(validation["selected"]), "選取順序或市場不一致")
    return groups


def verify_ledgers(root, files, rows):
    require({"results/trials.jsonl","results/screening.csv"} <= files.keys(), "缺少逐筆帳本或篩選表")
    with (root/"results/trials.jsonl").open(encoding="utf-8-sig") as lines:
        for line, row in zip(lines, rows, strict=True):
            require(canonical(parse(line)) == canonical(row), "逐筆帳本與驗證輸出不符")
    with (root/"results/screening.csv").open(encoding="utf-8-sig", newline="") as handle:
        for line, row in zip(csv.DictReader(handle), rows, strict=True):
            require(all(line[k] == str(row[k]) for k in (
                        "asset_id","market","symbol","status","eligible","p_raw","p_holm_cumulative","mean_daily_excess"))
                    and line["candidate_id"] == row["candidate"]["id"]
                    and line["family"] == row["candidate"]["family"]
                    and line["gate_reasons"] == ";".join(row["gate_reasons"]), "篩選表與驗證輸出不符")


def verify_funding(funding, audit, groups):
    require(integer(funding["paths_checked"]) == 2 * len(groups)
            and audit["staged_funding_verified"] is True, "分批基準查核不足")
    if "benchmarks" in funding:
        pairs = {(entry["asset_id"],entry["scenario"]): entry["benchmark_funding_fraction"]
                 for entry in funding["benchmarks"]}
        require(len(pairs) == len(funding["benchmarks"]), "分批基準重複")
    else:
        require(funding["staged_funding_verified"] is True, "投入量未驗證")
        pairs = {(name,scenario): value for name, cases in funding["staged_funding_by_asset_and_scenario"].items()
                 for scenario, value in cases.items()}
    require(len(pairs) == 2 * len(groups), "分批基準缺少情境")
    for name, rows in groups.items():
        for scenario, key in (("base","baseline_metrics"), ("cost2x","stress_baseline_metrics")):
            ratio = rows[0][key]["benchmark_funding_fraction"]
            reported = audit["funding_by_asset_and_scenario"][name][scenario]
            require(all(math.isclose(number(v), ratio, abs_tol=1e-12, rel_tol=1e-12)
                        for v in (reported, pairs[name,scenario])), f"分批基準比例錯誤：{name}")


def final_entries(final, groups, assets, armed):
    """Recompute the historical verdict and veto unsupported prospective admission."""
    require(final["status"] == "completed" and final["holm_family_size"] == len(MARKETS)
            and set(final["markets"]) == set(MARKETS), "保留期市場資料不完整")
    rows = [final["markets"][market] for market in MARKETS]
    adjusted = holm([r["p_raw"] for r in rows])
    entries = []
    for market, row, corrected in zip(MARKETS, rows, adjusted, strict=True):
        choice = final["selected"][market]
        require(canonical(row["selected"]) == canonical(choice) and row["evaluated"] is (choice is not None)
                and math.isclose(p_value(row["p_holm"]), corrected, abs_tol=1e-15, rel_tol=0), "保留期選取或 Holm 錯誤")
        if choice is None:
            require(row["p_raw"] == 1 and row["verdict"] is None, "空市場不應有保留期判定")
            continue
        key = choice["asset_id"]
        require(key == row["asset_id"] and assets[key]["market"] == market, "保留期標的遭變更")
        check_evidence(row, assets[key], 3999)
        failed = reasons(row)
        require(row["gate_failures"] == failed and row["passed_point_gates"] is (not failed), "保留期條件回讀不符")
        verdict = "REJECTED"
        if not row["blockers"] and "closed_trades_lt_20" in failed:
            verdict = "INSUFFICIENT_EVIDENCE"
        elif not failed and corrected <= .05:
            verdict = "PAPER_CANDIDATE"
        require(row["verdict"] == verdict, "保留期判定有誤")
        if verdict == "PAPER_CANDIDATE":
            matches = [r for r in groups[key] if r["candidate"] == choice["candidate"] and r["eligible"]]
            require(len(matches) == 1 and prospective(matches[0]) and prospective(row),
                    "入籃證據未通過兩種成本的累計淨獲利、超越買進持有或完整交易次數檢查")
            entries.append({"market":market, "asset_id":key, "symbol":assets[key]["symbol"],
                            "candidate":choice["candidate"], "status":verdict, "data_sha256":armed["data_sha256"][key]})
    return entries


def verify_handoffs(root, read, files, verification, armed, assets, validation, groups):
    run_id, selected = validation["run_id"], validation["selected"]
    for phase in ("validation","final"):
        execution = read(f"execution-{phase}.json")
        require(execution["phase"] == phase and execution["timeout"] is False
                and integer(execution["exit_code"]) == 0 and number(execution["elapsed_seconds"]) >= 0
                and execution["command"][-3:] == ["batch_runner.py","--phase",phase]
                and execution[f"{phase}_sha256"] == files[f"results/{phase}.json"]
                and canonical(verification["execution"][phase]) == canonical(execution), f"執行完成證據有誤：{phase}")
    acceptance = read("results/validation-acceptance.json")
    require("independent_funding_audit_sha256" in acceptance, "舊版驗收缺少分批稽核雜湊，無法驗證")
    selection_sha = hashlib.sha256(canonical(selected).encode("utf-8")).hexdigest()
    val_sha, runtime = files["results/validation.json"], files["execution-validation.json"]
    val_audit = files["verification/validation-audit.json"]
    linked = {**armed,"validation_sha256":val_sha,"selected":selected,"selected_sha256":selection_sha}
    require(canonical({k:acceptance[k] for k in linked}) == canonical(linked)
            and acceptance["independent_validation_audit_sha256"] == val_audit
            and acceptance["independent_funding_audit_sha256"] == files["verification/funding-audit.json"],
            "驗收未綁定原始驗證與兩份獨立複核")
    for label in ("prearm","validation","funding"):
        name = f"verification/{label}-audit.json"
        evidence = read(name)
        require(verification["audits"][name] == files[name] and evidence["run_id"] == run_id
                and evidence["status"] == "PASS", f"複核證據不符：{label}")
        if label == "prearm":
            pins = evidence["source_hashes"]
            expected = (set(SOURCES.values()) - {"run-plan.json","prior-trials.json"}) | {"design.json"}
            require(set(pins) == expected and all(files[k] == v for k,v in pins.items()), "預審檔案已變動")
        else:
            require(evidence["phase"] == "validation" and evidence["validation_sha256"] == val_sha,
                    f"複核資料對錯批次：{label}")
    audit, funding = read("verification/validation-audit.json"), read("verification/funding-audit.json")
    require(audit["runtime_sha256"] == runtime and canonical(audit["selected"]) == canonical(selected)
            and audit["new_trials"] == len(validation["trials"])
            and audit["prior_trials_exact"] == validation["cumulative_holm"]["prior_trial_count"]
            and audit["holm_tests"] == validation["cumulative_holm"]["family_size"], "驗證複核與正式結果不一致")
    if "benchmarks" not in funding:
        require(funding["runtime_sha256"] == runtime and funding["validation_audit_sha256"] == val_audit,
                "分批複核沒有連到正確驗證")
    verify_funding(funding, audit, groups)
    final = read("results/final.json")
    accept_sha = files["results/validation-acceptance.json"]
    provenance = {**linked,"validation_acceptance_sha256":accept_sha}
    require(final["phase"] == "final" and final["run_id"] == run_id and canonical(final["hashes"]) == canonical(armed)
            and canonical(final["selected"]) == canonical(selected)
            and canonical(final["provenance"]) == canonical(provenance), "保留期證據未對應原驗收")
    links = {"armed_sha256":files["armed.json"],"plan_sha256":files["run-plan.json"],
             "validation_sha256":val_sha,"validation_acceptance_sha256":accept_sha,
             "validation_audit_sha256":val_audit,"validation_execution_sha256":runtime,
             "final_sha256":files["results/final.json"],"final_execution_sha256":files["execution-final.json"],
             "selected_sha256":selection_sha}
    if any(selected.values()):
        claim = read("results/final-consumed.json")
        review = read("verification/final-audit.json")
        links.update(final_claim_sha256=files["results/final-consumed.json"],
                     final_audit_sha256=files["verification/final-audit.json"])
        require(claim["status"] == "started" and canonical(claim["provenance"]) == canonical(provenance)
                and all(q["phase"] == "final" and q["run_id"] == run_id for q in (claim, review))
                and review["status"] == "PASS" and review["staged_funding_verified"] is True
                and review["runtime_sha256"] == links["final_execution_sha256"]
                and review["claim_sha256"] == links["final_claim_sha256"] and review["final_sha256"] == links["final_sha256"],
                "保留期缺少獨立／單次測試證據")
        entries = final_entries(final, groups, assets, armed)
        reason = "FINAL_ADMISSION_PASSED" if entries else "NO_HOLDOUT_QUALIFIERS"
    else:
        claim = root/"results/final-consumed.json"
        require(not claim.exists() and not claim.is_symlink() and final["status"] == "final_holdout_not_evaluated"
                and final["markets"] == {} and canonical(final["zero_final_computation"]) == canonical(
                    {"dataset_loads":0, "backtests_run":0, "holdout_tested":False}),
                "空選取與保留期使用紀錄不符")
        entries, reason = [], "NO_VALIDATION_QUALIFIERS"
    basket = read("results/paper-basket.json")
    expected = {"schema_version":1, "run_id":run_id, "scope":"paper_research", "live_execution":False, "orders":0,
                "status":"ADMITTED" if entries else "EMPTY", "reason":reason, "entries":entries, "provenance":links}
    require(canonical(basket) == canonical(expected)
            and verification["basket_sha256"] == files["results/paper-basket.json"], "紙上籃、交易權限或入籃數錯誤")
    return basket


def summarize(rows, basket, assets, prior_count, file_count, selected):
    comparisons, winners, disagreements = [], [], []
    matched = 0
    for row in rows:
        daily = [row["mean_daily_excess"], row["stress_mean_daily_excess"]]
        cumulative = [row[prefix+"metrics"]["net_total_return"] - row[prefix+"baseline_metrics"]["net_total_return"]
                      for prefix in ("", "stress_")]
        detail = {"asset_id":row["asset_id"], "candidate":row["candidate"]["id"],
                  "market":row["market"], "currency":row["metrics"]["currency"],
                  "base_net_return":row["metrics"]["net_total_return"],
                  "base_buy_hold":row["baseline_metrics"]["net_total_return"],
                  "stress_net_return":row["stress_metrics"]["net_total_return"],
                  "stress_buy_hold":row["stress_baseline_metrics"]["net_total_return"],
                  "base_daily_excess":daily[0], "stress_daily_excess":daily[1],
                  "base_cumulative_excess":cumulative[0], "stress_cumulative_excess":cumulative[1],
                  "base_closed_trades":row["metrics"]["closed_trades"],
                  "stress_closed_trades":row["stress_metrics"]["closed_trades"],
                  "p_raw":row["p_raw"], "p_holm":row["p_holm_cumulative"],
                  "blockers":row["blockers"], "original_status":row["status"],
                  "gate_reasons":row["gate_reasons"],
                  "eligible_with_extra_checks":row["eligible"] and prospective(row)}
        comparisons.append(detail)
        if min(daily) > 0:
            winners.append(detail)
        if any((a > 0) != (b > 0) for a,b in zip(daily, cumulative)):
            disagreements.append(detail)
        matched += min(cumulative) > 0
    counts = {
        "assets":len(assets), "trials":len(rows), "prior_trials":prior_count, "holm_family":prior_count + len(rows),
        "trade_floor_both":sum(both_trade_floor(row) for row in rows),
        "net_positive_base":sum(row["metrics"]["net_total_return"] > 0 for row in rows),
        "net_positive_stress":sum(row["stress_metrics"]["net_total_return"] > 0 for row in rows),
        "daily_wins_both":len(winners), "cumulative_wins_both":matched,
        "blocked_by_data":sum(bool(row["blockers"]) for row in rows),
        "validated":sum(row["eligible"] for row in rows), "admitted":len(basket["entries"]),
        "prospective_pass":sum(row["eligible"] and prospective(row) for row in rows),
    }
    return {
        "status":"VERIFIED", "run_id":basket["run_id"], "counts":counts, "orders":basket["orders"],
        "basket_status":basket["status"], "holdout_tested":any(selected.values()),
        "min_holm":min(row["p_holm_cumulative"] for row in rows),
        "comparisons":comparisons, "daily_winners":winners,
        "daily_compound_disagreements":disagreements, "evidence_files":file_count,
        "gate_counts":dict(Counter(reason.split(":")[0].split("=")[0] for row in rows for reason in row["gate_reasons"])),
    }


def review_run(directory, manifest_sha256=None):
    root = Path(directory).resolve(strict=True)
    require(root.is_dir(), "請指定完整研究批次的目錄")
    require((root/"results/paper-basket.json").is_file() and (root/"verification/funding-audit.json").is_file(),
            "缺少分批基準稽核或紙上籃，舊格式與未完成批次無法驗證")
    verification = load(resolve_file(root,"verification.json"))
    require(verification["status"].startswith("PASS_"), "原始驗收未通過")
    files = verify_manifest(root, verification, manifest_sha256)

    def read(relative):
        require(relative in files, f"正式清單漏列：{relative}")
        return load(root/relative)

    plan,armed,assets = verify_plan(root,read,files,verification)
    prior = verify_prior(root,read("prior-trials.json"),plan)
    validation = read("results/validation.json")
    require(validation["run_id"] == plan["run_id"] and validation["status"] == "completed"
            and validation["phase"] == "validation" and canonical(validation["hashes"]) == canonical(armed),
            "驗證批次未完成或錯置")
    groups = verify_rows(plan,assets,armed,validation,prior)
    verify_ledgers(root,files,validation["trials"])
    basket = verify_handoffs(root,read,files,verification,armed,assets,validation,groups)
    report = summarize(validation["trials"],basket,assets,len(prior),len(files),validation["selected"])
    summary = read("results/summary.json")
    counts = report["counts"]
    require(canonical(verification.get("summary", verification.get("results"))) == canonical(summary)
            and integer(summary["assets"]) == counts["assets"]
            and integer(summary.get("variants", summary.get("strategies"))) == counts["trials"]
            and integer(summary.get("cost_scenarios", summary.get("cost_cases"))) == 2 * counts["trials"]
            and integer(summary["validated"]) == counts["validated"]
            and integer(summary["admitted"]) == counts["admitted"]
            and integer(summary["orders"]) == integer(summary.get("account_calls", summary.get("private_account_calls"))) == 0,
            "摘要與獨立核對結果衝突")
    for keys, count in (
        (("positive_net", "positive_base_net", "positive_net_return"), "net_positive_base"),
        (("positive_both_daily_excess", "positive_mean_excess_both", "positive_both", "positive_both_excess"),
         "daily_wins_both"),
        (("prior_count", "old_raw_trials", "prior_test_count", "prior_raw_tests"), "prior_trials"),
        (("holm_family", "adjusted_family", "holm_tests"), "holm_family"),
    ):
        fields = [summary[k] for k in keys if k in summary]
        require(fields and all(integer(value) == counts[count] for value in fields), f"摘要計數不符：{count}")
    return report


def human(report):
    count = report["counts"]
    lines = [
        f"已核對 {report['run_id']} 的研究紀錄。紙上籃 {count['admitted']} 筆，實際下單紀錄 0 筆。",
        f"本輪 {count['assets']} 檔、{count['trials']} 個變體，連同前輪 {count['prior_trials']} 筆共校正 {count['holm_family']} 筆。",
        f"基本與雙倍成本均達 20 次完整交易的有 {count['trade_floor_both']} 個。",
        f"兩種成本都超過買進持有，按平均日淨報酬有 {count['daily_wins_both']} 個，按累計淨報酬有 {count['cumulative_wins_both']} 個。",
        f"有資料或執行限制的有 {count['blocked_by_data']} 個，最低校正 p 值 {report['min_holm']:.6g}。",
        f"原驗證合格 {count['validated']} 個，另加兩種成本的累計報酬與次數檢查後有 {count['prospective_pass']} 個。"
        + ("已使用保留期。" if report["holdout_tested"] else "保留期未測試。"),
    ]
    differences = report["daily_compound_disagreements"]
    if differences:
        lines.append(f"兩種指標判斷不同的有 {len(differences)} 個。下列為相對同標的買進持有的差額，單位是百分點。")
        for row in differences:
            for label, prefix in (("基本成本", "base"), ("雙倍成本", "stress")):
                daily = row[f"{prefix}_daily_excess"]
                cumulative = row[f"{prefix}_cumulative_excess"]
                if (daily > 0) != (cumulative > 0):
                    lines.append(f"  {row['asset_id']} / {row['candidate']}（{label}）"
                                 f"日均 {daily*100:+.5f}，累計 {cumulative*100:+.2f}。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="離線核對分批買進持有研究批次，只讀取既有檔案。")
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--manifest-sha256", help="選用外部可信的正式清單 SHA-256")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = review_run(args.run_directory,args.manifest_sha256)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError, csv.Error) as exc:
        result = {"status":"BLOCKED", "error":f"無法確認研究證據。{exc}"}
    if hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    else:
        print(result["error"] if "error" in result else human(result))
    return 0 if result["status"] == "VERIFIED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
