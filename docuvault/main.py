import os
from contextlib import asynccontextmanager
from secrets import token_urlsafe

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from pymongo.errors import ConnectionFailure

from . import auth, documents
from .dependencies import StorageDep
from .storage import Storage


@asynccontextmanager
async def lifespan(app):
    secret = os.environ["JWT_SECRET"]
    if len(secret.encode()) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 bytes")
    storage = Storage()
    try:
        await run_in_threadpool(storage.initialize)
        app.state.storage = storage
        app.state.jwt_secret = secret
        app.state.dummy_hash = await run_in_threadpool(auth.passwords.hash, token_urlsafe())
        yield
    finally:
        storage.mongo.close()


app = FastAPI(title="DocuVault", version="1.0.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(documents.router)


@app.exception_handler(OperationalError)
@app.exception_handler(ConnectionFailure)
def storage_error(request: Request, exc: Exception):
    return JSONResponse(status_code=503, content={"detail": "Storage temporarily unavailable"})


@app.get("/health/live", include_in_schema=False)
def liveness():
    return {"status": "ok"}


@app.get("/health/ready", include_in_schema=False)
def readiness(storage: StorageDep):
    storage.check()
    return {"status": "ok"}
