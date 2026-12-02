"""INGRES Groundwater Assistant server using Python stdlib only."""
import json
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
if ENV_PATH.exists():
    for _line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if "=" in _line and not _line.lstrip().startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

DB_PATH = Path(os.environ.get("INGRES_DB_PATH", BASE_DIR / "ingres.db"))
INDEX_PATH = BASE_DIR / "templates" / "index.html"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)

STATE_ALIASES = {
    "TAMIL NADU": "TAMILNADU",
    "LAKSHADWEEP": "LAKSHDWEEP",
    "ORISSA": "ODISHA",
    "PONDICHERRY": "PUDUCHERRY",
    "ANDAMAN & NICOBAR": "ANDAMAN AND NICOBAR ISLANDS",
    "ANDAMAN AND NICOBAR": "ANDAMAN AND NICOBAR ISLANDS",
    "DADRA & NAGAR HAVELI": "DADRA AND NAGAR HAVELI",
    "DAMAN & DIU": "DAMAN AND DIU",
    "JAMMU & KASHMIR": "JAMMU AND KASHMIR",
}

SYSTEM_PROMPT = (
    "You are a hydrogeological data analyst for the Indian National Ground Water Resource "
    "Estimation System (INGRES). Answer using only the JSON records provided below. "
    "Be concise and direct. Always state the assessment year, category, and extraction percentage "
    "when citing or comparing states. If a requested state or year is absent from the data, say so clearly."
)


def connect_db(db_path=DB_PATH):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def list_states_and_years(conn):
    states = [r[0] for r in conn.execute("SELECT DISTINCT State FROM state_data ORDER BY State")]
    years = [r[0] for r in conn.execute("SELECT DISTINCT Year FROM state_data ORDER BY Year")]
    return states, years


def extract_filters(query, valid_states):
    upper = re.sub(r"\s+", " ", query.upper())
    for alias, canonical in STATE_ALIASES.items():
        if alias in upper:
            upper = upper.replace(alias, canonical)

    matched_states = [
        s for s in valid_states if re.search(rf"\b{re.escape(s)}\b", upper)
    ]
    matched_years = sorted({int(y) for y in re.findall(r"\b(20\d{2})\b", upper)})
    return matched_states, matched_years


def query_for_question(conn, query):
    valid_states, _ = list_states_and_years(conn)
    states, years = extract_filters(query, valid_states)

    clauses, params = [], []
    if states:
        clauses.append(f"State IN ({','.join(['?'] * len(states))})")
        params.extend(states)
    if years:
        clauses.append(f"Year IN ({','.join(['?'] * len(years))})")
        params.extend(years)

    sql = "SELECT State, Year, Extractable_Resource_ham, Extraction_ham, Extraction_Percentage, Category FROM state_data"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY Year DESC, State ASC"

    rows = [dict(r) for r in conn.execute(sql, params)]
    return rows, states, years


def call_gemini(api_key, user_query, rows):
    prompt = f'Question: "{user_query}"\n\nRecords ({len(rows)}):\n{json.dumps(rows, separators=(",", ":"))}'
    body = json.dumps(
        {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        GEMINI_ENDPOINT,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(detail).get("error", {}).get("message", detail)
        except json.JSONDecodeError:
            msg = detail
        raise RuntimeError(f"Gemini API error ({err.code}): {msg}") from err

    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = candidates[0].get("content", {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts).strip()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.command}] {self.path} -> {args[1] if len(args) > 1 else ''}")

    def _send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            html = INDEX_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if parsed.path == "/api/data":
            qs = urllib.parse.parse_qs(parsed.query)
            state = (qs.get("state") or [""])[0].strip().upper()
            with connect_db() as conn:
                states, years = list_states_and_years(conn)
                if state:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT State, Year, Extractable_Resource_ham, Extraction_ham, Extraction_Percentage, Category "
                            "FROM state_data WHERE State = ? ORDER BY Year ASC",
                            (state,),
                        )
                    ]
                else:
                    latest = years[-1] if years else 2024
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT State, Year, Extractable_Resource_ham, Extraction_ham, Extraction_Percentage, Category "
                            "FROM state_data WHERE Year = ? ORDER BY Extraction_Percentage DESC",
                            (latest,),
                        )
                    ]
            self._send_json(200, {"states": states, "years": years, "rows": rows})
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/ask":
            self._send_json(404, {"error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"response": "Invalid JSON request body."})
            return

        query = (data.get("query") or "").strip()
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not query:
            self._send_json(400, {"response": "Enter a question before sending."})
            return
        if not api_key:
            self._send_json(400, {"response": "GEMINI_API_KEY is missing on the server (.env or environment)."})
            return

        try:
            with connect_db() as conn:
                rows, states, years = query_for_question(conn, query)
            answer = call_gemini(api_key, query, rows)
            self._send_json(
                200,
                {
                    "response": answer,
                    "matched_states": states,
                    "matched_years": years,
                    "rows_used": len(rows),
                },
            )
        except Exception as exc:
            self._send_json(502, {"response": str(exc)})


def main():
    port = int(os.environ.get("PORT", "5000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"INGRES Assistant running at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
