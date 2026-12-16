import os
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from pymongo import MongoClient, TEXT
from pymongo.write_concern import WriteConcern


class Storage:
    def __init__(self):
        self.postgres_url = os.environ["POSTGRES_URL"]
        self.mongo = MongoClient(os.environ["MONGO_URL"], serverSelectionTimeoutMS=5000)
        database = self.mongo[os.getenv("MONGO_DATABASE", "docuvault")]
        self.contents = database.get_collection("contents", write_concern=WriteConcern("majority"))

    def connect(self):
        return psycopg.connect(self.postgres_url, row_factory=dict_row, connect_timeout=5)

    def initialize(self):
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(514799216)")
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        self.contents.create_index(
            [("title", TEXT), ("body", TEXT)], name="document_text", default_language="none"
        )

    def check(self):
        with self.connect() as db:
            db.execute("SELECT 1")
        self.mongo.admin.command("ping")

    def save_revision(self, title: str, body: str) -> UUID:
        revision = uuid4()
        self.contents.insert_one({"_id": str(revision), "title": title, "body": body})
        return revision

    def read_body(self, revision: UUID) -> str | None:
        content = self.contents.find_one({"_id": str(revision)}, {"body": 1})
        return content["body"] if content is not None else None

    def search_revisions(self, query: str, revisions: list[UUID]) -> set[UUID]:
        matches = self.contents.find(
            {"_id": {"$in": [str(revision) for revision in revisions]}, "$text": {"$search": query}},
            {"_id": 1},
        )
        return {UUID(match["_id"]) for match in matches}
