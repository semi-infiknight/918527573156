import os
import unittest

from fin_agent import agent, beancount_bridge, db, ingest, vanna_engine

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "data", "samples",
                      "general_journal.csv")


class BeancountBridgeTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_bc.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = db.connect(self.db_path)
        ingest.ingest_file(self.conn, SAMPLE)

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_beancount_installed(self):
        self.assertTrue(beancount_bridge.BEANCOUNT_AVAILABLE,
                        "beancount should be installed for battle-tested validation")

    def test_balanced_books_pass(self):
        ok, errors = beancount_bridge.validate(self.conn)
        self.assertTrue(ok, f"unexpected errors: {errors}")

    def test_unbalanced_entry_caught_by_beancount(self):
        cur = self.conn.execute(
            "INSERT INTO journal_entries (entry_date, memo) VALUES ('2026-07-01','solo')")
        self.conn.execute(
            "INSERT INTO journal_lines (entry_id, account_code, debit, credit) "
            "VALUES (?,?,?,?)", (cur.lastrowid, "1000", 999.0, 0))
        self.conn.commit()
        ok, errors = beancount_bridge.validate(self.conn)
        self.assertFalse(ok)
        self.assertTrue(any("balance" in e.lower() for e in errors),
                        f"expected balance error, got: {errors}")

    def test_ledger_text_renders(self):
        ledger = beancount_bridge.journal_to_ledger(self.conn)
        self.assertIn("open Assets:", ledger)
        self.assertIn("open Income:", ledger)


class VannaEngineTest(unittest.TestCase):
    def setUp(self):
        self.db_path = "test_vn.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = db.connect(self.db_path)
        ingest.ingest_file(self.conn, SAMPLE)

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_ddl_from_schema(self):
        ddl = vanna_engine.ddl_from_schema(self.conn)
        self.assertIn("journal_lines", ddl)
        self.assertIn("1000", ddl)

    def test_imports(self):
        # In an environment with the [ai] extras, the vanna classes import.
        try:
            ChromaDB_VectorStore, MistralFunctions = vanna_engine._import_vanna_classes()
            self.assertTrue(callable(ChromaDB_VectorStore))
            self.assertTrue(callable(MistralFunctions))
        except ImportError:
            self.skipTest("vanna [ai] extras not installed")

    def test_build_engine_requires_key(self):
        os.environ.pop("MISTRAL_API_KEY", None)
        with self.assertRaises(vanna_engine.VannaUnavailable):
            vanna_engine.build_engine()


if __name__ == "__main__":
    unittest.main()
