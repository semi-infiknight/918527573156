import hashlib
import json
import os
import re

import pandas as pd

from .db import ensure_account

COLUMN_ALIASES = {
    "date": ["date", "entry date", "txn date", "transaction date", "posting date"],
    "account_code": ["account code", "code", "account no", "account number", "acct code", "ledger code"],
    "account_name": ["account", "account name", "ledger", "ledger name", "particulars", "acct name"],
    "debit": ["debit", "dr", "dr amount", "debit amount"],
    "credit": ["credit", "cr", "cr amount", "credit amount"],
    "amount": ["amount", "value", "net amount"],
    "memo": ["memo", "narration", "description", "particular", "details", "notes"],
    "account_type": ["type", "account type", "group"],
}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class IngestResult:
    def __init__(self):
        self.files = []
        self.lines = 0
        self.entries = 0
        self.duplicates = 0
        self.warnings = []

    def to_dict(self):
        return {
            "files": self.files,
            "entries": self.entries,
            "lines": self.lines,
            "duplicates": self.duplicates,
            "warnings": self.warnings,
        }

    def __str__(self):
        return (f"{self.entries} entries / {self.lines} lines ingested "
                f"({self.duplicates} duplicates skipped) "
                f"from {len(self.files)} file(s)")


def _norm(s):
    return str(s).strip().lower().replace("_", " ").rstrip("*")


def _map_columns(cols):
    mapping = {}
    normed = {_norm(c): c for c in cols}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normed and field not in mapping:
                mapping[field] = normed[alias]
                break
    return mapping


def _num(v):
    try:
        if pd.isna(v):
            return 0.0
        return float(str(v).replace(",", "").replace("₹", "").strip())
    except (ValueError, TypeError):
        return 0.0


def _cell(row, col):
    if col is None:
        return None
    v = row.get(col)
    if pd.isna(v):
        return None
    s = str(v).strip()
    return s if s and s.lower() != "nan" else None


def _parse_date(v):
    if not v:
        return None, "missing date"
    s = str(v).strip()[:10]
    try:
        ts = pd.Timestamp(s)
    except (ValueError, pd.errors.OutOfBoundsDatetime):
        return None, f"unparseable date: {v!r}"
    if pd.isna(ts):
        return None, f"unparseable date: {v!r}"
    return ts.strftime("%Y-%m-%d"), None


def _rows_to_entries(df, mapping, source, result):
    entries = []
    date_col, memo_col = mapping.get("date"), mapping.get("memo")
    code_col = mapping.get("account_code")
    name_col = mapping.get("account_name")
    type_col = mapping.get("account_type")
    debit_col, credit_col = mapping.get("debit"), mapping.get("credit")
    amount_col = mapping.get("amount")

    for idx, row in df.iterrows():
        date, err = _parse_date(row.get(date_col) if date_col else None)
        if err:
            result.warnings.append(f"{source} row {idx + 2}: {err}")
            continue
        debit = _num(row[debit_col]) if debit_col else 0.0
        credit = _num(row[credit_col]) if credit_col else 0.0
        if not debit and not credit and amount_col:
            amt = _num(row[amount_col])
            if amt < 0:
                credit = abs(amt)
            else:
                debit = amt
        code = _cell(row, code_col) or _cell(row, name_col)
        if not code:
            result.warnings.append(f"{source} row {idx + 2}: missing account")
            continue
        if not debit and not credit:
            result.warnings.append(f"{source} row {idx + 2}: zero amount")
            continue
        entries.append({
            "date": date,
            "memo": _cell(row, memo_col) or "",
            "row": int(idx) + 2,
            "source": source,
            "code": code,
            "name": _cell(row, name_col),
            "type": _cell(row, type_col),
            "debit": debit,
            "credit": credit,
        })

    grouped = []
    key = object()
    for e in entries:
        gk = (e["date"], e["memo"])
        if gk != key or not grouped:
            grouped.append({"date": e["date"], "memo": e["memo"],
                            "source": e["source"], "row": e["row"], "lines": []})
            key = gk
        line = {k: e[k] for k in ("code", "name", "type", "debit", "credit", "row")}
        grouped[-1]["lines"].append(line)
    return grouped


def _line_hash(source, date, memo, code, debit, credit):
    h = hashlib.sha256()
    h.update(f"{source}|{date}|{memo}|{code}|{debit:.2f}|{credit:.2f}".encode())
    return h.hexdigest()


def ingest_file(conn, path, result=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xls"):
        sheets = pd.read_excel(path, sheet_name=None, dtype=object)
    elif ext == ".csv":
        sheets = {os.path.basename(path): pd.read_csv(path, dtype=object)}
    else:
        raise ValueError(f"Unsupported file type: {ext}")

    own_result = result is None
    result = result or IngestResult()
    result.files.append(os.path.basename(path))

    for sheet_name, df in sheets.items():
        if df.empty:
            continue
        mapping = _map_columns(df.columns)
        if "date" not in mapping or ("account_code" not in mapping and "account_name" not in mapping):
            raise ValueError(
                f"Could not detect required columns in {path} (sheet {sheet_name}). "
                f"Found columns: {list(df.columns)}")
        source = f"{os.path.basename(path)}#{sheet_name}"
        for entry in _rows_to_entries(df, mapping, source, result):
            hashes = []
            for line in entry["lines"]:
                hashes.append(_line_hash(source, entry["date"], entry["memo"],
                                         line["code"], line["debit"], line["credit"]))
            dup = conn.execute(
                "SELECT 1 FROM raw_records WHERE content_hash IN (%s)" %
                ",".join("?" * len(hashes)), hashes).fetchone()
            if dup:
                result.duplicates += len(entry["lines"])
                continue
            cur = conn.execute(
                "INSERT INTO journal_entries (entry_date, memo, source_file, source_row) "
                "VALUES (?,?,?,?)",
                (entry["date"], entry["memo"], source, entry["row"]))
            entry_id = cur.lastrowid
            for line, h in zip(entry["lines"], hashes):
                ensure_account(conn, line["code"], line["name"], line["type"])
                conn.execute(
                    "INSERT INTO journal_lines (entry_id, account_code, debit, credit) "
                    "VALUES (?,?,?,?)",
                    (entry_id, line["code"], line["debit"], line["credit"]))
                conn.execute(
                    "INSERT INTO raw_records (source_file, source_row, content_hash, payload) "
                    "VALUES (?,?,?,?)",
                    (source, line["row"], h, json.dumps(line, default=str)))
            result.entries += 1
            result.lines += len(entry["lines"])
    conn.commit()
    return result


def ingest_paths(conn, paths):
    result = IngestResult()
    for p in paths:
        ingest_file(conn, p, result)
    return result
