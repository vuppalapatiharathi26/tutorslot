import asyncio
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db

router = APIRouter(tags=["health"])
logger = logging.getLogger("tutorslot.health")


async def _check(name: str, fn) -> bool:
    try:
        await asyncio.wait_for(fn(), timeout=3)
        return True
    except Exception as exc:  # noqa: BLE001
        detail = str(exc) or repr(exc)
        logger.warning(
            "readiness check failed: check=%s error=%s",
            name,
            detail,
        )
        return False


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request, session: AsyncSession = Depends(get_db)):
    postgres, mongo, redis = await asyncio.gather(
        _check("postgres", lambda: session.execute(text("SELECT 1"))),
        _check("mongo", lambda: request.app.state.mongo.admin.command("ping")),
        _check("redis", lambda: request.app.state.redis.ping()),
    )
    checks = {"postgres": postgres, "mongo": mongo, "redis": redis}
    all_ok = all(checks.values())
    body = {
        "status": "ready" if all_ok else "unavailable",
        "checks": {name: "ok" if ok else "fail" for name, ok in checks.items()},
    }
    return JSONResponse(status_code=200 if all_ok else 503, content=body)