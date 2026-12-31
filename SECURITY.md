# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.4.x   | ✅ |

## Reporting a Vulnerability

Please open a private security advisory on this repository
(**Security → Report a vulnerability**) or contact the maintainers directly.
Do **not** open a public issue for security problems. We aim to respond
within 72 hours.

## Security posture

- **Auth**: single API key, compared timing-safely (hash + `hmac.compare_digest`).
  The server refuses to start serving when `FIN_AGENT_API_KEY` is unset.
- **Rate limiting**: per-key sliding window (`FIN_AGENT_RATE_LIMIT`, default 60/min),
  `429` with `Retry-After`.
- **LLM-generated SQL**: validated to be a read-only single `SELECT`/`WITH`
  statement; a denylist blocks write/DDL keywords; results are bounded with
  an automatic `LIMIT`.
- **User-controlled SQL literals**: user-provided account names are
  quote-escaped before interpolation into LIKE patterns.
- **Uploads**: extension allowlist (.csv/.tsv/.xlsx/.xls), size cap
  (`FIN_AGENT_MAX_UPLOAD_MB`), atomic ingestion (all-or-nothing per file).
- **Headers**: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
  `no-store`, per-request `X-Request-ID`.
- **Network**: the Docker image binds to localhost by default; put it behind
  a TLS-terminating reverse proxy before exposing it.
- **Audit**: every ingest run is recorded in `ingest_runs` with outcome and
  error details.

## Known limitations

- The API key is shared by all users (single-tenant auth). For multi-user
  deployments, put fin-agent behind an authenticating gateway.
- Data is financial and sensitive: protect the SQLite file and backups;
  enable disk encryption on the host.
