import hashlib
import json
import os
import re
from datetime import datetime

import pandas as pd

from .db import ensure_account

COLUMN_ALIASES = {
    "date": ["date", "entry date", "txn date", "transaction date", "posting date", "posted date", "transactiondate"],
    "account_code": ["account code", "code", "account no", "account number", "acct code", "ledger code"],
    "account_name": ["account", "account name", "ledger", "ledger name", "ledger account", "particulars", "acct name", "nominal account name", "nominal account"],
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
    """Match columns by alias, tolerating spacing/case differences
    (QuickBooks 'Account', Xero 'AccountName', Sage 'Nominal A/C Ref')."""
    mapping = {}
    normed = {_norm(c): c for c in cols}
    nospace = {k.replace(" ", ""): v for k, v in normed.items()}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normed and field not in mapping:
                mapping[field] = normed[alias]
                break
            flat = alias.replace(" ", "")
            if flat in nospace and field not in mapping:
                mapping[field] = nospace[flat]
                break
    return mapping


def _num(v):
    """Parse accounting-style amounts robustly: '₹1,23,456.78', '$1,500.00',
    '(500.00)' (bracket negative), '1.500,00' (Euro style), ' - ', '—'."""
    if v is None or (isinstance(v, float) and v != v):  # None or NaN
        return 0.0
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip()
    if not s or s.lower() in ("-", "—", "n/a", "nan", "none"):
        return 0.0
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1]
    if s.startswith("-"):
        negative = True
        s = s[1:]
    for sym in ("₹", "$", "€", "£", "¥", "Rs.", "Rs", "INR", "USD", "EUR"):
        s = s.replace(sym, "")
    s = s.strip()
    # European style: 1.234,56 -> 1234.56
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+", s):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        n = float(s)
    except ValueError:
        return 0.0
    return -n if negative else n


def _cell(row, col):
    if col is None:
        return None
    v = row.get(col)
    if pd.isna(v):
        return None
    s = str(v).strip()
    return s if s and s.lower() != "nan" else None


def _detect_day_first(values):
    """File-level heuristic for ambiguous numeric dates: if any row has a
    first component > 12 (e.g. '15/04/2026'), the file is day-first
    (UK/India/Tally style); otherwise assume month-first (US style)."""
    for v in values:
        if v is None or (isinstance(v, float) and v != v):
            continue
        m = re.match(r"^(\d{1,2})[\-/]\d{1,2}[\-/]\d{2,4}$", str(v).strip())
        if m and int(m.group(1)) > 12:
            return True
    return False


def _parse_date(v, day_first=False):
    """Parse common financial-export date formats: ISO, US (4/15/2026),
    UK/India (15/04/2026), 15-Apr-2026, 20260415, Excel serials."""
    if v is None or (isinstance(v, float) and v != v):  # None or NaN
        return None, "missing date"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        # Excel serial date (days since 1899-12-30)
        if 20000 <= v <= 60000:
            ts = pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(v))
            return ts.strftime("%Y-%m-%d"), None
        return None, f"unparseable date: {v!r}"
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", ""):
        return None, "missing date"
    s = s.replace("/", "-")
    day_formats = ("%d-%m-%Y", "%d-%m-%y")
    month_formats = ("%m-%d-%Y", "%m-%d-%y")
    ordered = ("%Y-%m-%d",
               *(day_formats if day_first else month_formats),
               *(month_formats if day_first else day_formats),
               "%d-%b-%Y", "%d-%B-%Y", "%b-%d-%Y", "%B-%d-%Y")
    for fmt in ordered:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d"), None
        except ValueError:
            continue
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}", None
    try:
        return pd.Timestamp(s).strftime("%Y-%m-%d"), None
    except (ValueError, pd.errors.OutOfBoundsDatetime):
        return None, f"unparseable date: {v!r}"


def _rows_to_entries(df, mapping, source, result):
    entries = []
    date_col, memo_col = mapping.get("date"), mapping.get("memo")
    code_col = mapping.get("account_code")
    name_col = mapping.get("account_name")
    type_col = mapping.get("account_type")
    debit_col, credit_col = mapping.get("debit"), mapping.get("credit")
    amount_col = mapping.get("amount")

    day_first = _detect_day_first(df[date_col].tolist()) if date_col else False

    for idx, row in df.iterrows():
        date, err = _parse_date(row.get(date_col) if date_col else None,
                                day_first=day_first)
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
    """Ingest one file atomically: either the whole file lands in the ledger
    or nothing does. Every run is recorded in the ingest_runs audit table."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xls"):
        sheets = pd.read_excel(path, sheet_name=None, dtype=object)
    elif ext in (".csv", ".tsv"):
        if ext == ".tsv":
            df = pd.read_csv(path, dtype=object, sep="\t")
        else:
            df = pd.read_csv(path, dtype=object)
        sheets = {os.path.basename(path): df}
    else:
        raise ValueError(f"Unsupported file type: {ext}")

    result = result or IngestResult()
    result.files.append(os.path.basename(path))
    audit_id = conn.execute(
        "INSERT INTO ingest_runs (source, status) VALUES (?, 'failed')",
        (os.path.basename(path),)).lastrowid
    conn.commit()

    try:
        conn.execute("BEGIN")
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
        status = "partial" if result.warnings else "ok"
        conn.execute(
            "UPDATE ingest_runs SET status=?, entries=?, lines=?, duplicates=? "
            "WHERE id=?",
            (status, result.entries, result.lines, result.duplicates, audit_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        conn.execute(
            "UPDATE ingest_runs SET error=? WHERE id=?", (str(e)[:500], audit_id))
        conn.commit()
        raise
    return result


def ingest_paths(conn, paths):
    result = IngestResult()
    for p in paths:
        ingest_file(conn, p, result)
    return result
