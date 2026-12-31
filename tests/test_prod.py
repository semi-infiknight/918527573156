import os
import unittest

from fastapi.testclient import TestClient

from fin_agent import db, ingest
from fin_agent.config import Config
from fin_agent import server
from fin_agent.security import RateLimiter, key_matches

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class SecurityTest(unittest.TestCase):
    def test_key_matches(self):
        self.assertTrue(key_matches("abc", "abc"))
        self.assertFalse(key_matches("abc", "abd"))
        self.assertFalse(key_matches("", "abc"))
        self.assertFalse(key_matches("abc", ""))

    def test_rate_limiter(self):
        rl = RateLimiter(max_requests=3, window_seconds=60)
        self.assertTrue(rl.allow("k"))
        self.assertTrue(rl.allow("k"))
        self.assertTrue(rl.allow("k"))
        self.assertFalse(rl.allow("k"))
        self.assertTrue(rl.allow("other"))


class ProdAPITest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_prod.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        server.config = Config({"FIN_AGENT_DB": self.db_path,
                                "FIN_AGENT_API_KEY": "test-key",
                                "FIN_AGENT_RATE_LIMIT": "5"})
        server._limiter = RateLimiter(max_requests=5, window_seconds=60)
        self.client = TestClient(server.app)
        conn = db.connect(self.db_path)
        ingest.ingest_file(conn, SAMPLE)
        conn.close()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_root_redirects_to_ui(self):
        r = self.client.get("/", follow_redirects=False)
        self.assertEqual(r.status_code, 307)
        self.assertEqual(r.headers["location"], "/ui/")

    def test_ui_served(self):
        r = self.client.get("/ui/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("fin-agent", r.text)
        self.assertIn("Ask about your books", r.text)

    def test_rate_limit_enforced(self):
        hdr = {"X-API-Key": "test-key"}
        codes = [self.client.get("/accounts", headers=hdr).status_code
                 for _ in range(7)]
        self.assertIn(429, codes)
        r = self.client.get("/accounts", headers=hdr)
        if r.status_code == 429:
            self.assertIn("Retry-After", r.headers)

    def test_request_id_header(self):
        r = self.client.get("/health")
        self.assertIn("X-Request-ID", r.headers)

    def test_custom_report_list_and_route_precedence(self):
        hdr = {"X-API-Key": "test-key"}
        r = self.client.post("/reports/custom/cash-now",
                             json={"question": "what is our cash position?"},
                             headers=hdr)
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/reports/custom", headers=hdr)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["reports"][0]["name"], "cash-now")
        r = self.client.get("/reports/custom/cash-now", headers=hdr)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["rows"] == [])

    def test_health_has_version(self):
        r = self.client.get("/health")
        self.assertIn("version", r.json())


if __name__ == "__main__":
    unittest.main()
