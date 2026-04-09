# SheetsAPI (FastAPI + Google Sheets)

Reads one or more Google Spreadsheets using a Service Account and exposes sheet data through FastAPI.

## 1) Create a service account

1. In Google Cloud Console, create/select a project.
2. Enable **Google Sheets API**.
3. Create **Service Account** credentials.
4. Download the JSON key.

## 2) Share spreadsheets with the service account email

Copy `client_email` from your JSON key and share each target spreadsheet with Viewer access.

## 3) Configure environment

Copy `.env.example` to `.env` and fill values.

Local auth option:
```env
SERVICE_ACCOUNT_FILE=./credentials/service-account.json
```

Cloud/Render auth option:
```env
GOOGLE_SERVICE_ACCOUNT_JSON={"type":"service_account",...}
```

Spreadsheet config supports `SHEETS` and `SKIP`:

```env
SPREADSHEET_1_ID=...
SPREADSHEET_1_KEY=leaveTracker
SPREADSHEET_1_SHEETS=Sheet1,Sheet2
SPREADSHEET_1_SKIP=

SPREADSHEET_2_ID=...
SPREADSHEET_2_KEY=autoTracker
SPREADSHEET_2_SHEETS=Sheet1
SPREADSHEET_2_SKIP=

SPREADSHEET_3_ID=...
SPREADSHEET_3_KEY=manualTracker
SPREADSHEET_3_SHEETS=
SPREADSHEET_3_SKIP=Sheet1,Sheet2

DEFAULT_RANGE=A1:Z1000
```

Behavior:
- If `SHEETS` is set, fetch exactly those sheets.
- If `SHEETS` is empty and `SKIP` is set, fetch all except skipped sheets.
- If both are empty, fetch all sheets.
- `SPREADSHEET_n_KEY` is optional and lets you expose friendly keys like `manualTracker`.

## 4) Install dependencies

```bash
pip install -r requirements.txt
```

## 5) Run locally

```bash
uvicorn app.main:app --reload
```

Open docs at `http://127.0.0.1:8000/docs`.

## API endpoints

- `GET /health`
- `GET /spreadsheet1`
- `GET /spreadsheet2`
- `GET /spreadsheet3`
- `GET /leaveTracker`
- `GET /autoTracker`
- `GET /manualTracker`
- `GET /spreadsheet/{key}`

## Deploy on Render

Use the included `render.yaml`, or configure manually:

- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`

Set environment variables in Render service settings:

- `SPREADSHEET_1_ID`, `SPREADSHEET_1_SHEETS`, `SPREADSHEET_1_SKIP`
- `SPREADSHEET_1_KEY`, `SPREADSHEET_2_KEY`, `SPREADSHEET_3_KEY` (optional aliases)
- `SPREADSHEET_2_ID`, `SPREADSHEET_2_SHEETS`, `SPREADSHEET_2_SKIP`
- `SPREADSHEET_3_ID`, `SPREADSHEET_3_SHEETS`, `SPREADSHEET_3_SKIP`
- `DEFAULT_RANGE`
- `GOOGLE_SERVICE_ACCOUNT_JSON` (entire JSON content)

Do not commit secrets (`.env`, credential JSON).
