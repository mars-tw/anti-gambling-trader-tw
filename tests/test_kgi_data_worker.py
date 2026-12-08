"""KGI contracts exercised with synthetic SDK rows and no broker connection."""

from datetime import datetime, timezone
from hashlib import sha256
import csv
from io import StringIO
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import threading
import time

import pytest

from core.data_api.kgi_worker import DAILY_TABLE, _stage_sdk, handle_request
from core.data_api.context import KGI_QUERY_STAGE_FILE
from core.data_api.manager import DataManager
from core.data_api.models import validate_query
from core.data_api.normalization import normalize_closed_dataset
from core.data_api.shioaji import KGIDataClient
from core.data_api.transport import DataAPIError
from core.scaffold.generator import ScaffoldOptions, write_project
from core.scaffold.templates import data_feed_py

PERSON = "fixture-person"
PASSWORD = "fixture-secret-012345"
ACCOUNT = "1265432"
BRANCH = "9280"
REF_KEY = "42" * 32
CAPTURED = int(datetime(2026, 6, 10, tzinfo=timezone.utc).timestamp() * 1000)
START = int(datetime(2026, 6, 7, 16, tzinfo=timezone.utc).timestamp() * 1000)
END = int(datetime(2026, 6, 9, 15, 59, tzinfo=timezone.utc).timestamp() * 1000)


class Frame(list):
    def to_dict(self, *, orient):
        assert orient == "records"
        return list(self)


def report_row(date="20260608", pnl="200", *, symbol="0050", currency="TWD"):
    return dict(Symbol=symbol, CURRENCY=currency, TradeDate=date, ordClass="W", BS="W",
                QTY="3000", PRICE="0", COST="100000", FEE="120", TAX="80",
                NETPL=pnl, SFPNL="999", NETAMT="100200",
                Account=ACCOUNT, person_id=PERSON, password=PASSWORD)


class Broker:
    def __init__(self):
        self.calls = []
        self.accounts = [{"account": ACCOUNT, "broker_id": BRANCH, "account_flag": "證券"}]
        self.Account = self
        self.Data = self
        self.realized = Frame([report_row(), report_row("20260609", "-100", currency="USD")])
        self.statement = Frame([report_row(pnl="180"), report_row("2026/06/09", "-100", currency="USD")])
        self.account_readback = self.accounts[0]

    def login(self, person_id, password, *, simulation):
        assert (person_id, password, simulation) == (PERSON, PASSWORD, False)
        self.calls.append("login")
        return self

    def show_account(self):
        return self.accounts

    def set_Account(self, account):
        self.calls.append(("set", account))

    def login_info(self):
        return {"證券": self.account_readback}

    def RealizePL(self, mode, start, end):
        self.calls.append(("realized", mode, start, end))
        return self.realized

    def BalanceStatement(self, mode, start, end):
        self.calls.append(("statement", mode, start, end))
        return self.statement

    def InventorySum(self, unit):
        self.calls.append(("inventory", unit))
        return Frame([dict(Symbol="0050", CURRENCY="TWD", NETQTY0="1000", NETQTY9="75",
                           Account=ACCOUNT, BrokerID=BRANCH)])

    def ExecReport(self):
        self.calls.append("executions")
        return Frame([dict(TradeDate="20260608", ReportTimeN="091103123456", StockID="0050", Side="B",
                           MarketNoN="00001238", OrderNo="V123", OrdLot="4",
                            Price="37.1", DealQty="19", Account=ACCOUNT, BrokerId=BRANCH)])

    def get(self, table, symbol):
        self.calls.append(("data", table, symbol))
        return Frame([{"日期": day, "股票代號": "0050", "開盤價": "35", "最高價": "38",
                       "最低價": "34", "收盤價": "37", "成交量": "101.35"}
                      for day in ("2026-06-08", "2026-06-09", "2026-06-10")])

    def logout(self):
        self.calls.append("logout")


def request(kind="fills", **query):
    base = {"market": "stock"}
    if kind in {"fills", "candles"}:
        base.update(start_ms=START, end_ms=END, limit=500)
    return {
        "protocol": "agt-data-worker-v1", "action": "fetch", "kind": kind,
        "captured_at_ms": CAPTURED,
        "request_capabilities": {"read_only": True, "allow_orders": False},
        "credentials": {"api_key": PERSON, "api_secret": PASSWORD},
        "account_ref_key": REF_KEY,
        "query": {**base, **query},
    }


