from database import engine
from database.models import BaseModel
from database.migrations import apply_migrations


async def initialize_database():
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
        await apply_migrations(connection)
