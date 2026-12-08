"""One bounded, read-only KGI SuperPy query in the owned SDK worker."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import partial
import hashlib
import hmac
import importlib
from importlib import metadata
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from core.data_api.context import KGI_QUERY_STAGE_FILE
from core.data_api.models import MAX_RETURNED_ROWS, normalize_decimal, validate_query
from core.data_api.providers import _coverage, _dataset
from core.data_api.shioaji_worker import (
    _WorkerFailure, _error, _ok, _select_account, _validate_request_envelope, main as worker_main,
)

SDK_VERSION = "2.1.4"
DAILY_TABLE = "還原日K價量資料(個股、ETF、大盤)-單檔股票多個區間"
_TAIPEI = timezone(timedelta(hours=8))
_IDENTIFIER = re.compile(r"[A-Za-z0-9]{1,24}", re.ASCII)
_ACCOUNT_REF_KEY = re.compile(r"[0-9a-f]{64}", re.ASCII)
_CURRENCY = re.compile(r"[A-Z]{3}", re.ASCII)
_MONEY_FIELDS = {
    "PRICE": "price", "COST": "cost", "SFCOST": "custom_cost",
    "FEE": "fee", "TAX": "tax", "DBDLFEE": "shortselling_fee",
    "INSUFEE": "other_fee", "BONDINT": "bond_interest",
    "CRDBINT": "interest", "NETAMT": "settlement_amount", "SFPNL": "custom_pnl",
}
_POSITION_FIELDS = {
    "NETQTY0": "cash_shares", "NETQTY9": "odd_lot_shares",
    "NETQTY3": "margin_shares", "NETQTY4": "short_shares",
    "NETQTY5": "lending_shares", "ASSET": "reported_position_value",
    "NETPL": "reported_position_pnl",
}


def sdk_info() -> dict[str, Any]:
    try:
        version = metadata.version("kgisuperpy")
    except metadata.PackageNotFoundError:
        raise _WorkerFailure("sdk_unavailable") from None
    if version != SDK_VERSION:
        raise _WorkerFailure("sdk_unavailable")
    return {"sdk": "kgi", "version": version, "login_performed": False, "read_only": True}


def _stage_sdk(distribution: Any, destination: Path) -> None:
    """Copy the distribution's package files into this worker's private cwd."""
    files = [
        file for file in (distribution.files or ())
        if file.parts[:1] == ("kgisuperpy",) and ".." not in file.parts
        and file.suffix != ".pyc"
    ]
    if not any(file.parts == ("kgisuperpy", "__init__.py") for file in files):
        raise _WorkerFailure("sdk_unavailable")
    package_root = Path(distribution.locate_file("kgisuperpy")).resolve(strict=True)
    destination.mkdir()
    for file in files:
        source = Path(distribution.locate_file(file)).resolve(strict=True)
        if not source.is_relative_to(package_root) or not source.is_file():
            raise _WorkerFailure("sdk_unavailable")
        target = destination.joinpath(*file.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def _load_sdk() -> Any:
    sdk_info()
    # In 2.1.4, some logs are relative to the SDK's own source file, so a
    # separate cwd alone would still modify the shared installed package.
    destination = Path.cwd() / "sdk"
    try:
        _stage_sdk(metadata.distribution("kgisuperpy"), destination)
        sys.path.insert(0, str(destination))
        return importlib.import_module("kgisuperpy")
    except (ImportError, OSError):
        raise _WorkerFailure("sdk_unavailable") from None


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value.strip()):
        raise ValueError("identifier")
    return value.strip()


def _currency(value: Any) -> str:
    if not isinstance(value, str) or not _CURRENCY.fullmatch(value.strip()):
        raise ValueError("currency")
    return value.strip()


def _day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if (isinstance(value, str) and len(value) == 8) or type(value) is int:
        return datetime.strptime(str(value), "%Y%m%d").date()
    if isinstance(value, str) and len(value) == 10:
        return date.fromisoformat(value.replace("/", "-"))
    raise ValueError("date")


def _local_day(epoch_ms: int) -> date:
    return datetime.fromtimestamp(epoch_ms / 1000, tz=_TAIPEI).date()


def _day_ms(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=_TAIPEI).timestamp() * 1000)


def _number(value: Any, *, signed: bool = True) -> str:
    text = normalize_decimal(value, allow_negative=signed)
    # Bound upstream decimal magnitude and precision before aggregation.
    integer, _, fraction = text.lstrip("-").partition(".")
    if len(integer) > 16 or len(fraction) > 8:
        raise ValueError("number")
    return text


def _optional_numbers(source: Mapping[str, Any], fields: Mapping[str, str]) -> dict[str, str]:
    result = {}
    for source_name, public_name in fields.items():
        if source_name in source:
            try:
                result[public_name] = _number(source[source_name])
            except ValueError:
                pass
    return result


def _records(frame: Any) -> list[Mapping[str, Any]]:
    if frame is None:
        raise _WorkerFailure("kgi_query_failed")
    to_dict = getattr(frame, "to_dict", None)
    if not callable(to_dict):
        raise ValueError("dataframe")
    if len(frame) > MAX_RETURNED_ROWS:
        raise _WorkerFailure("oversize")
    rows = to_dict(orient="records")
    if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
        raise ValueError("rows")
    return rows


def _accounts(api: Any, ref_key: bytes) -> tuple[list[dict[str, str]], dict[str, tuple[str, str]]]:
    show_account = getattr(api, "show_account", None)
    if not callable(show_account):
        raise _WorkerFailure("auth")
    rows = show_account()
    if not isinstance(rows, list) or len(rows) > 100:
        raise _WorkerFailure("auth")
    descriptors = []
    by_ref: dict[str, tuple[str, str]] = {}
    for row in rows:
        if not isinstance(row, Mapping) or row.get("account_flag") != "證券":
            continue
        number, broker = _identifier(row.get("account")), _identifier(row.get("broker_id"))
        identity = f"kgi-stock:{broker}:{number}".encode("utf-8")
        ref = "acct_" + hmac.digest(ref_key, identity, hashlib.sha256).hex()[:24]
        if ref in by_ref:
            continue
        by_ref[ref] = (number, broker)
        tail = number[-4:] if len(number) > 4 else ""
        descriptors.append({"ref": ref, "label": f"證券 ••••{tail}", "market": "stock"})
    counts = Counter(account["label"] for account in descriptors)
    for account in descriptors:
        if counts[account["label"]] > 1:
            account["label"] += f" · 分公司 {by_ref[account['ref']][1]}"
    return descriptors, by_ref


def _account_facade(api: Any, selected: tuple[str, str]) -> Any:
    number, broker = selected
    api.set_Account(number)
    login_info = api.login_info()
    info = login_info.get("證券") if isinstance(login_info, Mapping) else None
    if not isinstance(info, Mapping) or (
        info.get("account"), info.get("broker_id")
    ) != (number, broker):
        raise _WorkerFailure("auth")
    facade = getattr(api, "Account", None)
    if facade is None:
        raise _WorkerFailure("auth")
    return facade


def _realization(raw: Mapping[str, Any]) -> dict[str, Any]:
    day = _day(raw.get("TradeDate"))
    raw_class = raw.get("ordClass")
    trade_class = str(raw_class).strip() if raw_class is not None else ""
    side = str(raw.get("BS", "")).strip()
    if trade_class and not _IDENTIFIER.fullmatch(trade_class):
        raise ValueError("ordClass")
    return {
        "date": day.isoformat(), "time_ms": _day_ms(day), "time_precision": "date",
        "symbol": _identifier(raw.get("Symbol")),
        "currency": _currency(raw.get("CURRENCY")),
        "trade_class": trade_class,
        "side": side if side in {"B", "S", "N", "W", "X"} else "",
        "row_grain": "day_trade_summary" if {trade_class, side} & {"W", "X"} else "broker_report_row",
        "quantity": _number(raw.get("QTY"), signed=False), "unit": "share",
        "pnl": _number(raw.get("NETPL")),
        **_optional_numbers(raw, _MONEY_FIELDS),
    }


def _money_by_day(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    running: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows:
        totals[(row["currency"], row["date"])] += Decimal(row["pnl"])
    daily = []
    for (currency, day), total in sorted(totals.items()):
        running[currency] += total
        daily.append({
            "date": day, "currency": currency, "pnl": format(total, "f"),
            "cumulative_pnl": format(running[currency], "f"),
        })
    return daily


def _statement_check(facade: Any, query: dict[str, Any], dates: tuple[date, date],
                     rows: list[dict[str, Any]]) -> dict[str, Any]:
    start, end = dates
    totals: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    for row in rows:
        totals[(row["date"], row["symbol"], row["currency"])] += Decimal(row["pnl"])
    statement: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    statement_row_count = 0
    try:
        for raw in _records(facade.BalanceStatement("D", start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))):
            symbol = _identifier(raw.get("Symbol"))
            if query.get("symbol") and query["symbol"] != symbol:
                continue
            day = _day(raw.get("TradeDate"))
            if not start <= day <= end:
                continue
            currency = _currency(raw.get("CURRENCY"))
            amount = Decimal(_number(raw.get("NETPL")))
            statement[(day.isoformat(), symbol, currency)] += amount
            statement_row_count += 1
    except Exception:
        return {"status": "statement_unavailable", "differences": []}

    differences = []
    unmatched = []
    for key in sorted(totals.keys() | statement.keys()):
        left, right = totals.get(key), statement.get(key)
        day, symbol, currency = key
        if left is None or right is None:
            unmatched.append({
                "date": day, "symbol": symbol, "currency": currency,
                "pnl": format(left, "f") if left is not None else None,
                "statement_pnl": format(right, "f") if right is not None else None,
            })
        elif left != right:
            differences.append({
                "date": day, "symbol": symbol, "currency": currency,
                "pnl": format(left, "f"), "statement_pnl": format(right, "f"),
                "difference": format(left - right, "f"),
            })
    if not rows:
        status = "no_realizations"
    elif not statement:
        status = "statement_empty"
    elif differences:
        status = "differences_found"
    elif unmatched:
        status = "unmatched_groups"
    else:
        status = "totals_match"
    return {
        "status": status,
        "statement_row_count": statement_row_count,
        "difference_count": len(differences),
        "differences": differences[:100],
        "unmatched_group_count": len(unmatched),
        "unmatched_groups": unmatched[:100],
    }


def _fetch_realizations(facade: Any, query: dict[str, Any], report_stage: Callable[[str], None]) -> tuple:
    dates = _local_day(query["start_ms"]), _local_day(query["end_ms"])
    start, end = dates
    source = _records(facade.RealizePL("D", start.strftime("%Y%m%d"), end.strftime("%Y%m%d")))
    rows = []
    rejected = 0
    for raw in source:
        try:
            symbol = _identifier(raw.get("Symbol"))
            if query.get("symbol") and query["symbol"] != symbol:
                continue
            row = _realization(raw)
            if start <= _day(row["date"]) <= end:
                rows.append(row)
            else:
                rejected += 1
        except (TypeError, ValueError, OverflowError):
            rejected += 1
    rows.sort(key=lambda row: row["date"])
    truncated = len(rows) > query["limit"]
    if truncated:
        rows = rows[-query["limit"]:]
    reconciliation = {"status": "partial_realizations", "differences": []}
    if not truncated and not rejected:
        report_stage("reading_statement")
        reconciliation = _statement_check(facade, query, dates, rows)
    return rows, len(source), rejected, truncated, {
        "date_precision": "date", "daily_pnl": _money_by_day(rows),
        "reconciliation": reconciliation,
        "analysis": {"available": False, "reason": "historical_close_pairing_unverified"},
    }


def _verify_report_account(raw: Mapping[str, Any], selected: tuple[str, str], broker_field: str) -> None:
    fields = (raw.get("Account"), raw.get(broker_field))
    try:
        identity = tuple(_identifier(str(value) if type(value) is int else value) for value in fields)
    except ValueError:
        raise _WorkerFailure("kgi_account_attribution") from None
    if identity != selected:
        raise _WorkerFailure("kgi_account_attribution")


def _fetch_inventory(facade: Any, query: dict[str, Any], selected: tuple[str, str]) -> tuple:
    source = _records(facade.InventorySum("B"))
    positions = []
    rejected = 0
    for raw in source:
        _verify_report_account(raw, selected, "BrokerID")
        try:
            symbol = _identifier(raw.get("Symbol"))
            if query.get("symbol") and query["symbol"] != symbol:
                continue
            positions.append({
                "symbol": symbol, "currency": _currency(raw.get("CURRENCY")),
                "unit": "share", **_optional_numbers(raw, _POSITION_FIELDS),
            })
        except ValueError:
            rejected += 1
    return positions, len(source), rejected, False, {}


def _fetch_executions(facade: Any, selected: tuple[str, str]) -> tuple:
    source = _records(facade.ExecReport())
    rows = []
    rejected = 0
    for raw in source:
        _verify_report_account(raw, selected, "BrokerId")
        try:
            day = _day(raw.get("TradeDate"))
            reported_time = raw.get("ReportTimeN") or raw.get("ReportTime")
            if not isinstance(reported_time, str) or not reported_time.isascii() or not reported_time.isdigit():
                raise ValueError("report time")
            if len(reported_time) not in {6, 12}:
                raise ValueError("report time")
            wall_time = time(int(reported_time[:2]), int(reported_time[2:4]), int(reported_time[4:6]),
                             int(reported_time[6:] or "0"), tzinfo=_TAIPEI)
            side = raw.get("Side")
            if side not in {"B", "S"}:
                raise ValueError("side")
            rows.append({
                "date": day.isoformat(),
                "time_ms": int(datetime.combine(day, wall_time).timestamp() * 1000),
                "symbol": _identifier(raw.get("StockID")), "side": side,
                "execution_id": _identifier(raw.get("MarketNoN") or raw.get("MarketNo")),
                "order_id": _identifier(raw.get("OrderNo")),
                "order_lot": _identifier(str(raw.get("OrdLot", ""))),
                "price": _number(raw.get("Price"), signed=False),
                "reported_quantity": _number(raw.get("DealQty"), signed=False),
            })
        except (TypeError, ValueError, OverflowError):
            rejected += 1
    rows.sort(key=lambda row: row["time_ms"])
    return rows, len(source), rejected, False, {}


def _fetch_candles(api: Any, query: dict[str, Any], captured_ms: int) -> tuple:
    if not callable(getattr(getattr(api, "Data", None), "get", None)):
        raise _WorkerFailure("kgi_query_failed")
    try:
        frame = api.Data.get(DAILY_TABLE, query["symbol"])
    except Exception:
        raise _WorkerFailure("kgi_query_failed") from None
    source = _records(frame)
    start, end = _local_day(query["start_ms"]), _local_day(query["end_ms"])
    captured_day = _local_day(captured_ms)
    by_date: dict[date, dict[str, Any]] = {}
    conflicts: set[date] = set()
    rejected = 0
    for raw in source:
        try:
            day = _day(raw.get("日期"))
            if _identifier(raw.get("股票代號")) != query["symbol"]:
                raise ValueError("symbol")
            if not start <= day <= end or day >= captured_day:
                continue
            bar = {
                "date": day.isoformat(), "time_ms": _day_ms(day), "time_precision": "date",
                **{key: _number(raw.get(name), signed=False) for key, name in (
                    ("open", "開盤價"), ("high", "最高價"), ("low", "最低價"),
                    ("close", "收盤價"), ("volume", "成交量"),
                )},
                "is_closed": True,
            }
            low, high = Decimal(bar["low"]), Decimal(bar["high"])
            if low <= 0 or not all(low <= Decimal(bar[key]) <= high for key in ("open", "close")):
                raise ValueError("ohlc")
            if day in by_date and by_date[day] != bar:
                conflicts.add(day)
            by_date[day] = bar
        except (TypeError, ValueError, OverflowError):
            rejected += 1
    bars = [by_date[day] for day in sorted(by_date.keys() - conflicts)]
    truncated = len(bars) > query["limit"]
    return bars[-query["limit"]:], len(source), rejected + len(conflicts), truncated, {
        "price_basis": "adjusted", "volume_basis": "broker_reported", "date_precision": "date",
    }


def _write_query_stage(stage: str) -> None:
    path = Path(KGI_QUERY_STAGE_FILE)
    pending = path.with_suffix(".tmp")
    try:
        pending.write_text(stage, encoding="ascii")
        pending.replace(path)
    except OSError:
        # Progress feedback must not prevent the read from completing.
        pass


def handle_request(request: Any, *, sdk_module: Any = None,
                   report_stage: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Use fixed SDK reads and return only normalized, redacted data."""
    api = None
    try:
        captured_ms, person_id, password = _validate_request_envelope(request)
        ref_key = request.get("account_ref_key")
        if not isinstance(ref_key, str) or not _ACCOUNT_REF_KEY.fullmatch(ref_key):
            raise _WorkerFailure("invalid_response")
        kind = request.get("kind")
        query = validate_query("kgi", "fills" if kind == "realizations" else kind, request.get("query"))
        if query.get("end_ms", captured_ms) > captured_ms + 60_000:
            raise ValueError("end_ms")
        sdk = sdk_module if sdk_module is not None else _load_sdk()
        report_stage("signing_in")
        try:
            api = sdk.login(person_id, password, simulation=False)
        except Exception:
            raise _WorkerFailure("auth") from None
        report_stage("discovering_accounts")
        descriptors, by_ref = _accounts(api, bytes.fromhex(ref_key))
        if not descriptors:
            raise _WorkerFailure("auth")

        summary: dict[str, Any] = {}
        reasons = ["broker_coverage_unverified"]
        if kind == "candles":
            report_stage("reading_candles")
            rows, raw_count, rejected, truncated, summary = _fetch_candles(api, query, captured_ms)
            reasons.append("kgi_daily_closed_dates_only")
        else:
            report_stage("selecting_account")
            if len({account["label"] for account in descriptors}) != len(descriptors):
                raise _WorkerFailure("kgi_account_labels_ambiguous")
            selected, required = _select_account(query, descriptors, by_ref)
            if required:
                rows, raw_count, rejected, truncated = [], 0, 0, False
                reasons = ["account_selection_required"]
            else:
                facade = _account_facade(api, selected)
                if kind in {"fills", "realizations"}:
                    report_stage("reading_realizations")
                    rows, raw_count, rejected, truncated, summary = _fetch_realizations(facade, query, report_stage)
                elif kind == "executions":
                    report_stage("reading_executions")
                    rows, raw_count, rejected, truncated, summary = _fetch_executions(facade, selected)
                    reasons.append("kgi_execution_session_scope")
                else:
                    report_stage("reading_inventory")
                    rows, raw_count, rejected, truncated, summary = _fetch_inventory(facade, query, selected)
                summary["selected_account"] = next(
                    account["label"] for account in descriptors if by_ref[account["ref"]] == selected
                )
            summary["accounts"] = descriptors

        if rejected:
            reasons.append("rejected_rows")
        if truncated:
            reasons.append("row_limit")
        result_kind = "realizations" if kind in {"fills", "realizations"} else kind
        dataset = _dataset(
            provider="kgi", kind=result_kind, market="stock", symbol=query.get("symbol", ""),
            captured_ms=captured_ms, timezone_name="Asia/Taipei", query=query, rows=rows,
            coverage=_coverage(
                complete=False, pages_complete=False, boundary_complete=False,
                truncated=truncated, rejected_rows=rejected, duplicate_rows=0, missing_bars=0,
                reasons=reasons, rows=rows, raw_count=raw_count,
            ),
            summary=summary, data_type="private-account-data" if kind != "candles" else "authenticated-market-data",
            authentication_verified=True,
        )
        dataset["provenance"].update({
            "source_scope": "selected-symbol" if query.get("symbol") else "selected-account",
            "environment": "production", "sdk_version": SDK_VERSION,
        })
        return _ok(dataset)
    except _WorkerFailure as exc:
        return _error(exc.code)
    except Exception:
        return _error("invalid_response")
    finally:
        logout = getattr(api, "logout", None)
        if callable(logout):
            try:
                logout()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(worker_main(handler=partial(handle_request, report_stage=_write_query_stage), sdk_info=sdk_info))
