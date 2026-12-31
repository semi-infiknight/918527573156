import json
import os
import re
import urllib.request

from . import semantic, vanna_engine

SCHEMA_PROMPT = """You are a SQL analyst for a double-entry bookkeeping SQLite database.

Schema:
- accounts(code TEXT PRIMARY KEY, name TEXT, type TEXT) -- type in ('Asset','Liability','Equity','Revenue','Expense')
- journal_entries(id INTEGER PK, entry_date TEXT 'YYYY-MM-DD', memo TEXT, source_file TEXT, source_row INTEGER)
- journal_lines(id INTEGER PK, entry_id INTEGER FK->journal_entries.id, account_code TEXT FK->accounts.code, debit REAL, credit REAL)

Conventions: Revenue and Liability/Equity accounts normally carry credit balances (debit-credit is negative); Expense and Asset accounts carry debit balances. Net profit = -(Revenue net) - (Expense net).

{semantic_block}

{few_shot_block}

Rules: output ONLY a single read-only SELECT statement, no markdown, no explanation. Never use UPDATE/INSERT/DELETE/DDL.

Question: {question}

SQL:"""

MAX_FEW_SHOT = 5
MAX_RESULT_ROWS = 1000


def ask(conn, question):
    sql = _rule_sql(conn, question)
    llm_used = False
    if sql is None:
        key = os.environ.get("MISTRAL_API_KEY")
        if not key:
            raise RuntimeError(
                "No rule matches this question and MISTRAL_API_KEY is not set; "
                "set it to enable free-form LLM queries.")
        # Prefer the battle-tested Vanna RAG engine when its [ai] extras are
        # installed; fall back to the built-in direct prompt.
        if vanna_engine.is_available():
            vn = vanna_engine.get_cached_engine(conn, key)
            sql = vanna_engine.generate_sql(vn, question)
        else:
            sql = _llm_sql(key, conn, question)
        llm_used = True
    sql = sql.strip().rstrip(";")
    _validate_readonly(sql)
    sql = _bound_result(sql)
    import pandas as pd
    df = pd.read_sql_query(sql, conn)
    if llm_used:
        _remember_pair(conn, question, sql)
    return sql, df


def save_custom_report(conn, name, question, sql=None):
    if sql is None:
        sql, _df = ask(conn, question)
    sql = sql.strip().rstrip(";")
    _validate_readonly(sql)
    conn.execute(
        "INSERT INTO custom_reports (name, question, sql_text) VALUES (?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET question=excluded.question, "
        "sql_text=excluded.sql_text",
        (name, question, sql))
    conn.commit()
    return sql


def run_custom_report(conn, name):
    row = conn.execute("SELECT question, sql_text FROM custom_reports WHERE name=?",
                       (name,)).fetchone()
    if not row:
        raise KeyError(f"No saved report named {name!r}")
    sql = row["sql_text"]
    _validate_readonly(sql)
    import pandas as pd
    return row["question"], sql, pd.read_sql_query(sql, conn)



def _bound_result(sql):
    """Guard against unbounded result sets: append a LIMIT when the query
    has none."""
    import re as _re
    if _re.search(r"\blimit\s+\d+\b", sql, _re.I):
        return sql
    return sql + f" LIMIT {MAX_RESULT_ROWS}"

def _remember_pair(conn, question, sql):
    conn.execute("INSERT INTO question_sql_pairs (question, sql_text) VALUES (?,?)",
                 (question, sql))
    conn.commit()


def _few_shots(conn, question):
    rows = conn.execute(
        "SELECT question, sql_text FROM question_sql_pairs "
        "WHERE question LIKE ? ORDER BY id DESC LIMIT ?",
        (f"%{_main_keyword(question)}%", MAX_FEW_SHOT)).fetchall()
    if not rows:
        rows = conn.execute(
            "SELECT question, sql_text FROM question_sql_pairs "
            "ORDER BY id DESC LIMIT ?", (MAX_FEW_SHOT,)).fetchall()
    if not rows:
        return "No prior examples."
    lines = ["Previously answered questions (follow these patterns):"]
    for r in rows:
        lines.append(f"Q: {r['question']}\nSQL: {r['sql_text']}")
    return "\n".join(lines)


