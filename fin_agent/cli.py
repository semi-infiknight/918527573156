import argparse
import os
import sys

from . import agent, beancount_bridge, db, export, ingest, reports


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fin-agent",
                                     description="Bookkeeping ingestion + reporting agent")
    parser.add_argument("--db", default="finledger.db")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="Ingest CSV/Excel bookkeeping exports")
    p.add_argument("files", nargs="+")

    p = sub.add_parser("ask", help="Ask a question in plain English")
    p.add_argument("question")

    p = sub.add_parser("report", help="Generate a standard report")
    p.add_argument("name", choices=["trial-balance", "pl", "balance-sheet",
                                   "monthly", "ledger", "unbalanced"])
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--account", help="account code/name for ledger report")
    p.add_argument("--out", help="output file (.csv or .xlsx)")

    p = sub.add_parser("export", help="Export Power BI/Tableau dataset pack")
    p.add_argument("--out-dir", default="exports")

    p = sub.add_parser("save-custom", help="Save a prompt-generated report under a name")
    p.add_argument("name")
    p.add_argument("question")

    p = sub.add_parser("run-custom", help="Re-run a saved custom report")
    p.add_argument("name")
    p.add_argument("--out", help="output file (.csv or .xlsx)")

    p = sub.add_parser("accounts", help="List chart of accounts")

    args = parser.parse_args(argv)
    conn = db.connect(args.db)

    if args.cmd == "ingest":
        result = ingest.ingest_paths(conn, args.files)
        print(result)
        for w in result.warnings:
            print(f"  warning: {w}", file=sys.stderr)
        # Battle-tested validation: beancount's loader when available,
        # otherwise the built-in SQL check.
        ok, errors = beancount_bridge.validate(conn)
        if not ok:
            engine = "beancount" if beancount_bridge.BEANCOUNT_AVAILABLE else "SQL fallback"
            print(f"  warning [{engine}]: books do not balance:", file=sys.stderr)
            for msg in errors[:10]:
                print(f"    - {msg}", file=sys.stderr)

    elif args.cmd == "ask":
        sql, df = agent.ask(conn, args.question)
        print(f"SQL: {sql}\n")
        print(df.to_string(index=False))

    elif args.cmd == "report":
        df, summary = _report(conn, args)
        if summary is not None:
            print(summary.to_string(index=False), "\n")
        if df is not None:
            print(df.to_string(index=False))
        if args.out:
            export.export_df(df, args.out)
            print(f"\nSaved to {args.out}")

    elif args.cmd == "export":
        paths = export.export_powerbi_pack(conn, args.out_dir)
        for name, path in paths.items():
            print(f"{name}: {path}")

    elif args.cmd == "accounts":
        for row in conn.execute("SELECT code, name, type FROM accounts ORDER BY code"):
            print(f"{row['code']:<12} {row['name']:<40} {row['type']}")

    elif args.cmd == "save-custom":
        sql = agent.save_custom_report(conn, args.name, args.question)
        print(f"Saved '{args.name}'. SQL:\n{sql}")

    elif args.cmd == "run-custom":
        question, sql, df = agent.run_custom_report(conn, args.name)
        print(f"Question: {question}\nSQL: {sql}\n")
        print(df.to_string(index=False))
        if args.out:
            export.export_df(df, args.out)
            print(f"\nSaved to {args.out}")


def _report(conn, args):
    name = args.name
    if name == "trial-balance":
        return reports.trial_balance(conn, args.start, args.end), None
    if name == "pl":
        return reports.profit_and_loss(conn, args.start, args.end)
    if name == "balance-sheet":
        return reports.balance_sheet(conn, args.end)
    if name == "monthly":
        return reports.monthly_summary(conn, args.start, args.end), None
    if name == "ledger":
        if not args.account:
            sys.exit("ledger report requires --account")
        return reports.account_ledger(conn, args.account, args.start, args.end), None
    if name == "unbalanced":
        return reports.unbalanced_entries(conn), None
    return None, None


if __name__ == "__main__":
    main()
