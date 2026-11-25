from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import get_settings


def create_mongo_client() -> AsyncIOMotorClient:
    return AsyncIOMotorClient(get_settings().mongo_url, serverSelectionTimeoutMS=3000)


def get_mongo_db(client: AsyncIOMotorClient):
    return client[get_settings().mongo_db]