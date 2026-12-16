from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from psycopg import Connection
from psycopg.rows import DictRow

from .auth import CurrentAccount
from .dependencies import StorageDep
from .models import Account, Document, DocumentInput, DocumentPage, Username
from .storage import Storage

router = APIRouter(prefix="/documents", tags=["documents"])
DocumentId = Annotated[int, Path(ge=1, le=2**63 - 1)]
READABLE = """(%s OR d.owner_id = %s OR EXISTS (
    SELECT 1 FROM document_readers AS r WHERE r.document_id = d.id AND r.account_id = %s
))"""


SEARCH_BATCH_SIZE = 100


def visibility(account: Account):
    return account.role == "admin", account.id, account.id


def require_editor(account: Account):
    if account.role not in {"editor", "admin"}:
        raise HTTPException(403, "Editor role required")


@contextmanager
def edit_transaction(storage: Storage, document_id: int, account: Account):
    require_editor(account)
    with storage.connect() as db:
        row = db.execute(
            "SELECT id FROM documents WHERE id = %s AND (%s OR owner_id = %s) FOR UPDATE",
            (document_id, account.role == "admin", account.id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Editable document not found")
        yield db


def load_readable_batch(
    db: Connection[DictRow],
    account: Account,
    category: str | None,
    cursor: int | None,
    batch_size: int,
) -> list[DictRow]:
    predicates = [READABLE]
    parameters = list(visibility(account))
    if category is not None:
        predicates.append("d.category = %s")
        parameters.append(category)
    if cursor is not None:
        predicates.append("d.id < %s")
        parameters.append(cursor)
    filters = " AND ".join(predicates)
    return db.execute(
        f"SELECT d.* FROM documents AS d WHERE {filters} ORDER BY d.id DESC LIMIT %s",
        (*parameters, batch_size),
    ).fetchall()


@router.post("", response_model=Document, status_code=201)
def create_document(payload: DocumentInput, storage: StorageDep, account: CurrentAccount):
    require_editor(account)
    with storage.connect() as db:
        revision = storage.save_revision(payload.title, payload.body)
        row = db.execute(
            """INSERT INTO documents (owner_id, revision, title, category)
               VALUES (%s, %s, %s, %s) RETURNING *""",
            (account.id, revision, payload.title, payload.category),
        ).fetchone()
    return {**row, "body": payload.body}


@router.get("", response_model=DocumentPage)
def list_documents(
    storage: StorageDep,
    account: CurrentAccount,
    q: Annotated[str | None, Query(min_length=1, max_length=200, pattern=r"^[^\x00]+$")] = None,
    category: Annotated[str | None, Query(min_length=1, max_length=64, pattern=r"^[^\x00]+$")] = None,
    cursor: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    items = []
    batch_size = SEARCH_BATCH_SIZE if q else limit + 1
    with storage.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        while len(items) <= limit:
            rows = load_readable_batch(db, account, category, cursor, batch_size)
            if not rows:
                break
            if q:
                matches = storage.search_revisions(q, [row["revision"] for row in rows])
                items.extend(row for row in rows if row["revision"] in matches)
            else:
                items.extend(rows)
            if len(rows) < batch_size:
                break
            cursor = rows[-1]["id"]
    page = items[:limit]
    return {"items": page, "next_cursor": page[-1]["id"] if len(items) > limit else None}


@router.get("/{document_id}", response_model=Document)
def get_document(document_id: DocumentId, storage: StorageDep, account: CurrentAccount):
    with storage.connect() as db:
        row = db.execute(
            f"SELECT d.* FROM documents AS d WHERE d.id = %s AND {READABLE}",
            (document_id, *visibility(account)),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found")
    body = storage.read_body(row["revision"])
    if body is None:
        raise HTTPException(503, "Document content unavailable")
    return {**row, "body": body}


@router.put("/{document_id}", response_model=Document)
def replace_document(
    document_id: DocumentId, payload: DocumentInput, storage: StorageDep, account: CurrentAccount,
):
    with edit_transaction(storage, document_id, account) as db:
        revision = storage.save_revision(payload.title, payload.body)
        row = db.execute(
            """UPDATE documents SET revision = %s, title = %s, category = %s, updated_at = now()
               WHERE id = %s RETURNING *""",
            (revision, payload.title, payload.category, document_id),
        ).fetchone()
    return {**row, "body": payload.body}


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: DocumentId, storage: StorageDep, account: CurrentAccount):
    with edit_transaction(storage, document_id, account) as db:
        db.execute("DELETE FROM documents WHERE id = %s", (document_id,))


@router.put("/{document_id}/readers/{username}", status_code=204)
def grant_reader(document_id: DocumentId, username: Username, storage: StorageDep, account: CurrentAccount):
    with edit_transaction(storage, document_id, account) as db:
        reader = db.execute("SELECT id FROM accounts WHERE username = %s", (username,)).fetchone()
        if reader is None:
            raise HTTPException(404, "Account not found")
        db.execute(
            "INSERT INTO document_readers VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (document_id, reader["id"]),
        )


@router.delete("/{document_id}/readers/{username}", status_code=204)
def revoke_reader(document_id: DocumentId, username: Username, storage: StorageDep, account: CurrentAccount):
    with edit_transaction(storage, document_id, account) as db:
        db.execute(
            """DELETE FROM document_readers WHERE document_id = %s
               AND account_id = (SELECT id FROM accounts WHERE username = %s)""",
            (document_id, username),
        )
