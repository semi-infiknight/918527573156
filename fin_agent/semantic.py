import json
import os

SEMANTIC_PATH = os.path.join(os.path.dirname(__file__), "semantic.json")


def load_definitions(path=None):
    with open(path or SEMANTIC_PATH) as f:
        return json.load(f)


def match_term(question, definitions):
    q = question.lower()
    for d in definitions:
        if d["term"].lower() in q:
            return d
    return None


def prompt_block(definitions):
    lines = ["Business glossary (use these definitions for these terms):"]
    for d in definitions:
        lines.append(f"- {d['term']}: {d['description']}")
        lines.append(f"  example SQL: {d['example_sql']}")
    return "\n".join(lines)
