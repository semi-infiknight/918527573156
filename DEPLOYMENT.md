# Deployment Guide

## 1. Single host (Docker, recommended)

```bash
cp .env.example .env
# EDIT .env: set a strong FIN_AGENT_API_KEY (e.g. `openssl rand -hex 32`)
docker compose up --build -d
curl http://localhost:8000/health     # {"status":"ok","version":"0.4.0"}
```

Data lives in the `ledger-data` volume; the container binds to
`127.0.0.1` only.

## 2. Exposing it to users

Put fin-agent behind a TLS-terminating reverse proxy:

```nginx
server {
    server_name fin.example.com;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header X-Request-ID $request_id;
        client_max_body_size 25m;
    }
    # TLS via certbot ...
}
```

Requirements: TLS only, no larger uploads than needed, and keep
`FIN_AGENT_API_KEY` secret per team.

## 3. Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `FIN_AGENT_API_KEY` | (none — **required**) | API key for all endpoints except `/health` and `/ui/` |
| `FIN_AGENT_DB` | `finledger.db` | SQLite path (use a volume in Docker) |
| `FIN_AGENT_EXPORT_DIR` | `exports` | Where the Power BI/Tableau pack is written |
| `FIN_AGENT_MAX_UPLOAD_MB` | `20` | Upload size cap |
| `FIN_AGENT_RATE_LIMIT` | `60` | Requests per minute per key |
| `FIN_AGENT_CORS_ORIGINS` | (empty) | Comma-separated allowed origins |
| `MISTRAL_API_KEY` | (empty) | Enables free-form NL questions via Mistral/Vanna |

## 4. Backups

The whole ledger is one file. SQLite in WAL mode: back up with

```bash
sqlite3 /data/finledger.db ".backup '/backup/finledger-$(date +%F).db'"
```

or snapshot the Docker volume nightly. Verify restores quarterly.

## 5. Power BI / Tableau

`GET /export/pack` (or `fin-agent export`) writes `flat_ledger.csv`,
`accounts.csv`, `monthly_summary.csv`. Point Power BI/Tableau at those
files — or connect directly to the SQLite database for live data.
The `exports/` directory is git-ignored; mount or copy it to your BI host.

## 6. Health & monitoring

- `GET /health` — liveness (no auth), returns the version
- `GET /validate` — beancount validation of the books (auth required)
- Logs are JSON-free single-line, with request IDs; ship them anywhere
- CI runs on every push (`.github/workflows/ci.yml`)

## 7. Upgrading

Pull, `docker compose up --build -d`. Schema migrations are automatic
(lightweight, additive). Take a backup first — always.