def test_kgi_report_retains_currency_and_broker_grain_with_reconciliation():
    sdk = Broker()
    stages = []
    response = handle_request(request(), sdk_module=sdk, report_stage=stages.append)
    assert response["ok"] is True
    dataset = response["result"]
    assert dataset["kind"] == "realizations" and dataset["symbol"] == ""
    assert dataset["rows"][0]["pnl"] == "200"  # No fee subtraction.
    assert dataset["rows"][0]["cost"] == "100000"
    assert dataset["rows"][0]["row_grain"] == "day_trade_summary"
    assert dataset["rows"][0]["symbol"] == "0050"
    assert dataset["summary"]["daily_pnl"] == [
        {"date": "2026-06-08", "currency": "TWD", "pnl": "200", "cumulative_pnl": "200"},
        {"date": "2026-06-09", "currency": "USD", "pnl": "-100", "cumulative_pnl": "-100"},
    ]
    check = dataset["summary"]["reconciliation"]
    assert check["status"] == "differences_found"
    assert check["differences"][0]["difference"] == "20"
    assert not dataset["coverage"]["complete"]
    analytic = normalize_closed_dataset(dataset, pnl_basis="net", total_costs_confirmed=True)
    assert analytic["reason"] == "historical_close_pairing_unverified" and not analytic["available"]
    assert sdk.calls == ["login", ("set", ACCOUNT), ("realized", "D", "20260608", "20260609"),
                         ("statement", "D", "20260608", "20260609"), "logout"]
    assert stages == ["signing_in", "discovering_accounts", "selecting_account",
                      "reading_realizations", "reading_statement"]
    for sensitive in (PERSON, PASSWORD, ACCOUNT):
        assert sensitive not in json.dumps(dataset)


def test_kgi_empty_failure_and_partial_results_differ():
    sdk = Broker()
    sdk.realized = Frame()
    sdk.statement = Frame()
    assert handle_request(request(), sdk_module=sdk)["result"]["summary"]["reconciliation"]["status"] == "no_realizations"
    sdk.statement = Frame([report_row(pnl="0"), report_row("20260609", pnl="180")])
    check = handle_request(request(), sdk_module=sdk)["result"]["summary"]["reconciliation"]
    assert check["status"] == "no_realizations"
    assert check["statement_row_count"] == 2
    assert check["differences"] == []
    assert check["unmatched_groups"] == [
        {"date": "2026-06-08", "symbol": "0050", "currency": "TWD", "pnl": None, "statement_pnl": "0"},
        {"date": "2026-06-09", "symbol": "0050", "currency": "TWD", "pnl": None, "statement_pnl": "180"},
    ]
    sdk.realized = None
    assert handle_request(request(), sdk_module=sdk)["error"]["code"] == "kgi_query_failed"
    sdk.realized = Frame([report_row(), report_row("20260609")])
    out = handle_request(request(limit=1), sdk_module=sdk)["result"]
    assert out["coverage"]["truncated"]
    assert out["summary"]["reconciliation"]["status"] == "partial_realizations"


def test_kgi_report_counts_inclusive_taipei_dates_before_opening_a_job():
    day_ms = 86_400_000
    end = START + 31 * day_ms
    query = {"market": "stock", "start_ms": START, "end_ms": end - 1}
    assert validate_query("kgi", "fills", query)["end_ms"] == end - 1
    manager = DataManager()
    try:
        with pytest.raises(DataAPIError) as exc:
            manager.start("kgi", "fills", {**query, "end_ms": end})
        assert exc.value.code == "kgi_report_range"
        assert exc.value.status == 400
    finally:
        manager.close()


def test_kgi_multi_account_requires_choice_and_checks_exact_account_readback():
    sdk = Broker()
    sdk.accounts.append({"account": "7612345", "broker_id": "9200", "account_flag": "證券"})
    choose = handle_request(request(), sdk_module=sdk)["result"]
    assert choose["coverage"]["reasons"] == ["account_selection_required"]
    assert sdk.calls == ["login", "logout"]
    ref = choose["summary"]["accounts"][1]["ref"]
    wrong = handle_request(request(account_ref=ref), sdk_module=sdk)
    assert wrong["error"]["code"] == "auth"
    assert not any(isinstance(call, tuple) and call[0] == "realized" for call in sdk.calls)
    sdk.account_readback = sdk.accounts[1]
    assert handle_request(request(account_ref=ref), sdk_module=sdk)["ok"]
    assert ("set", "7612345") in sdk.calls


