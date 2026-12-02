"""Build ingres.db from master_groundwater_data.csv (or yearly_reports/*.xlsx)."""
import argparse
import csv
import sqlite3
from contextlib import closing
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "master_groundwater_data.csv"
REPORTS_DIR = BASE_DIR / "yearly_reports"
DB_PATH = BASE_DIR / "ingres.db"
TABLE = "state_data"


def classify_extraction(stage):
    if stage is None:
        return "No Data"
    if stage > 100:
        return "Over-Exploited"
    if stage > 90:
        return "Critical"
    if stage > 70:
        return "Semi-Critical"
    return "Safe"


def _to_float(val):
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def rebuild_csv_from_excel(reports_dir=REPORTS_DIR, csv_path=CSV_PATH):
    import pandas as pd  # Lazy import so CSV->DB needs stdlib only.

    files = sorted(p for p in reports_dir.glob("*.xlsx") if not p.name.startswith("."))
    if not files:
        raise FileNotFoundError(f"No .xlsx files found in {reports_dir}")

    col_map = {
        "STATE": "State",
        "Annual Extractable Ground water Resource (ham)": "Extractable_Resource_ham",
        "Ground Water Extraction for all uses (ha.m)": "Extraction_ham",
        "Stage of Ground Water Extraction (%)": "Extraction_Percentage",
    }
    frames = []
    for path in files:
        head = pd.read_excel(path, header=None, nrows=15, engine="openpyxl")
        year, header_idx = None, None
        for idx, row in head.iterrows():
            first = str(row.iloc[0]).strip()
            if "Assessment Year" in first:
                year = str(row.iloc[1]).split("-")[0].strip()
            if first == "S.No":
                header_idx = idx
        if not year or header_idx is None:
            continue
        df = pd.read_excel(path, header=header_idx, engine="openpyxl")
        df.columns = df.columns.str.strip()
        if "Stage of Ground Water Extraction (%)" not in df.columns or "STATE" not in df.columns:
            continue
        keep = {k: v for k, v in col_map.items() if k in df.columns}
        clean = df[list(keep.keys())].rename(columns=keep).copy()
        clean["Extraction_Percentage"] = pd.to_numeric(clean["Extraction_Percentage"], errors="coerce")
        clean["Category"] = clean["Extraction_Percentage"].apply(
            lambda v: classify_extraction(None if pd.isna(v) else float(v))
        )
        clean["Year"] = int(year)
        frames.append(clean.dropna(subset=["State"]))

    master = pd.concat(frames, ignore_index=True)
    master.to_csv(csv_path, index=False)
    return len(master)


def build_db(csv_path=CSV_PATH, db_path=DB_PATH):
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = [
            (
                r["State"].strip().upper(),
                _to_float(r.get("Extractable_Resource_ham")),
                _to_float(r.get("Extraction_ham")),
                _to_float(r.get("Extraction_Percentage")),
                (r.get("Category") or "No Data").strip(),
                int(r["Year"]),
            )
            for r in csv.DictReader(f)
            if r.get("State") and r.get("Year")
        ]

    tmp_path = db_path.with_suffix(".db.tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    with closing(sqlite3.connect(tmp_path)) as conn:
        conn.execute(
            f"""
            CREATE TABLE {TABLE} (
                State TEXT NOT NULL,
                Extractable_Resource_ham REAL,
                Extraction_ham REAL,
                Extraction_Percentage REAL,
                Category TEXT NOT NULL,
                Year INTEGER NOT NULL
            )
            """
        )
        conn.executemany(f"INSERT INTO {TABLE} VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.execute(f"CREATE INDEX idx_state_year ON {TABLE} (State, Year)")
        conn.commit()

    tmp_path.replace(db_path)
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build INGRES SQLite database.")
    parser.add_argument("--from-excel", action="store_true", help="Re-parse yearly_reports/*.xlsx first")
    args = parser.parse_args()
    if args.from_excel:
        print(f"Exported {rebuild_csv_from_excel()} rows to {CSV_PATH.name}")
    count = build_db()
    print(f"Built {DB_PATH.name} ({count} rows)")
