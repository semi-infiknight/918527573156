# fin-agent — Bookkeeping Ingestion + Reporting Agent

A self-hosted agent that ingests a company's raw bookkeeping data into a
validated double-entry ledger, then lets business users:

**Verified import formats**: QuickBooks, Xero, Zoho Books, Tally, Sage 50
(UK), Wave — CSV, TSV, and Excel; US/UK/Indian date formats; ₹/$/€/£
amounts, bracket negatives, Indian digit grouping. See the format corpus
in `tests/test_formats.py`.

Docs: [DEPLOYMENT.md](DEPLOYMENT.md) · [SECURITY.md](SECURITY.md) ·
[CHANGELOG.md](CHANGELOG.md) · Apache-2.0 [LICENSE](LICENSE)

- **Use a built-in web UI** — chat with your books from a browser (`/ui/`), no CLI needed
- **Ask questions in plain English** (`ask "top 5 expense accounts"`)
- **Generate standard reports** — trial balance, P&L, balance sheet, monthly summary, account ledger
- **Save custom reports from a prompt** and re-run/export them anytime
- **Export a clean flat dataset** that Power BI / Tableau can connect to directly

Production features: API-key auth (timing-safe), per-key rate limiting,
request-ID observability middleware, idempotent deduped ingestion,
beancount-powered validation, Docker packaging, and CI on every push.

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

## How it works

```
CSV/Excel exports ──▶ ingest (flexible column mapping, double-entry normalization)
                              │
                              ▼
                   SQLite ledger (accounts / journal_entries / journal_lines / raw_records)
                       │                    │                    │
                       ▼                    ▼                    ▼
                standard reports      NL → SQL agent        flat dataset export
                                              (deterministic rules first,   ──▶ Power BI / Tableau
                                               Mistral API for free-form
                                               questions, read-only guarded)
```

## Install

```bash
pip install -r requirements.txt
```

Or run in Docker (API server, persistent volume, API-key required):

```bash
cp .env.example .env   # set FIN_AGENT_API_KEY
docker compose up --build -d
curl http://localhost:8000/health
```

## Web UI (no CLI needed)

Start the server, open `http://localhost:8000/`, and you get a chat + reports UI:

- **Chat pane** — ask questions in plain English, answers render as tables with the SQL used
- **Ingest** — upload CSV/Excel straight from the browser (re-uploads skip duplicates)
- **Standard reports** — trial balance / P&L / balance sheet / monthly / unbalanced with date filters, one-click CSV
- **Custom reports** — type a prompt, name it, save it, re-run it forever

The UI asks for the API key once (stored in the browser only) — any business user can use it without training.

## REST API (prod surface)

The FastAPI server (`fin_agent/server.py`) exposes the same functionality over HTTP,
authenticated with `X-API-Key` (set `FIN_AGENT_API_KEY`; the server refuses to serve if unset):

| Endpoint | Method | Purpose |
|---|---|---|
| `/health` | GET | Liveness (no auth) |
| `/ingest` | POST | Multipart file upload (.csv/.xlsx/.xls, ≤20 MB); content-hash dedupe makes re-uploads idempotent |
| `/ask?question=...` | POST | NL question → guarded read-only SQL → JSON rows |
| `/reports/{name}` | GET | `trial-balance` / `pl` / `balance-sheet` / `monthly` / `ledger`; `?format=csv` for a downloadable file; `?start` / `?end` / `?account` filters |
| `/accounts` | GET | Chart of accounts |
| `/export/pack` | GET | Write the Power BI / Tableau dataset pack to `FIN_AGENT_EXPORT_DIR` |

```bash
# start locally
uvicorn fin_agent.server:app --host 127.0.0.1 --port 8000

# use it
curl -H "X-API-Key: $KEY" -F file=@journal.csv http://localhost:8000/ingest
curl -H "X-API-Key: $KEY" "http://localhost:8000/ask?question=top%203%20expense%20accounts"
curl -H "X-API-Key: $KEY" "http://localhost:8000/reports/pl?start=2026-04-01&format=csv" -o pl.csv
```

Ingestion is idempotent: every journal line is content-hashed (`source|date|memo|account|debit|credit`),
and re-ingesting the same file skips duplicates and returns a report
(`entries`, `lines`, `duplicates`, per-row `warnings`).

## CLI