def test_same_tail_account_choices_use_branch_without_exposing_more_digits():
    sdk = Broker()
    other_number = "7615432"
    other = {"account": other_number, "broker_id": "9200", "account_flag": "證券"}
    sdk.accounts.append(other)
    choice = handle_request(request(), sdk_module=sdk)["result"]
    accounts = choice["summary"]["accounts"]
    assert [account["label"] for account in accounts] == [
        "證券 ••••5432 · 分公司 9280", "證券 ••••5432 · 分公司 9200",
    ]
    sdk.account_readback = other
    selected = handle_request(request(account_ref=accounts[1]["ref"]), sdk_module=sdk)["result"]
    assert selected["summary"]["selected_account"] == accounts[1]["label"]
    assert all(number not in json.dumps(selected) for number in (ACCOUNT, other_number))

    other["broker_id"] = BRANCH
    sdk.calls.clear()
    blocked = handle_request(request(), sdk_module=sdk)
    assert blocked["error"]["code"] == "kgi_account_labels_ambiguous"
    assert sdk.calls == ["login", "logout"]


@pytest.mark.parametrize(("kind", "query"), [
    ("account", {"market": "futures"}),
    ("candles", {"symbol": "0050", "interval": "5m"}),
    ("executions", {"start_ms": START}),
    ("fills", {"url": "https://example.invalid"}),
    ("place_order", {}),
])
def test_kgi_rejects_unadvertised_queries_before_login(kind, query):
    sdk = Broker()
    bad = request(kind, **query)
    with pytest.raises(ValueError):
        validate_query("kgi", kind, bad["query"])
    assert not handle_request(bad, sdk_module=sdk)["ok"]
    assert not sdk.calls


def test_kgi_other_supported_paths_keep_source_units():
    sdk = Broker()
    positions = handle_request(request("account"), sdk_module=sdk)["result"]["rows"]
    assert positions == [{"symbol": "0050", "currency": "TWD", "unit": "share",
                          "cash_shares": "1000", "odd_lot_shares": "75"}]
    fills = handle_request(request("executions"), sdk_module=sdk)["result"]["rows"]
    assert fills[0]["execution_id"] == "00001238"
    assert fills[0]["reported_quantity"] == "19"
    assert "quantity" not in fills[0]
    daily = handle_request(request("candles", symbol="0050", interval="1d"), sdk_module=sdk)["result"]
    assert [row["date"] for row in daily["rows"]] == ["2026-06-08", "2026-06-09"]
    assert daily["summary"]["price_basis"] == "adjusted"
    assert daily["rows"][0]["volume"] == "101.35"
    assert ("data", DAILY_TABLE, "0050") in sdk.calls


def _popen_factory(sdk, commands):
    def factory(command, **kwargs):
        commands.append(command)
        assert PERSON not in str(command) and PASSWORD not in str(command)
        assert all(PASSWORD not in text for text in kwargs["env"].values())
        class Worker:
            frame = None

            def communicate(self, *, input=None, timeout=None):
                if input is not None:
                    path = Path(kwargs["cwd"]) / KGI_QUERY_STAGE_FILE
                    self.frame = handle_request(json.loads(input), sdk_module=sdk,
                                                report_stage=lambda value: path.write_text(value, encoding="ascii"))
                    raise subprocess.TimeoutExpired(command, timeout)
                return json.dumps(self.frame).encode(), b""
        return Worker()
    return factory


