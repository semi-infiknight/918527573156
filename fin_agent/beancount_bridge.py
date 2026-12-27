"""Battle-tested accounting validation via beancount (https://beancount.github.io/).

Instead of hand-rolled balance checks, we convert the SQLite journal into
beancount's plain-text ledger format and run it through beancount's loader —
a decade-hardened double-entry accounting engine that flags unbalanced
transactions, unknown accounts, and malformed entries.

beancount is imported lazily so the app works without it (falls back to a
simple SQL balance check).
"""
import re

try:
    from beancount import loader as _bc_loader
    BEANCOUNT_AVAILABLE = True
except ImportError:
    _bc_loader = None
    BEANCOUNT_AVAILABLE = False

TYPE_MAP = {
    "Asset": "Assets",
    "Liability": "Liabilities",
    "Equity": "Equity",
    "Revenue": "Income",
    "Expense": "Expenses",
}

CURRENCY = "INR"


def _account_name(code, name, type_):
    comp = re.sub(r"[^A-Za-z0-9-]+", "-", f"{code}-{name or ''}").strip("-")
    comp = re.sub(r"-+$", "", comp) or code
    return f"{TYPE_MAP.get(type_, 'Expenses')}:{comp}"


def journal_to_ledger(conn):
    """Render the journal as a beancount plain-text ledger."""
    accounts = {r["code"]: (r["name"], r["type"])
                 for r in conn.execute("SELECT code, name, type FROM accounts")}
    lines = []
    for code, (name, type_) in accounts.items():
        lines.append(f"1970-01-01 open {_account_name(code, name, type_)}")
    entries = conn.execute(
        "SELECT id, entry_date, memo FROM journal_entries ORDER BY entry_date, id")
    for e in entries:
        memo = (e["memo"] or "").replace('"', "'")
        lines.append(f'\n{e["entry_date"]} * "{memo}"')
        for l in conn.execute(
                "SELECT account_code, debit, credit FROM journal_lines WHERE entry_id = ?",
                (e["id"],)):
            name, type_ = accounts.get(l["account_code"], (l["account_code"], "Expense"))
            acct = _account_name(l["account_code"], name, type_)
            if l["debit"]:
                lines.append(f"  {acct}  {l['debit']:.2f} {CURRENCY}")
            if l["credit"]:
                lines.append(f"  {acct}  -{l['credit']:.2f} {CURRENCY}")
    return "\n".join(lines) + "\n"


def validate(conn):
    """Return (ok, errors) using beancount's battle-tested loader when
    installed; otherwise fall back to a simple SQL balance check."""
    if BEANCOUNT_AVAILABLE:
        ledger = journal_to_ledger(conn)
        _entries, errors, _opts = _bc_loader.load_string(ledger)
        return (len(errors) == 0), [e.message for e in errors]
    bad = conn.execute(
        "SELECT e.id, e.entry_date FROM journal_entries e JOIN journal_lines l "
        "ON l.entry_id = e.id GROUP BY e.id "
        "HAVING ABS(SUM(l.debit) - SUM(l.credit)) > 0.005").fetchall()
    return (len(bad) == 0), [f"unbalanced entry id={r['id']} ({r['entry_date']})"
                             for r in bad]