```bash
# 1. Ingest raw bookkeeping exports (all sheets of an .xlsx, or .csv files)
python -m fin_agent.cli --db finledger.db ingest data/samples/general_journal.csv

# 2. Ask questions in plain English
python -m fin_agent.cli ask "show me the trial balance"
python -m fin_agent.cli ask "monthly revenue"
python -m fin_agent.cli ask "top 5 expense accounts"
python -m fin_agent.cli ask "balance of Accounts Receivable"

# 3. Standard reports (optionally with date ranges, exportable)
python -m fin_agent.cli report pl --start 2026-04-01 --end 2026-06-30
python -m fin_agent.cli report balance-sheet --end 2026-06-30
python -m fin_agent.cli report ledger --account 1000
python -m fin_agent.cli report trial-balance --out tb.xlsx

# 4. Export a Power BI / Tableau dataset pack
python -m fin_agent.cli export --out-dir exports
```

Free-form questions (beyond the built-in rules) use the Mistral API:

```bash
export MISTRAL_API_KEY=...
python -m fin_agent.cli ask "which month had the highest travel spend?"
```

Generated SQL is validated to be a read-only `SELECT` before execution.

## Power BI / Tableau integration

`fin_agent.cli export` writes:

| File | Contents |
|---|---|
| `flat_ledger.csv` | One row per journal line, with date, account, type, debit/credit, net amount |
| `accounts.csv` | Chart of accounts |
| `monthly_summary.csv` | Monthly totals by account type |

Connect Power BI (`Get Data → Text/CSV`) or Tableau (`Connect → Text file`)
to these files — or point either tool straight at the SQLite database. This is
also the natural hook for a "build a custom report from a prompt" flow: the
agent can write a custom SQL query, execute it, and drop the result as a new
CSV for the BI tool to pick up.

## Ingestion mapping

Columns are auto-detected via common aliases (`date/entry date/posting date`,
`account code/ledger code`, `debit/dr`, `credit/cr`, `memo/narration/description`,
`type/account type/group`, ...). Files with a single `amount` column are
converted to debit/credit by sign. Unknown account types default to Expense
and can be corrected later via `accounts` table.

## Built on battle-tested open-source engines

Where a hardened open-source engine exists, fin-agent uses it directly instead of reinventing:

| Concern | Battle-tested engine | Integration |
|---|---|---|
| **Double-entry validation** — the whole ledger is rendered to plain-text format and run through **[beancount](https://beancount.github.io/)**'s loader (a decade-hardened accounting engine): unbalanced transactions, unknown accounts and malformed entries are flagged by beancount itself. Falls back to a SQL check if beancount is absent. | beancount | `fin_agent/beancount_bridge.py`, `GET /validate`, warning after every CLI ingest |
| **NL → SQL generation** — when the `[ai]` extras are installed, free-form questions go through **[Vanna](https://github.com/vanna-ai/vanna)**'s RAG framework (ChromaDB retrieval over schema DDL, business glossary docs, and question→SQL pairs) instead of a hand-rolled prompt. Generated SQL still passes fin-agent's read-only guard, and execution stays local. | Vanna + ChromaDB + official `mistralai` client | `fin_agent/vanna_engine.py`, used by `ask` and custom reports |
| **Ingestion** — CSV/Excel parsing via **pandas/openpyxl** (ubiquitous, battle-tested) with flexible column aliasing | pandas, openpyxl | `fin_agent/ingest.py` |
| **HTTP surface** — **FastAPI** (pydantic-validated), served by **uvicorn** | FastAPI, uvicorn | `fin_agent/server.py` |
| **Serving/deploys** — Docker image with a persistent volume | Docker | `Dockerfile`, `docker-compose.yml` |

Install the AI extras for the Vanna engine: `pip install fin-agent[ai]` (or `pip install vanna chromadb "mistralai>=1,<2"`).
Without them, `ask` answers glossary/rule questions deterministically and falls back to the direct Mistral prompt with `MISTRAL_API_KEY`.

Also borrowed as *patterns* (no runtime dep): semantic layer / business glossary (WrenAI-style) in `semantic.json`, saved custom reports from a prompt, and hledger-style strict post-ingest balance discipline.

## Tests

```bash
python -m unittest discover tests
```

## Roadmap (beyond prototype)

- Cloud API server (FastAPI) + Postgres backing the same schema
- Direct Power BI / Tableau REST pushes (push datasets / Hyper API) instead of file drops
- Multi-company, multi-currency, versioned ingests with dedupe
- Chunked embeddings over `raw_records` for "what did we pay X for?" style questions
