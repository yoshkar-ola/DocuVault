from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg.errors import UniqueViolation
from pwdlib import PasswordHash

from .dependencies import StorageDep
from .models import Account, Credentials, RefreshRequest, RoleChange, TokenPair, Username

router = APIRouter(tags=["accounts"])
passwords = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)
ISSUER = "docuvault"


def unauthorized():
    return HTTPException(401, "Invalid credentials or token", headers={"WWW-Authenticate": "Bearer"})


def decode_token(secret: str, token: str, kind: str) -> tuple[UUID, UUID]:
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"],
            issuer=ISSUER, options={"require": ["sub", "exp", "iat", "jti", "kind", "iss"]},
        )
        if claims["kind"] != kind:
            raise ValueError("Unexpected token type")
        return UUID(claims["sub"]), UUID(claims["jti"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized() from None


def create_account(db, username, password, role):
    return db.execute(
        """INSERT INTO accounts (id, username, password_hash, role)
           VALUES (%s, %s, %s, %s) RETURNING id, username, role""",
        (uuid4(), username, passwords.hash(password), role),
    ).fetchone()


def issue_pair(db, secret, account_id):
    now = datetime.now(timezone.utc)
    refresh_id = uuid4()
    refresh_expiry = now + timedelta(days=7)
    db.execute(
        "INSERT INTO refresh_sessions (id, account_id, expires_at) VALUES (%s, %s, %s)",
        (refresh_id, account_id, refresh_expiry),
    )

    def encode(kind, token_id, expiration):
        return jwt.encode(
            {"sub": str(account_id), "jti": str(token_id), "kind": kind,
             "iat": now, "exp": expiration, "iss": ISSUER},
            secret, algorithm="HS256",
        )

    return TokenPair(
        access_token=encode("access", uuid4(), now + timedelta(minutes=15)),
        refresh_token=encode("refresh", refresh_id, refresh_expiry),
    )


def current_account(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    storage: StorageDep,
) -> Account:
    if credentials is None:
        raise unauthorized()
    account_id, _ = decode_token(request.app.state.jwt_secret, credentials.credentials, "access")
    with storage.connect() as db:
        account = db.execute(
            "SELECT id, username, role FROM accounts WHERE id = %s", (account_id,)
        ).fetchone()
    if account is None:
        raise unauthorized()
    return Account.model_validate(account)


CurrentAccount = Annotated[Account, Depends(current_account)]


@router.post("/auth/register", response_model=Account, status_code=201)
def register(payload: Credentials, storage: StorageDep):
    try:
        with storage.connect() as db:
            return create_account(db, payload.username, payload.password, "reader")
    except UniqueViolation:
        raise HTTPException(409, "Username already registered") from None


@router.post("/auth/login", response_model=TokenPair)
def login(payload: Credentials, request: Request, response: Response, storage: StorageDep):
    with storage.connect() as db:
        account = db.execute(
            "SELECT id, password_hash FROM accounts WHERE username = %s", (payload.username,)
        ).fetchone()
        stored_hash = account["password_hash"] if account else request.app.state.dummy_hash
        if not passwords.verify(payload.password, stored_hash) or account is None:
            raise unauthorized()
        response.headers["Cache-Control"] = "no-store"
        return issue_pair(db, request.app.state.jwt_secret, account["id"])


@router.post("/auth/refresh", response_model=TokenPair)
def refresh(payload: RefreshRequest, request: Request, response: Response, storage: StorageDep):
    account_id, session_id = decode_token(request.app.state.jwt_secret, payload.refresh_token, "refresh")
    with storage.connect() as db:
        session = db.execute(
            """DELETE FROM refresh_sessions
               WHERE id = %s AND account_id = %s AND expires_at > now() RETURNING id""",
            (session_id, account_id),
        ).fetchone()
        if session is None:
            raise unauthorized()
        response.headers["Cache-Control"] = "no-store"
        return issue_pair(db, request.app.state.jwt_secret, account_id)


@router.post("/auth/logout", status_code=204)
def logout(payload: RefreshRequest, request: Request, storage: StorageDep):
    account_id, session_id = decode_token(request.app.state.jwt_secret, payload.refresh_token, "refresh")
    with storage.connect() as db:
        db.execute(
            "DELETE FROM refresh_sessions WHERE id = %s AND account_id = %s",
            (session_id, account_id),
        )


@router.get("/auth/me", response_model=Account)
def profile(account: CurrentAccount):
    return account


@router.patch("/accounts/{username}/role", response_model=Account)
def update_role(username: Username, payload: RoleChange, storage: StorageDep, account: CurrentAccount):
    if account.role != "admin":
        raise HTTPException(403, "Administrator role required")
    with storage.connect() as db:
        target = db.execute(
            """UPDATE accounts SET role = %s WHERE username = %s AND role <> 'admin'
               RETURNING id, username, role""",
            (payload.role, username),
        ).fetchone()
        if target is None:
            raise HTTPException(404, "Editable account not found")
        return target
