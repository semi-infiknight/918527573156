import io
import json
import logging
import os
import re
import time
import uuid

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles

from . import agent, beancount_bridge, db, export, ingest, reports
from .config import config
from .security import RateLimiter, key_matches

logger = logging.getLogger("fin_agent")

app = FastAPI(title="fin-agent", version="0.4.0",
              description="Bookkeeping ingestion + reporting agent API")

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_limiter = RateLimiter(max_requests=config.rate_limit)


@app.middleware("http")
async def observability(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request %s %s failed [%s]",
                         request.method, request.url.path, rid)
        raise
    response.headers["X-Request-ID"] = rid
    # Standard hardening headers
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    logger.info("%s %s -> %s (%.1fms) [%s]", request.method, request.url.path,
                response.status_code, (time.monotonic() - start) * 1000, rid)
    return response


if config.cors_origins:
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins,
                        allow_methods=["*"], allow_headers=["*"])


def require_key(key: str = Depends(_api_key_header)):
    if not config.api_key:
        raise HTTPException(
            503, "API auth is disabled (FIN_AGENT_API_KEY not set); "
                 "refusing to serve. Set FIN_AGENT_API_KEY and restart.")
    if not key_matches(key, config.api_key):
        raise HTTPException(401, "Invalid or missing X-API-Key")
    if not _limiter.allow(key):
        raise HTTPException(429, "Rate limit exceeded",
                            headers={"Retry-After": str(_limiter.retry_after(key))})
    return key


def get_conn():
    conn = db.connect(config.db_path)
    try:
        yield conn
    finally:
        conn.close()


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/")


@app.get("/health")
def health():
    return {"status": "ok", "version": app.version}


@app.post("/ingest", dependencies=[Depends(require_key)])
async def ingest_files(file: UploadFile = File(...), conn=Depends(get_conn)):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".csv", ".xlsx", ".xls"):
        raise HTTPException(415, "Only .csv, .xlsx and .xls files are supported")
    data = await file.read()
    limit = config.max_upload_mb * 1024 * 1024
    if len(data) > limit:
        raise HTTPException(413, f"File exceeds {config.max_upload_mb} MB limit")
    tmp_path = os.path.join("/tmp", file.filename or "upload" + ext)
    with open(tmp_path, "wb") as f:
        f.write(data)
    try:
        result = ingest.ingest_file(conn, tmp_path)
    except ValueError as e:
        raise HTTPException(422, str(e))
    finally:
        os.remove(tmp_path)
    return result.to_dict()


@app.post("/ask", dependencies=[Depends(require_key)])
def ask(question: str = Query(..., min_length=3), conn=Depends(get_conn)):
    try:
        sql, df = agent.ask(conn, question)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        logger.exception("ask failed")
        raise HTTPException(500, f"Query failed: {e}")
    return {"sql": sql, "rows": json_rows(df)}


# NOTE: /reports/custom* routes MUST be registered before the generic
# /reports/{name} route or FastAPI would capture "custom" as a report name.
@app.get("/reports/custom", dependencies=[Depends(require_key)])
def list_custom(conn=Depends(get_conn)):
    rows = conn.execute("SELECT name, question FROM custom_reports "
                        "ORDER BY name").fetchall()
    return {"reports": [dict(r) for r in rows]}


@app.get("/reports/custom/{name}", dependencies=[Depends(require_key)])
def run_custom(name: str, format: str = "json", conn=Depends(get_conn)):
    try:
        question, sql, df = agent.run_custom_report(conn, name)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if format == "csv":
        return to_csv_stream(df)
    return {"name": name, "question": question, "sql": sql, "rows": json_rows(df)}


@app.get("/reports/{name}", dependencies=[Depends(require_key)])
def report(name: str, start: str = None, end: str = None,
           account: str = None, format: str = "json", conn=Depends(get_conn)):
    if name == "trial-balance":
        df = reports.trial_balance(conn, start, end)
        summary = None
    elif name == "pl":
        df, summary = reports.profit_and_loss(conn, start, end)
    elif name == "balance-sheet":
        df, summary = reports.balance_sheet(conn, end)
    elif name == "monthly":
        df = reports.monthly_summary(conn, start, end)
        summary = None
    elif name == "ledger":
        if not account:
            raise HTTPException(400, "ledger report requires ?account=")
        df = reports.account_ledger(conn, account, start, end)
        summary = None
    elif name == "unbalanced":
        df = reports.unbalanced_entries(conn)
        summary = None
    else:
        raise HTTPException(404, f"Unknown report: {name}")
    if format == "csv":
        return to_csv_stream(df)
    payload = {"rows": json_rows(df)}
    if summary is not None:
        payload["summary"] = json_rows(summary)
    return payload


@app.post("/reports/custom/{name}", dependencies=[Depends(require_key)])
def save_custom(name: str, body: dict, conn=Depends(get_conn)):
    question = (body or {}).get("question")
    if not question:
        raise HTTPException(400, "body must be {\"question\": \"...\"}")
    if not re.match(r"^[\w-]+$", name):
        raise HTTPException(400, "name must be alphanumeric/dash")
    try:
        sql = agent.save_custom_report(conn, name, question)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return {"name": name, "question": question, "sql": sql,
            "message": "Saved. GET /reports/custom/{name} to run it."}


@app.get("/accounts", dependencies=[Depends(require_key)])
def accounts(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
              conn=Depends(get_conn)):
    rows = conn.execute(
        "SELECT code, name, type FROM accounts ORDER BY code "
        "LIMIT ? OFFSET ?", (limit, offset)).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    return {"rows": [dict(r) for r in rows], "total": total,
            "limit": limit, "offset": offset}


@app.get("/export/pack", dependencies=[Depends(require_key)])
def export_pack(conn=Depends(get_conn)):
    return {"files": export.export_powerbi_pack(conn, config.export_dir)}


@app.get("/validate", dependencies=[Depends(require_key)])
def validate(conn=Depends(get_conn)):
    """Run the ledger through beancount's battle-tested validation engine."""
    ok, errors = beancount_bridge.validate(conn)
    return {"ok": ok,
            "engine": "beancount" if beancount_bridge.BEANCOUNT_AVAILABLE else "SQL fallback",
            "errors": errors[:100]}


@app.get("/glossary", dependencies=[Depends(require_key)])
def glossary():
    from . import semantic
    return {"terms": [d["term"] for d in semantic.load_definitions()]}


def json_rows(df):
    return json.loads(df.to_json(orient="records"))


def to_csv_stream(df):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=report.csv"})


_static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(_static_dir, exist_ok=True)
app.mount("/ui", StaticFiles(directory=_static_dir, html=True), name="ui")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
