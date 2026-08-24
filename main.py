"""FastAPI entry point: uvicorn main:app"""
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import jobs, recognition
from app.api import router
from app.errors import DecimerError, ServiceBusy
from app.logging_setup import logger


def _warmup() -> None:
    try:
        recognition.load()
    except Exception:
        logger.exception("warmup failed; the first request will retry the load")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # load in the background so the port binds immediately; /readyz reports progress
    threading.Thread(target=_warmup, daemon=True, name="decimer-warmup").start()
    jobs.start_worker()
    yield


app = FastAPI(
    title="DECIMER SMILES API",
    description="Chemical structure images to SMILES, with per-token confidence and RDKit properties.",
    version="2.2.0",
    lifespan=lifespan,
)
app.include_router(router)


def _envelope(status_code: int, code: str, message: str, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


@app.exception_handler(DecimerError)
async def _handle_decimer_error(request: Request, exc: DecimerError):
    headers = {"Retry-After": "10"} if isinstance(exc, ServiceBusy) else None
    return _envelope(exc.status_code, exc.code, exc.message, headers)


@app.exception_handler(StarletteHTTPException)
async def _handle_http_error(request: Request, exc: StarletteHTTPException):
    code = "not_found" if exc.status_code == 404 else "http_error"
    return _envelope(exc.status_code, code, str(exc.detail),
                     getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def _handle_validation_error(request: Request, exc: RequestValidationError):
    return _envelope(422, "invalid_request", str(exc.errors()))


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception):
    # never leak internals to the caller; the traceback goes to the log
    logger.exception("unhandled error")
    return _envelope(500, "internal_error", "internal error")
