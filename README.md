# INGRES Groundwater Assistant

Refactored, dependency-free web interface and SQLite ledger for the Indian National Ground Water Resource Estimation System (INGRES) state-level reports (2012–2024).

## Files

- `app.py` — Stdlib HTTP server (`/` UI, `GET /api/data`, `POST /ask` with Gemini `generateContent`).
- `build_db.py` — Builds `ingres.db` from `master_groundwater_data.csv` (pass `--from-excel` to re-parse `yearly_reports/*.xlsx`).
- `templates/index.html` — Two-pane workbench with conversational analyst and native SVG state ledger.
- `test_app.py` — Unit and HTTP endpoint tests.

## Run

```powershell
python build_db.py   # optional, ingres.db is included
python app.py
```

Open `http://127.0.0.1:5000`. Set `GEMINI_API_KEY` in the environment or paste your key in the top bar.

## Test

```powershell
python -m unittest test_app.py -v
```
