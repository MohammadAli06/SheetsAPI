import os
import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
DEFAULT_RANGE = os.getenv("DEFAULT_RANGE", "A1:Z1000").strip() or "A1:Z1000"
DEFAULT_KEY_ALIASES = {
    "leaveTracker": "spreadsheet1",
    "autoTracker": "spreadsheet2",
    "manualTracker": "spreadsheet3",
    "AutomaticTracker": "spreadsheet5",
}

class ConfigurationError(Exception):
    pass


def _raise_from_google_http_error(exc: HttpError) -> None:
    status = 502
    if getattr(exc, "resp", None) is not None and getattr(exc.resp, "status", None):
        status = int(exc.resp.status)

    raw_message = str(exc)
    try:
        error_payload = json.loads(exc.content.decode("utf-8"))
        parsed = error_payload.get("error", {}).get("message")
        if parsed:
            raw_message = parsed
    except Exception:
        pass

    if "this operation is not supported for this document" in raw_message.lower():
        raise HTTPException(
            status_code=400,
            detail=(
                "Google Sheets API cannot read this document type. "
                "The provided ID is likely an Excel/unsupported file in Drive. "
                "Open it in Google Sheets and convert it to a native Google Sheet, "
                "then use the new spreadsheet ID and share it with your service account email."
            ),
        ) from exc

    raise HTTPException(status_code=status, detail=f"Google Sheets API error: {raw_message}") from exc


def _get_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigurationError(f"Missing required environment variable: {name}")
    return value


def _parse_csv(value: str) -> list[str]:
    items: list[str] = []
    for raw in value.split(","):
        name = raw.strip()
        if len(name) >= 2 and ((name[0] == name[-1] == '"') or (name[0] == name[-1] == "'")):
            name = name[1:-1].strip()
        if name:
            items.append(name)
    return items


def _resolve_requested_sheets(
    requested: list[str], available: list[str]
) -> tuple[list[str], list[str]]:
    available_by_lower = {name.casefold(): name for name in available}
    resolved: list[str] = []
    missing: list[str] = []

    for item in requested:
        normalized = item.strip()
        if not normalized:
            continue

        if normalized in available:
            actual = normalized
        else:
            actual = available_by_lower.get(normalized.casefold())

        if not actual:
            missing.append(item)
            continue

        if actual not in resolved:
            resolved.append(actual)

    return resolved, missing


def load_spreadsheet_configs() -> dict[str, dict[str, list[str] | str]]:
    configs: dict[str, dict[str, list[str] | str]] = {}
    i = 1

    while True:
        sid = os.getenv(f"SPREADSHEET_{i}_ID", "").strip()
        if not sid:
            break

        sheets_raw = os.getenv(f"SPREADSHEET_{i}_SHEETS", "")
        skip_raw = os.getenv(f"SPREADSHEET_{i}_SKIP", "")

        cfg = {
            "id": sid,
            "sheets": _parse_csv(sheets_raw),
            "skip": _parse_csv(skip_raw),
        }

        numbered_key = f"spreadsheet{i}"
        configs[numbered_key] = cfg

        alias_key = os.getenv(f"SPREADSHEET_{i}_KEY", "").strip()
        if alias_key and alias_key not in configs:
            configs[alias_key] = cfg
        i += 1

    return configs


SPREADSHEET_CONFIGS = load_spreadsheet_configs()


def _quote_sheet_name(sheet_name: str) -> str:
    escaped = sheet_name.replace("'", "''")
    return f"'{escaped}'"


def _build_sheets_service() -> Any:
    creds_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if creds_json:
        try:
            creds_info = json.loads(creds_json)
        except json.JSONDecodeError as exc:
            raise ConfigurationError(
                "GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON"
            ) from exc

        creds = service_account.Credentials.from_service_account_info(
            creds_info, scopes=SCOPES
        )
        return build("sheets", "v4", credentials=creds)

    service_account_file = os.getenv("SERVICE_ACCOUNT_FILE", "").strip()
    if not service_account_file:
        raise ConfigurationError(
            "Set either GOOGLE_SERVICE_ACCOUNT_JSON or SERVICE_ACCOUNT_FILE"
        )

    creds_path = Path(service_account_file)
    if not creds_path.exists():
        raise ConfigurationError(f"SERVICE_ACCOUNT_FILE not found: {service_account_file}")

    creds = service_account.Credentials.from_service_account_file(str(creds_path), scopes=SCOPES)
    return build("sheets", "v4", credentials=creds)


