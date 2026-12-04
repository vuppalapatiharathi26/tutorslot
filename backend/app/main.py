import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.v1.auth import router as auth_router
from app.api.v1.bookings import router as bookings_router
from app.api.v1.onboarding import router as onboarding_router
from app.api.v1.owner import router as owner_router
from app.api.v1.payments import owner_router as owner_payments_router
from app.api.v1.payments import router as payments_router
from app.api.v1.slots import router as slots_router
from app.api.v1.tutors import router as tutors_router
from app.api.v1.webhooks import router as webhooks_router
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.logging import setup_logging
from app.db.mongo import create_mongo_client
from app.db.redis import create_redis


setup_logging()
logger = logging.getLogger("tutorslot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    mongo_client = create_mongo_client()
    redis_client = create_redis()
    app.state.mongo = mongo_client
    app.state.redis = redis_client
    try:
        yield
    finally:
        mongo_client.close()
        await redis_client.aclose()


app = FastAPI(
    title="TUTORSLOT API",
    description="TutorSlot tutoring and booking API",
    version="0.1.0",
    openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
    docs_url="/docs",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router, prefix=settings.API_V1_PREFIX)
app.include_router(bookings_router, prefix=settings.API_V1_PREFIX)
app.include_router(onboarding_router, prefix=settings.API_V1_PREFIX)
app.include_router(owner_router, prefix=settings.API_V1_PREFIX)
app.include_router(payments_router, prefix=settings.API_V1_PREFIX)
app.include_router(owner_payments_router, prefix=settings.API_V1_PREFIX)
app.include_router(tutors_router, prefix=settings.API_V1_PREFIX)
app.include_router(slots_router, prefix=settings.API_V1_PREFIX)
app.include_router(webhooks_router, prefix=settings.API_V1_PREFIX)
app.include_router(health_router)
register_error_handlers(app)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    logger.info("Request started", extra={"request_id": request_id})
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "Unhandled application error", extra={"request_id": request_id}
        )
        raise
    response.headers["X-Request-ID"] = request_id
    logger.info("Request completed", extra={"request_id": request_id})
    return response


@app.get("/")
async def root():
    return {"message": "Welcome to TutorSlot API", "status": "success"}
