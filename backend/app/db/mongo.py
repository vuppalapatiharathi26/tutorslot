from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings


def create_mongo_client() -> AsyncIOMotorClient:
    return AsyncIOMotorClient(settings.MONGO_URL, serverSelectionTimeoutMS=3000)


def get_mongo_db(client: AsyncIOMotorClient):
    return client[settings.MONGO_DB]