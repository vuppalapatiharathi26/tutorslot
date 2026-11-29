import asyncio
import argparse
import logging

from sqlalchemy import text

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.security import hash_password
from app.db.session import AsyncSessionLocal, engine


logger = logging.getLogger("tutorslot.seed")


async def seed(reset_password: bool = False) -> None:
    email = settings.OWNER_EMAIL.strip().lower()
    async with AsyncSessionLocal() as session:
        async with session.begin():
            organization = (
                await session.execute(
                    text("SELECT id, owner_id FROM organizations LIMIT 1")
                )
            ).mappings().one_or_none()

            owner = (
                await session.execute(
                    text("""
                        SELECT id, email, full_name, role
                        FROM users
                        WHERE id = :owner_id
                    """),
                    {"owner_id": organization["owner_id"]} if organization else {
                        "owner_id": None
                    },
                )
            ).mappings().one_or_none() if organization else None

            configured_owner = (
                await session.execute(
                    text("SELECT id, role FROM users WHERE lower(email) = :email"),
                    {"email": email},
                )
            ).mappings().one_or_none()

            if organization and owner is None:
                raise ValueError(
                    "The existing organization references a missing owner account; "
                    "repair its owner_id before running this command"
                )
            if organization and owner["role"] != "org_owner":
                raise ValueError(
                    "The existing organization's owner account does not have the "
                    "org_owner role"
                )
            if (
                organization
                and configured_owner is not None
                and configured_owner["id"] != owner["id"]
            ):
                raise ValueError(
                    "OWNER_EMAIL belongs to a different account than the existing "
                    "organization owner; refusing to transfer ownership"
                )

            if organization:
                owner_id = owner["id"]
                if reset_password:
                    await session.execute(
                        text("""
                            UPDATE users
                            SET password_hash = :password_hash,
                                is_active = TRUE
                            WHERE id = :owner_id
                        """),
                        {
                            "password_hash": hash_password(settings.OWNER_PASSWORD),
                            "owner_id": owner_id,
                        },
                    )
                    logger.info(
                        "password reset for existing organization owner; log in as %s",
                        owner["email"],
                    )
                elif configured_owner is None:
                    raise ValueError(
                        "The existing organization belongs to a different email "
                        "than OWNER_EMAIL. Set OWNER_EMAIL to the existing owner, "
                        "or rerun with --reset-password to reset that owner's "
                        "password without transferring ownership."
                    )
                else:
                    logger.info("organization owner already exists: %s", owner["email"])
            else:
                configured_owner = (
                    await session.execute(
                        text(
                            "SELECT id, role FROM users WHERE lower(email) = :email"
                        ),
                        {"email": email},
                    )
                ).mappings().one_or_none()

                if configured_owner is None:
                    owner_id = (
                        await session.execute(
                            text("""
                                INSERT INTO users (
                                    email, password_hash, full_name, role
                                )
                                VALUES (
                                    :email, :password_hash, :full_name, 'org_owner'
                                )
                                RETURNING id
                            """),
                            {
                                "email": email,
                                "password_hash": hash_password(settings.OWNER_PASSWORD),
                                "full_name": settings.OWNER_NAME,
                            },
                        )
                    ).scalar_one()
                    logger.info("owner user created: %s", email)
                elif configured_owner["role"] != "org_owner":
                    raise ValueError(
                        "OWNER_EMAIL belongs to an account that is not an organization owner"
                    )
                else:
                    owner_id = configured_owner["id"]
                    if reset_password:
                        await session.execute(
                            text("""
                                UPDATE users
                                SET password_hash = :password_hash,
                                    full_name = :full_name,
                                    is_active = TRUE
                                WHERE id = :owner_id
                            """),
                            {
                                "password_hash": hash_password(settings.OWNER_PASSWORD),
                                "full_name": settings.OWNER_NAME,
                                "owner_id": owner_id,
                            },
                        )
                        logger.info("owner password reset from local configuration")
                    else:
                        logger.info("owner user already exists: %s", email)

            if organization is None:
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
            elif organization["owner_id"] == owner_id:
                logger.info("organization already exists")


async def main(reset_password: bool = False) -> None:
    setup_logging()
    try:
        await seed(reset_password=reset_password)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create or verify the TutorSlot owner account.")
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Reset the existing owner password to OWNER_PASSWORD from .env.",
    )
    arguments = parser.parse_args()
    asyncio.run(main(reset_password=arguments.reset_password))