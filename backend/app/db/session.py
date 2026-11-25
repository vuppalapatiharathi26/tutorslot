from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from app.core.config import settings
engine = create_async_engine(settings.DATABASE_URL, echo=False, pool_pre_ping=True,
                             )
AsyncSessionLocal = async_sessionmaker(expire_on_commit=False, bind=engine, class_=AsyncSession,
                                       )
async def get_db():
    async with AsyncSessionLocal() as session:
        yield session

async def close_db():
    await engine.dispose()