"""Load the policy corpus using the backend environment and psycopg 3."""
import json
import math
import os
from pathlib import Path
import re
from urllib.request import Request, urlopen


POLICIES = Path(__file__).resolve().parents[1] / "data" / "policies"


def sections(path):
    title, *parts = re.split(r"^## (.+)$", path.read_text(encoding="utf-8"), flags=re.M)
    title = title.strip().removeprefix("# ")
    for heading, body in zip(parts[::2], parts[1::2]):
        yield path.stem, title, heading.strip(), body.strip()


def embed(text):
    request = Request(
        os.environ["SUPABASE_URL"].rstrip("/") + "/functions/v1/embed",
        data=json.dumps({"text": text}).encode(),
        headers={"apikey": os.environ["SUPABASE_KEY"], "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=60) as response:
        vector = json.load(response)["embedding"]
    if len(vector) != 384 or not all(math.isfinite(x) for x in vector):
        raise ValueError("Expected a finite 384-dimensional embedding")
    return json.dumps(vector)


def main():
    import psycopg

    rows = []
    for path in sorted(POLICIES.glob("*.md")):
        for doc_id, title, heading, body in sections(path):
            date = "2026-12-01" if doc_id == "addendum-2026-12-01" else None
            vector = embed("\n".join((title, heading, body)))
            rows.append((doc_id, title, heading, body, date, vector))
    if not rows:
        raise ValueError("No policy sections found")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.cursor() as cur:
        cur.execute("set local search_path = public, extensions")
        cur.execute("lock table public.policy_chunks in share row exclusive mode")
        cur.execute("delete from public.policy_chunks")
        cur.executemany(
            """insert into public.policy_chunks
               (doc_id, doc_title, section, body, effective_date, embedding)
               values (%s, %s, %s, %s, %s, %s::vector)""", rows
        )
    print(f"Loaded {len(rows)} policy sections")


if __name__ == "__main__":
    main()
