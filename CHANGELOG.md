# Changelog

## [0.4.0] — Commercial hardening

### Added
- **Format corpus**: verified ingestion against realistic exports from
  QuickBooks, Xero, Zoho Books, Tally (TSV), Sage 50 (UK), Wave
  (`tests/test_formats.py`, `data/samples/`)
- **Atomic ingestion**: a file lands in the ledger all-or-nothing;
  failures roll back cleanly and never leave half-ingested books
- **Audit trail**: `ingest_runs` table records every ingest with status
  (ok/partial/failed), counts, and error details
- **Robust amount parsing**: `₹1,23,456.78`, `$1,500.00`, `£2,500.00`,
  `(500.00)` bracket negatives, Euro `1.234,56`, em-dash empties
- **Robust date parsing**: ISO, US `4/5/2026`, UK/India `15/04/2026`,
  `15-Apr-2026`, `20260415`, Excel serial dates; file-level day-first
  detection for ambiguous `01-04-26` style dates
- **TSV support** (`.tsv`)
- **SQL guards**: auto-`LIMIT` on unbounded queries; quote-escaping for
  user-provided account names in LIKE patterns (injection fix)
- **SQLite prod settings**: WAL journal mode, 30s busy timeout, FK enforcement
- **Secure headers** middleware; **pagination** on `/accounts`
- **Release hygiene**: Apache-2.0 `LICENSE`, `SECURITY.md`, `DEPLOYMENT.md`,
  this changelog

### Fixed
- Ingestion crash on empty debit/credit cells (object-dtype NaN) — caught by
  the QuickBooks corpus sample
- `Timestamp.strptime` NotImplementedError in date parsing
- Column alias matching is now space-insensitive (`AccountName`, `AccountType`)

## [0.3.0] — Prod-ready

- Built-in web UI at `/ui/` (chat, browser ingest, standard + custom
  reports, one-click CSV)
- Timing-safe API key checks; per-key rate limiting with Retry-After
- Request-ID + logging middleware; CORS support
- `GET /reports/custom` list endpoint; route-ordering fix
- GitHub Actions CI (py3.10–3.12, [ai] extras, Docker boot check)

## [0.2.0] — Battle-tested engines

- beancount validates the whole ledger; Vanna RAG ([ai] extra) generates SQL
- Semantic business glossary; saved custom reports; question→SQL memory
- FastAPI server with X-API-Key auth; Docker packaging; content-hash
  dedupe (idempotent re-ingests)

## [0.1.0] — Initial prototype

- CSV/Excel ingestion, SQLite double-entry ledger, standard reports,
  CLI, NL→SQL agent with read-only guard, Power BI/Tableau export pack