def _finish_job(manager, job):
    deadline = time.monotonic() + 8
    state = manager.status(job["job_id"])
    while state["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        state = manager.status(job["job_id"])
    return state


@pytest.mark.parametrize(("kind", "method", "branch_field"), [
    ("account", "InventorySum", "BrokerID"),
    ("executions", "ExecReport", "BrokerId"),
])
def test_report_requires_account_and_branch_attribution(kind, method, branch_field):
    sdk = Broker()
    original = getattr(sdk, method)("B") if kind == "account" else getattr(sdk, method)()
    # DataFrame values may be padded text or integer identifiers.
    original[0]["Account"] = f" {ACCOUNT} "
    original[0][branch_field] = int(BRANCH)
    setattr(sdk, method, lambda *args: original)
    accepted = handle_request(request(kind), sdk_module=sdk)
    assert accepted["ok"] is True
    assert len(accepted["result"]["rows"]) == 1
    original.append({**original[0], "Account": "2468135"})
    assert handle_request(request(kind), sdk_module=sdk)["error"]["code"] == "kgi_account_attribution"
    original.pop()
    original[0][branch_field] = "9999"
    assert handle_request(request(kind), sdk_module=sdk)["error"]["code"] == "kgi_account_attribution"
    original[0].pop(branch_field)
    assert handle_request(request(kind), sdk_module=sdk)["error"]["code"] == "kgi_account_attribution"


def test_account_references_stay_in_the_session_and_out_of_exports():
    sdk = Broker()
    sdk.accounts.append({"account": "2465432", "broker_id": "9200", "account_flag": "證券"})

    def factory(provider, *, transport, credentials):
        return KGIDataClient(credentials=credentials, popen_factory=_popen_factory(sdk, []))

    managers = [DataManager(client_factory=factory), DataManager(client_factory=factory)]
    refs = []
    try:
        for manager in managers:
            manager.configure_credentials("kgi", api_key=PERSON, api_secret=PASSWORD)
            query = request()["query"]
            selection = _finish_job(manager, manager.start("kgi", "fills", query))
            assert selection["status"] == "completed"
            accounts = selection["result"]["summary"]["accounts"]
            ref = accounts[0]["ref"]
            refs.append(ref)
            for export_format in ("json", "csv"):
                _, _, exported = manager.export(selection["job_id"], export_format)
                assert all(account["ref"].encode() not in exported for account in accounts)
            chosen = _finish_job(manager, manager.start("kgi", "fills", {**query, "account_ref": ref}))
            assert chosen["status"] == "completed"
            assert chosen["result"]["summary"]["accounts"][0]["ref"] == ref
            for export_format in ("json", "csv"):
                _, _, exported = manager.export(chosen["job_id"], export_format)
                assert accounts[0]["label"].encode() in exported
                assert accounts[1]["label"].encode() not in exported
                assert all(account["ref"].encode() not in exported for account in accounts)
        assert refs[0] != refs[1]
    finally:
        for manager in managers:
            manager.close()


def test_cancelled_kgi_read_preserves_cleanup_failure():
    entered = threading.Event()

    class Reader:
        def fetch(self, kind, query, context):
            entered.set()
            assert context.cancel_event.wait(3)
            raise DataAPIError("worker_cleanup_failed")

    manager = DataManager(client_factory=lambda *args, **kwargs: Reader())
    try:
        manager.configure_credentials("kgi", api_key=PERSON, api_secret=PASSWORD)
        job = manager.start("kgi", "fills", request()["query"])
        assert entered.wait(3)
        manager.cancel(job["job_id"])
        state = _finish_job(manager, job)
        assert state["status"] == "failed"
        assert state["error"]["code"] == "worker_cleanup_failed"
        assert "result" not in state
    finally:
        manager.close()


def test_kgi_through_manager_owned_client_and_exports():
    sdk = Broker()
    commands = []

    def factory(provider, *, transport, credentials):
        assert provider == "kgi" and transport is None
        return KGIDataClient(credentials=credentials, popen_factory=_popen_factory(sdk, commands))

    manager = DataManager(client_factory=factory)
    try:
        with pytest.raises(DataAPIError):
            manager.configure_credentials("kgi", api_key=PERSON, api_secret=PASSWORD, remember=True)
        manager.configure_credentials("kgi", api_key=PERSON, api_secret=PASSWORD)
        job = manager.start("kgi", "fills", request()["query"])
        state = _finish_job(manager, job)
        assert state["status"] == "completed", state
        assert state["progress"]["stage"] == "reading_statement"
        assert state["authentication_verified"] is True
        assert commands[0][-1] == "core.data_api.kgi_worker"
        _, _, csv = manager.export(job["job_id"], "csv")
        assert b"reconciliation_status" in csv and b"differences_found" in csv
        _, _, body = manager.export(job["job_id"], "json")
        assert json.loads(body)["summary"]["daily_pnl"][0]["pnl"] == "200"
        assert PASSWORD.encode() not in body + csv
        assert manager.analyze(job["job_id"])["reason"] == "historical_close_pairing_unverified"
    finally:
        manager.close()


def test_kgi_worker_entry_sends_safe_protocol_frame_without_login():
    result = subprocess.run(
        [sys.executable, "-m", "core.data_api.kgi_worker", "--sdk-info"],
        capture_output=True, timeout=15, check=False,
    )
    frame = json.loads(result.stdout)
    assert frame["protocol"] == "agt-data-worker-v1"
    if frame["ok"]:
        assert frame["result"]["login_performed"] is False
    else:
        assert frame["error"]["code"] == "sdk_unavailable"


def test_exported_kgi_candles_replay_in_generated_project(tmp_path):
    sdk = Broker()

    def factory(provider, *, transport, credentials):
        assert provider == "kgi" and transport is None
        return KGIDataClient(credentials=credentials, popen_factory=_popen_factory(sdk, []))

    manager = DataManager(client_factory=factory)
    try:
        manager.configure_credentials("kgi", api_key=PERSON, api_secret=PASSWORD)
        query = request("candles", symbol="0050", interval="1d")["query"]
        job = manager.start("kgi", "candles", query)
        state = _finish_job(manager, job)
        assert state["status"] == "completed", state
        _, _, export = manager.export(job["job_id"], "json")
        _, _, candles_csv = manager.export(job["job_id"], "csv")
        exported_rows = list(csv.DictReader(StringIO(candles_csv.decode("utf-8-sig"))))
        assert exported_rows
        assert {(row["symbol"], row["price_basis"], row["volume_basis"]) for row in exported_rows} == {
            ("0050", "adjusted", "broker_reported"),
        }
    finally:
        manager.close()

    first = tmp_path / "kgi-0050.json"
    first.write_bytes(export)
    dataset = json.loads(export)
    dataset["symbol"] = "006208"
    second = tmp_path / "kgi-006208.json"
    second.write_text(json.dumps(dataset), encoding="utf-8")
    project = write_project(ScaffoldOptions(project_name="kgi_replay", broker="kgi",
                                            market="tw_stock", symbols=["0050", "006208"]), tmp_path)
    args = [sys.executable, "main.py", "--kgi-history", str(first), "--kgi-history", str(second)]
    result = subprocess.run([*args, "--kgi-history", str(first)], cwd=project,
                            capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
    assert "2026-06-08 至 2026-06-09" in result.stdout
    assert "每檔 2 根" in result.stdout
    assert "paper 模式" in result.stdout
    assert sha256(export).hexdigest() in result.stdout
    assert "SuperPy 還原日 K 紙上回放" in (project / "chart.html").read_text(encoding="utf-8")

    dataset["rows"].pop()
    second.write_text(json.dumps(dataset), encoding="utf-8")
    result = subprocess.run(args, cwd=project, capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode != 0
    assert "交易日序列不同" in result.stderr

    dataset = json.loads(export)
    dataset["rows"][0]["close"] = "36"
    overlap = tmp_path / "kgi-conflict.json"
    overlap.write_text(json.dumps(dataset), encoding="utf-8")
    result = subprocess.run([*args, "--kgi-history", str(overlap)], cwd=project,
                            capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode != 0
    assert "同日但價量不同" in result.stderr


def test_replay_requires_usable_coverage_and_consistent_capture_day(tmp_path):
    query = request("candles", symbol="0050", interval="1d")
    dataset = handle_request(query, sdk_module=Broker())["result"]
    loader = {}
    exec(compile(data_feed_py(ScaffoldOptions()), "generated/data_feed.py", "exec"), loader)
    load = loader["load_kgi_histories"]
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_text(json.dumps(dataset), encoding="utf-8")
    for key, value in (("truncated", True), ("rejected_rows", 1)):
        flagged = {**dataset, "coverage": {**dataset["coverage"], key: value}}
        second.write_text(json.dumps(flagged), encoding="utf-8")
        with pytest.raises(ValueError, match="已知截斷或拒收"):
            load([second], ["0050"])

    later = {**dataset, "captured_at": "2026-06-11T00:00:00Z", "rows": dataset["rows"][1:]}
    first.write_text(json.dumps({**dataset, "rows": dataset["rows"][:1]}), encoding="utf-8")
    second.write_text(json.dumps(later), encoding="utf-8")
    with pytest.raises(ValueError, match="不同台北日期"):
        load([first, second], ["0050"])


def test_kgi_worker_stages_only_installed_distribution_files(tmp_path):
    installed = tmp_path / "installed"
    package = installed / "kgisuperpy"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("# SDK fixture", encoding="utf-8")
    (package / "existing-private.log").write_text("old fixture", encoding="utf-8")

    class Distribution:
        files = [PurePosixPath("kgisuperpy/__init__.py")]

        @staticmethod
        def locate_file(file):
            return installed / file

    stage = tmp_path / "worker-sdk"
    _stage_sdk(Distribution(), stage)
    assert (stage / "kgisuperpy" / "__init__.py").read_text(encoding="utf-8") == "# SDK fixture"
    assert sorted(path.name for path in (stage / "kgisuperpy").iterdir()) == ["__init__.py"]
