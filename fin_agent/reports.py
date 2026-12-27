import pandas as pd


def _fetch_df(conn, sql, params=()):
    return pd.read_sql_query(sql, conn, params=params)


def trial_balance(conn, start=None, end=None):
    where, params = _date_filter(start, end)
    df = _fetch_df(conn, f"""
        SELECT a.code, a.name, a.type,
               SUM(l.debit) AS debit, SUM(l.credit) AS credit,
               SUM(l.debit - l.credit) AS balance
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        JOIN accounts a ON a.code = l.account_code
        {where}
        GROUP BY a.code, a.name, a.type
        ORDER BY a.code
    """, params)
    return df


def profit_and_loss(conn, start=None, end=None):
    where, params = _date_filter(start, end)
    df = _fetch_df(conn, f"""
        SELECT a.code, a.name, a.type,
               SUM(l.debit - l.credit) AS net
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        JOIN accounts a ON a.code = l.account_code
        {where}
        GROUP BY a.code, a.name, a.type
    """, params)
    revenue = df[df["type"] == "Revenue"]
    expenses = df[df["type"] == "Expense"]
    total_revenue = -revenue["net"].sum()
    total_expenses = expenses["net"].sum()
    out = pd.concat([
        revenue.assign(net=revenue["net"].abs()),
        expenses,
    ]) if not df.empty else df
    summary = pd.DataFrame([
        {"Metric": "Total Revenue", "Value": total_revenue},
        {"Metric": "Total Expenses", "Value": total_expenses},
        {"Metric": "Net Profit", "Value": total_revenue - total_expenses},
    ])
    return out, summary


def balance_sheet(conn, as_of=None):
    where, params = _date_filter(end=as_of)
    df = _fetch_df(conn, f"""
        SELECT a.code, a.name, a.type,
               SUM(l.debit - l.credit) AS balance
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        JOIN accounts a ON a.code = l.account_code
        {where}
        GROUP BY a.code, a.name, a.type
    """, params)
    assets = df[df["type"] == "Asset"]["balance"].sum()
    liabilities = -df[df["type"] == "Liability"]["balance"].sum()
    equity = -df[df["type"] == "Equity"]["balance"].sum()
    revenue = -df[df["type"] == "Revenue"]["balance"].sum()
    expenses = df[df["type"] == "Expense"]["balance"].sum()
    equity += revenue - expenses
    summary = pd.DataFrame([
        {"Item": "Assets", "Value": assets},
        {"Item": "Liabilities", "Value": liabilities},
        {"Item": "Equity (incl. retained earnings)", "Value": equity},
        {"Item": "Liabilities + Equity", "Value": liabilities + equity},
    ])
    return df, summary


def unbalanced_entries(conn):
    """hledger-style strict check: flag journal entries whose debit != credit."""
    return _fetch_df(conn, """
        SELECT e.id AS entry_id, e.entry_date AS date, e.memo,
               SUM(l.debit) AS debit, SUM(l.credit) AS credit,
               SUM(l.debit) - SUM(l.credit) AS difference, e.source_file
        FROM journal_entries e
        JOIN journal_lines l ON l.entry_id = e.id
        GROUP BY e.id
        HAVING ABS(SUM(l.debit) - SUM(l.credit)) > 0.005
        ORDER BY ABS(SUM(l.debit) - SUM(l.credit)) DESC
    """)


def monthly_summary(conn, start=None, end=None):
    where, params = _date_filter(start, end)
    return _fetch_df(conn, f"""
        SELECT substr(e.entry_date, 1, 7) AS month, a.type,
               SUM(l.debit - l.credit) AS net
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        JOIN accounts a ON a.code = l.account_code
        {where}
        GROUP BY month, a.type
        ORDER BY month
    """, params)


def account_ledger(conn, account_code, start=None, end=None):
    clauses = ["l.account_code = ?"]
    params = [account_code]
    if start:
        clauses.append("e.entry_date >= ?")
        params.append(start)
    if end:
        clauses.append("e.entry_date <= ?")
        params.append(end)
    return _fetch_df(conn, f"""
        SELECT e.entry_date, e.memo, l.debit, l.credit,
               SUM(l.debit - l.credit) OVER (ORDER BY e.entry_date, l.id) AS running_balance
        FROM journal_lines l
        JOIN journal_entries e ON e.id = l.entry_id
        WHERE {' AND '.join(clauses)}
        ORDER BY e.entry_date, l.id
    """, params)


def _date_filter(start=None, end=None, extra=""):
    clauses, params = [], []
    if start:
        clauses.append("e.entry_date >= ?")
        params.append(start)
    if end:
        clauses.append("e.entry_date <= ?")
        params.append(end)
    where = ""
    if clauses:
        where = "WHERE " + " AND ".join(clauses)
    return where, params
