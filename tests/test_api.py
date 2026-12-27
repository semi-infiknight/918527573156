import os
import unittest

from fastapi.testclient import TestClient

from fin_agent import db, ingest
from fin_agent.config import Config
from fin_agent import server

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class APITest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_api.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        server.config = Config({"FIN_AGENT_DB": self.db_path,
                                "FIN_AGENT_API_KEY": "test-key"})
        self.client = TestClient(server.app)
        conn = db.connect(self.db_path)
        ingest.ingest_file(conn, SAMPLE)
        conn.close()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_health_open(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)

    def test_auth_required(self):
        r = self.client.get("/accounts")
        self.assertEqual(r.status_code, 401)
        r = self.client.get("/accounts", headers={"X-API-Key": "wrong"})
        self.assertEqual(r.status_code, 401)

    def test_accounts(self):
        r = self.client.get("/accounts", headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(r.json()["rows"]), 0)

    def test_ask(self):
        r = self.client.post("/ask?question=trial%20balance",
                             headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn("sql", body)
        self.assertGreater(len(body["rows"]), 0)

    def test_report_csv(self):
        r = self.client.get("/reports/trial-balance?format=csv",
                            headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("debit", r.text)

    def test_report_unknown(self):
        r = self.client.get("/reports/nope",
                            headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 404)

    def test_ingest_upload_and_dedupe(self):
        with open(SAMPLE, "rb") as f:
            r = self.client.post("/ingest",
                                 files={"file": ("general_journal.csv", f, "text/csv")},
                                 headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 200)
        self.assertGreater(r.json()["duplicates"], 0)
        self.assertEqual(r.json()["lines"], 0)

    def test_ingest_rejects_bad_type(self):
        r = self.client.post("/ingest",
                             files={"file": ("x.txt", b"data", "text/plain")},
                             headers={"X-API-Key": "test-key"})
        self.assertEqual(r.status_code, 415)


if __name__ == "__main__":
    unittest.main()