def _main_keyword(question):
    words = [w for w in re.findall(r"\w+", question.lower())
             if w not in ("what", "is", "the", "show", "me", "of", "for",
                          "how", "much", "in", "a", "an", "to", "and",
                          "our", "my", "by", "on", "did", "was", "were",
                          "which", "has", "have")]
    return max(words, key=len) if words else "%"


def _llm_sql(api_key, conn, question):
    definitions = semantic.load_definitions()
    prompt = SCHEMA_PROMPT.format(
        question=question,
        semantic_block=semantic.prompt_block(definitions),
        few_shot_block=_few_shots(conn, question))
    body = json.dumps({
        "model": "mistral-small-latest",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(
        "https://api.mistral.ai/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"]["content"].strip()


def _validate_readonly(sql):
    stripped = re.sub(r"--.*?\n", " ", sql).strip().lower()
    if not re.match(r"^with\b|^select\b", stripped):
        raise ValueError("Only SELECT/WITH queries are allowed.")
    for kw in ("insert", "update", "delete", "drop", "alter", "create",
               "attach", "pragma"):
        if re.search(rf"\b{kw}\b", stripped):
            raise ValueError(f"Disallowed keyword in generated SQL: {kw}")


def _rule_sql(conn, question):
    q = question.lower().strip()

    d = semantic.match_term(question, semantic.load_definitions())
    if d:
        return d["example_sql"]

    if "trial balance" in q:
        return """SELECT a.code, a.name, a.type,
                SUM(l.debit) AS debit, SUM(l.credit) AS credit,
                SUM(l.debit - l.credit) AS balance
                FROM journal_lines l JOIN accounts a ON a.code = l.account_code
                GROUP BY a.code, a.name, a.type ORDER BY a.code"""
    if re.search(r"\b(profit|p&l|pnl|income statement)\b", q):
        return """SELECT a.type, a.code, a.name,
                SUM(l.debit - l.credit) AS net
                FROM journal_lines l JOIN accounts a ON a.code = l.account_code
                WHERE a.type IN ('Revenue','Expense')
                GROUP BY a.type, a.code, a.name ORDER BY a.type, a.code"""
    if "balance sheet" in q:
        return """SELECT a.type, a.code, a.name,
                SUM(l.debit - l.credit) AS balance
                FROM journal_lines l JOIN accounts a ON a.code = l.account_code
                WHERE a.type IN ('Asset','Liability','Equity')
                GROUP BY a.type, a.code, a.name ORDER BY a.type, a.code"""
    m = re.search(r"(?:month|monthly)[^.]*(revenue|sales|expense)", q)
    if m:
        kind = "Revenue" if m.group(1) in ("revenue", "sales") else "Expense"
        return f"""SELECT substr(e.entry_date,1,7) AS month,
                SUM(l.debit - l.credit) AS net
                FROM journal_lines l
                JOIN journal_entries e ON e.id = l.entry_id
                JOIN accounts a ON a.code = l.account_code
                WHERE a.type = '{kind}'
                GROUP BY month ORDER BY month"""
    m = re.search(r"top\s+(\d+)\s+expense", q)
    if m:
        return f"""SELECT a.name AS account, SUM(l.debit - l.credit) AS amount
                FROM journal_lines l JOIN accounts a ON a.code = l.account_code
                WHERE a.type = 'Expense'
                GROUP BY a.name ORDER BY amount DESC LIMIT {m.group(1)}"""
    m = re.search(r"balance (?:of|for) (.+)", q)
    if m:
        acct = m.group(1).strip().strip("?\"'").replace("'", "''")
        return f"""SELECT SUM(l.debit - l.credit) AS balance
                FROM journal_lines l JOIN accounts a ON a.code = l.account_code
                WHERE a.name LIKE '%{acct}%' OR a.code LIKE '%{acct}%'"""
    return None
