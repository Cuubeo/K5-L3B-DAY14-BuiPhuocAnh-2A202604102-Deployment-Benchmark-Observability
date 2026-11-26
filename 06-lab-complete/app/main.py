"""
Production AI Agent — Part 6 Final Project.

Kiểm tra:  python check_production_ready.py
"""
import json
import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth import verify_api_key
from app.config import settings
from app.cost_guard import check_budget, estimate_tokens, record_cost
from app.rate_limiter import check_rate_limit
from app.redis_client import r, redis_healthy
from utils.mock_llm import ask as llm_ask


# ── Structured logging (tiêu chí 10): mỗi dòng log là 1 JSON object ──
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "lvl": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "extra_fields", {}))
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


def _setup_logging() -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    log = logging.getLogger("agent")
    log.handlers = [handler]
    log.setLevel(settings.log_level)
    log.propagate = False
    return log


logger = _setup_logging()


def log_event(event: str, level: int = logging.INFO, **fields) -> None:
    logger.log(level, event, extra={"extra_fields": fields})


# ── Graceful shutdown (tiêu chí 11) ──
# Uvicorn tự xử lý SIGTERM: ngừng nhận kết nối mới, chờ request đang chạy xong, rồi chạy
# phần sau `yield` của lifespan. Không tự đăng ký signal handler để khỏi đè handler của uvicorn.
@asynccontextmanager
async def lifespan(_: FastAPI):
    log_event("startup", environment=settings.environment,
              redis_ok=redis_healthy(), rate_limit_per_minute=settings.rate_limit_per_minute)
    yield
    log_event("graceful_shutdown", reason="SIGTERM received: stopped accepting new requests, in-flight requests drained, closing Redis")
    try:
        r.close()
    except Exception:
        pass


app = FastAPI(title="Production AI Agent", lifespan=lifespan)


@app.middleware("http")
async def access_log(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log_event("request_failed", logging.ERROR, path=request.url.path,
                  method=request.method, request_id=request_id)
        raise
    response.headers["X-Request-ID"] = request_id
    log_event("request", path=request.url.path, method=request.method,
              status=response.status_code, request_id=request_id,
              ms=round((time.perf_counter() - start) * 1000, 1))
    return response


# ── Xử lý lỗi: mã lỗi rõ ràng, không lộ stack trace ──
@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"error": "invalid_request", "details": errors})


@app.exception_handler(redis.RedisError)
async def redis_error(_: Request, exc: redis.RedisError):
    log_event("redis_unavailable", logging.ERROR, error=type(exc).__name__)
    return JSONResponse(status_code=503, content={"error": "service_unavailable",
                                                  "detail": "Backing store unavailable, retry later"})


@app.exception_handler(Exception)
async def unhandled_error(_: Request, exc: Exception):
    log_event("unhandled_error", logging.ERROR, error=type(exc).__name__)
    return JSONResponse(status_code=500, content={"error": "internal_error"})


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    user_id: str | None = Field(default=None, max_length=100)


@app.get("/")
def root():
    return {"service": "production-ai-agent", "endpoints": ["/health", "/ready", "POST /ask"]}


@app.get("/health")
def health():
    """Liveness: process còn sống → 200, không phụ thuộc Redis."""
    return {"status": "ok", "environment": settings.environment}


@app.get("/ready")
def ready():
    """Readiness: chỉ nhận traffic khi Redis kết nối được."""
    if not redis_healthy():
        return JSONResponse(status_code=503, content={"status": "not_ready", "redis": "down"})
    return {"status": "ready", "redis": "ok"}


@app.post("/ask")
def ask(body: AskRequest, api_key: str = Depends(verify_api_key)):
    check_rate_limit(api_key)          # 429
    check_budget()                     # 402
    answer = llm_ask(body.question)
    cost = record_cost(estimate_tokens(body.question), estimate_tokens(answer))
    log_event("llm_call", user_id=body.user_id, cost_usd=round(cost, 8))
    return {"question": body.question, "answer": answer}
