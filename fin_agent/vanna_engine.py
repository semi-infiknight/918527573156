"""Battle-tested NL-to-SQL via Vanna (https://vanna.ai/, open-source RAG
framework for SQL generation) instead of a hand-rolled prompt pipeline.

Vanna assembles the prompt from: schema DDL, documentation (our semantic
glossary), and past question->SQL pairs, with retrieval handled by a
ChromaDB vector store. We only use it for `generate_sql` — execution stays
in fin-agent (with our read-only guard) so there is a single audit path.

All vanna/mistralai imports are lazy: the app degrades gracefully to the
built-in rule engine when the [ai] extras are not installed.
"""
import os

from . import semantic

MISTRAL_MODEL = "mistral-small-latest"


class VannaUnavailable(RuntimeError):
    pass


def is_available():
    try:
        _import_vanna_classes()
        return True
    except ImportError:
        return False


def _import_vanna_classes():
    from vanna.legacy.chromadb import ChromaDB_VectorStore
    from vanna.legacy.mistral import Mistral as MistralFunctions
    return ChromaDB_VectorStore, MistralFunctions


def build_engine(mistral_api_key=None, persist_dir=".vanna"):
    mistral_api_key = mistral_api_key or os.environ.get("MISTRAL_API_KEY")
    if not mistral_api_key:
        raise VannaUnavailable("MISTRAL_API_KEY is not set")
    ChromaDB_VectorStore, MistralFunctions = _import_vanna_classes()

    class FinVanna(ChromaDB_VectorStore, MistralFunctions):
        pass

    vn = FinVanna(config={"path": persist_dir,
                          "api_key": mistral_api_key,
                          "model": MISTRAL_MODEL})
    return vn


def train_engine(vn, conn):
    """Train Vanna on the schema DDL, the semantic glossary, and any
    question->SQL pairs remembered so far (Vanna-style RAG training)."""
    vn.train(ddl=ddl_from_schema(conn))
    for d in semantic.load_definitions():
        vn.train(documentation=f"{d['term']}: {d['description']}")
    for r in conn.execute(
            "SELECT question, sql_text FROM question_sql_pairs ORDER BY id DESC LIMIT 100"):
        vn.train(question=r["question"], sql=r["sql_text"])
    for d in semantic.load_definitions():
        vn.train(question=f"what is our {d['term']}?",
                 sql=d["example_sql"])


def ddl_from_schema(conn):
    return ("CREATE TABLE accounts (code TEXT PRIMARY KEY, name TEXT, "
            "type TEXT); -- type in ('Asset','Liability','Equity','Revenue','Expense')\n"
            "CREATE TABLE journal_entries (id INTEGER PRIMARY KEY, entry_date TEXT, "
            "memo TEXT, source_file TEXT);\n"
            "CREATE TABLE journal_lines (id INTEGER PRIMARY KEY, entry_id INTEGER, "
            "account_code TEXT, debit REAL, credit REAL); "
            "-- join journal_lines.entry_id = journal_entries.id, "
            "journal_lines.account_code = accounts.code\n"
            "CREATE TABLE question_sql_pairs (question TEXT, sql_text TEXT);\n"
            "CREATE TABLE custom_reports (name TEXT, question TEXT, sql_text TEXT);\n"
            + "\n".join(f"-- sample: {r['code']} = {r['name']} ({r['type']})"
                        for r in conn.execute(
                            "SELECT code, name, type FROM accounts")))


def generate_sql(vn, question):
    return vn.generate_sql(question=question)


_ENGINE_CACHE = {}


def get_cached_engine(conn, mistral_api_key, persist_dir=".vanna"):
    """Build (once) and train (once per connection source) a Vanna engine."""
    cache_key = (mistral_api_key, persist_dir)
    if cache_key not in _ENGINE_CACHE:
        vn = build_engine(mistral_api_key, persist_dir)
        train_engine(vn, conn)
        _ENGINE_CACHE[cache_key] = vn
    return _ENGINE_CACHE[cache_key]
