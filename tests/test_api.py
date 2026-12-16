import time
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure

from docuvault import documents
from docuvault.auth import create_account
from docuvault.main import app
from docuvault.storage import Storage

PASSWORD = "example-test-password"


@pytest.fixture(scope="module")
def api():
    storage = Storage()
    try:
        deadline = time.monotonic() + 40
        while True:
            try:
                storage.check()
                break
            except (psycopg.OperationalError, ConnectionFailure):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)
    finally:
        storage.mongo.close()
    with TestClient(app) as client:
        yield client


def register(api, prefix):
    username = f"{prefix}-{uuid4().hex[:12]}"
    response = api.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert response.status_code == 201
    assert response.json()["role"] == "reader"
    return username


def login(api, username):
    response = api.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return response.json()


def authorization(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_refresh_rotates_and_logout_revokes(api):
    username = register(api, "auth")
    tokens = login(api, username)
    refresh = {"refresh_token": tokens["refresh_token"]}
    new_tokens = api.post("/auth/refresh", json=refresh)
    assert new_tokens.status_code == 200
    assert api.post("/auth/refresh", json=refresh).status_code == 401
    assert api.get("/auth/me", headers=authorization(new_tokens.json())).json()["username"] == username
    assert api.get(
        "/auth/me", headers={"Authorization": f"Bearer {new_tokens.json()['refresh_token']}"}
    ).status_code == 401
    logout = {"refresh_token": new_tokens.json()["refresh_token"]}
    assert api.post("/auth/logout", json=logout).status_code == 204
    assert api.post("/auth/refresh", json=logout).status_code == 401


def test_document_workflow_and_access(api, monkeypatch):
    monkeypatch.setattr(documents, "SEARCH_BATCH_SIZE", 2)
    owner = register(api, "owner")
    reader = register(api, "reader")
    admin = f"admin-{uuid4().hex[:12]}"
    with app.state.storage.connect() as db:
        create_account(db, admin, PASSWORD, "admin")
    administrator = authorization(login(api, admin))
    owner_headers = authorization(login(api, owner))
    reader_headers = authorization(login(api, reader))
    category = f"test-{uuid4().hex}"
    payload = {"title": "Смета", "category": category, "body": "проектирование"}
    assert api.post("/documents", headers=owner_headers, json=payload).status_code == 403
    assert api.patch(
        f"/accounts/{owner}/role", headers=administrator, json={"role": "editor"}
    ).status_code == 200
    created = api.post("/documents", headers=owner_headers, json=payload)
    assert created.status_code == 201
    document_id = created.json()["id"]
    path = f"/documents/{document_id}"
    grant = f"{path}/readers/{reader}"
    query = {"q": "проектирование", "category": category}
    assert api.get(path, headers=reader_headers).status_code == 404
    assert api.get("/documents", headers=reader_headers, params=query).json()["items"] == []
    assert api.put(grant, headers=owner_headers).status_code == 204
    assert api.put(grant, headers=owner_headers).status_code == 204
    assert api.get(path, headers=reader_headers).json()["body"] == payload["body"]
    hits = api.get("/documents", headers=reader_headers, params=query).json()["items"]
    assert [item["id"] for item in hits] == [document_id]
    assert "body" not in hits[0]
    assert api.put(path, headers=reader_headers, json=payload).status_code == 403

    second = api.post("/documents", headers=owner_headers, json=payload).json()["id"]
    unrelated = {**payload, "body": "комплектация"}
    for _ in range(2):
        assert api.post("/documents", headers=owner_headers, json=unrelated).status_code == 201
    params = {**query, "limit": 1}
    page = api.get("/documents", headers=owner_headers, params=params).json()
    assert [item["id"] for item in page["items"]] == [second]
    next_page = api.get(
        "/documents", headers=owner_headers, params={**params, "cursor": page["next_cursor"]}
    ).json()
    assert [item["id"] for item in next_page["items"]] == [document_id]
    assert next_page["next_cursor"] is None

    updated = {**payload, "body": "согласование"}
    assert api.put(path, headers=owner_headers, json=updated).json()["body"] == updated["body"]
    assert api.get("/documents", headers=reader_headers, params=query).json()["items"] == []
    assert api.delete(grant, headers=owner_headers).status_code == 204
    assert api.get(path, headers=reader_headers).status_code == 404
    assert api.delete(path, headers=administrator).status_code == 204
    assert api.get(path, headers=owner_headers).status_code == 404
