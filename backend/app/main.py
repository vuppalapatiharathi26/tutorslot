import logging
import uuid
from fastapi import FastAPI, Request
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.errors import register_error_handlers
from app.api.v1.auth import router as auth_router
setup_logging()
logger = logging.getLogger("tutorslot")

app = FastAPI(
    title="TUTORSLOT API",
    description="This is a simple API for TUTORSLOT application",
    version="0.1.0",
    openapi_url = f"{settings.API_V1_PREFIX}/openapi.json", docs_url = "/docs",
)
app.include_router(auth_router,
                   prefix=settings.API_V1_PREFIX,
                   )

@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    logger.info("Request started", extra={"request_id": request_id},
                )
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("Unhandled application error", extra={"request_id": request_id})
        raise
    response.headers["X-Request-ID"] = request_id
    logger.info("Request completed", extra={"request_id": request_id})
    return response

@app.get("/")
async def root():
    return {"message": "Welcome to TUTORSLOT API!",
            "status": "success"}

@app.get("/health")
async def health():
    return {"message": "API is healthy!",
            "status": "success"}