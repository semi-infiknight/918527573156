import os


class Config:
    def __init__(self, env=None):
        env = env if env is not None else os.environ
        self.db_path = env.get("FIN_AGENT_DB", "finledger.db")
        self.api_key = env.get("FIN_AGENT_API_KEY", "")
        self.mistral_api_key = env.get("MISTRAL_API_KEY", "")
        self.max_upload_mb = int(env.get("FIN_AGENT_MAX_UPLOAD_MB", "20"))
        self.export_dir = env.get("FIN_AGENT_EXPORT_DIR", "exports")
        self.rate_limit = int(env.get("FIN_AGENT_RATE_LIMIT", "60"))
        self.cors_origins = [o.strip() for o in
                             env.get("FIN_AGENT_CORS_ORIGINS", "").split(",")
                             if o.strip()]


config = Config()
