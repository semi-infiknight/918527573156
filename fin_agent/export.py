import os

import pandas as pd

from . import reports


def export_df(df, path, sheet=None):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if path.endswith(".csv"):
        df.to_csv(path, index=False)
    else:
        df.to_excel(path, index=False, sheet_name=sheet or "Report")
    return path


def export_flat_dataset(conn, path):
    df = pd.read_sql_query("""
        SELECT e.entry_date AS date, e.memo, e.source_file, a.code AS account_code,
               a.name AS account_name, a.type AS account_type,
               l.debit, l.credit, l.debit - l.credit AS net_amount
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        JOIN accounts a ON a.code = l.account_code
        ORDER BY e.entry_date, e.id
    """, conn)
    return export_df(df, path, sheet="LedgerFlat")


def export_powerbi_pack(conn, out_dir="exports"):
    os.makedirs(out_dir, exist_ok=True)
    paths = {}
    paths["flat_ledger"] = export_flat_dataset(conn, os.path.join(out_dir, "flat_ledger.csv"))
    paths["accounts"] = export_df(
        pd.read_sql_query("SELECT * FROM accounts", conn),
        os.path.join(out_dir, "accounts.csv"))
    paths["monthly"] = export_df(
        reports.monthly_summary(conn), os.path.join(out_dir, "monthly_summary.csv"))
    return paths
