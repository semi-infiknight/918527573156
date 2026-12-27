FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt pyproject.toml ./
COPY fin_agent ./fin_agent
RUN pip install --no-cache-dir -r requirements.txt

ENV FIN_AGENT_DB=/data/finledger.db \
    FIN_AGENT_EXPORT_DIR=/data/exports

RUN mkdir -p /data/exports
VOLUME ["/data"]

EXPOSE 8000
CMD ["uvicorn", "fin_agent.server:app", "--host", "0.0.0.0", "--port", "8000"]
