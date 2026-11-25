import asyncio
import logging
from sqlalchemy import text
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.security import hash_password
from app.db.session import AsyncSessionLocal, engine
logger = logging.getLogger("tutorslot.seed")
async def seed() -> None:
    settings = settings()
    email = settings.OWNER_EMAIL.strip().lower()
    async with AsyncSessionLocal() as session:
        async with session.begin():
            owner_id = (
                await session.execute(
                    text("SELECT id FROM users WHERE lower(email) = :email"),
                    {"email": email},
                )
            ).scalar_one_or_none()
            if owner_id is None:
                owner_id = (
                    await session.execute(
                        text(
                            """
                            INSERT INTO users (email, password_hash, full_name, role)
                            VALUES (:email, :pw, :name, 'org_owner')
                            RETURNING id
                            """
                        ),
                        {
                            "email": email,
                            "pw": hash_password(settings.OWNER_PASSWORD),
                            "name": settings.OWNER_NAME,
                        },
                    )
                ).scalar_one()
                logger.info("owner user created")
            else:
                logger.info("owner user already exists")
            org_id = (
                await session.execute(text("SELECT id FROM organizations LIMIT 1"))
            ).scalar_one_or_none()
            if org_id is None:
                await session.execute(
                    text(
                        """
                        INSERT INTO organizations (name, owner_id, commission_bps)
                        VALUES (:name, :owner_id, :bps)
                        """
                    ),
                    {
                        "name": settings.ORG_NAME,
                        "owner_id": owner_id,
                        "bps": settings.COMMISSION_BPS,
                    },
                )
                logger.info("organization created")
            else:
                logger.info("organization already exists")
async def main() -> None:
    setup_logging()
    try:
        await seed()
    finally:
        await engine.dispose()
if __name__ == "__main__":
    asyncio.run(main())