def _rows_to_objects(rows: list[list[str]]) -> list[dict[str, str]]:
    if not rows:
        return []

    def _has_values(row: list[str]) -> bool:
        return any(str(cell).strip() for cell in row)

    header_row_index = next((i for i, row in enumerate(rows) if _has_values(row)), -1)
    if header_row_index == -1:
        return []

    header_row = rows[header_row_index]
    data_rows = rows[header_row_index + 1 :]
    non_empty_data_rows = [row for row in data_rows if _has_values(row)]

    # Support sheets where data rows can be wider than the header row.
    max_width = max([len(header_row)] + [len(row) for row in non_empty_data_rows])

    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx in range(max_width):
        raw = header_row[idx].strip() if idx < len(header_row) else ""
        base = raw or f"column_{idx + 1}"
        seen[base] = seen.get(base, 0) + 1
        name = base if seen[base] == 1 else f"{base}_{seen[base]}"
        headers.append(name)

    output: list[dict[str, str]] = []
    for row in non_empty_data_rows:
        padded = row + [""] * (max_width - len(row))
        output.append(dict(zip(headers, padded)))
    return output


def fetch_selected_sheets(
    spreadsheet_id: str, sheet_names: list[str], skip: list[str] | None = None
) -> dict[str, list[dict[str, str]]]:
    if skip is None:
        skip = []

    service = _build_sheets_service()
    sheet_api = service.spreadsheets()

    metadata = sheet_api.get(spreadsheetId=spreadsheet_id).execute()
    sheets = metadata.get("sheets", [])
    all_names = [item["properties"]["title"] for item in sheets]

    if sheet_names:
        final_sheets, missing = _resolve_requested_sheets(sheet_names, all_names)
        if missing:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "Configured SHEETS contain names not found in spreadsheet",
                    "missing": missing,
                    "available": all_names,
                },
            )
    else:
        if skip:
            skip_resolved, _ = _resolve_requested_sheets(skip, all_names)
            skip_set = set(skip_resolved)
            final_sheets = [name for name in all_names if name not in skip_set]
        else:
            final_sheets = all_names

    if not final_sheets:
        return {}

    ranges = [f"{_quote_sheet_name(name)}!{DEFAULT_RANGE}" for name in final_sheets]
    result = sheet_api.values().batchGet(
        spreadsheetId=spreadsheet_id,
        ranges=ranges,
    ).execute()

    all_data: dict[str, list[dict[str, str]]] = {}
    value_ranges = result.get("valueRanges", [])
    for i, value_range in enumerate(value_ranges):
        rows = value_range.get("values", [])
        all_data[final_sheets[i]] = _rows_to_objects(rows)

    if len(value_ranges) < len(final_sheets):
        for name in final_sheets[len(value_ranges) :]:
            all_data[name] = []

    return all_data


def _get_config_or_404(key: str) -> dict[str, list[str] | str]:
    lookup_key = key
    if lookup_key not in SPREADSHEET_CONFIGS:
        fallback = DEFAULT_KEY_ALIASES.get(key)
        if fallback and fallback in SPREADSHEET_CONFIGS:
            lookup_key = fallback

    cfg = SPREADSHEET_CONFIGS.get(lookup_key)
    if not cfg:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "Requested spreadsheet key not found in config",
                "requested_key": key,
                "available_keys": list(SPREADSHEET_CONFIGS.keys()),
            },
        )
    return cfg


def _fetch_for_key(key: str) -> dict[str, list[dict[str, str]]]:
    cfg = _get_config_or_404(key)
    return fetch_selected_sheets(
        spreadsheet_id=str(cfg["id"]),
        sheet_names=list(cfg["sheets"]),
        skip=list(cfg["skip"]),
    )


app = FastAPI(title="Google Sheets API", version="1.0.0")


@app.get("/spreadsheet1")
def get_spreadsheet1() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("spreadsheet1"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/leaveTracker")
def get_leaveTracker() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("leaveTracker"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/spreadsheet2")
def get_spreadsheet2() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("spreadsheet2"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/autoTracker")
def get_autoTracker() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("autoTracker"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/manualTracker")
def get_manualTracker() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("manualTracker"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/spreadsheet3")
def get_spreadsheet3() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("spreadsheet3"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/spreadsheet5")
def get_spreadsheet5() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("spreadsheet5"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/automaticTracker")
def get_automaticTracker() -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key("AutomaticTracker"))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)

@app.get("/spreadsheet/{key}")
def get_spreadsheet_by_key(key: str) -> JSONResponse:
    try:
        return JSONResponse(content=_fetch_for_key(key))
    except ConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except HttpError as exc:
        _raise_from_google_http_error(exc)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "spreadsheets_configured": list(SPREADSHEET_CONFIGS.keys()),
    }
