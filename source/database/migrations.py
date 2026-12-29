from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncConnection


async def _migrate_phone_number(connection: AsyncConnection):
    columns = await connection.run_sync(
        lambda sync_connection: {
            column["name"]
            for column in inspect(sync_connection).get_columns("users")
        }
    )
    if "phone_number" not in columns:
        await connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN phone_number VARCHAR(32)"
        )
    await connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_phone_number "
        "ON users (phone_number)"
    )


async def _migrate_chat_message_references(connection: AsyncConnection):
    tables = await connection.run_sync(
        lambda sync_connection: set(inspect(sync_connection).get_table_names())
    )
    for table, kind in (("bot_screens", "screen"), ("bot_menus", "menu")):
        if table in tables:
            await connection.exec_driver_sql(
                "INSERT OR IGNORE INTO chat_messages "
                "(chat_id, user_id, kind, message_id) "
                f"SELECT chat_id, user_id, '{kind}', message_id FROM {table}"
            )


async def _migrate_daily_message_ids(connection: AsyncConnection):
    columns = await connection.run_sync(
        lambda sync: {c["name"] for c in inspect(sync).get_columns("daily_messages")}
    )
    if "message_id" not in columns:
        await connection.exec_driver_sql(
            "ALTER TABLE daily_messages ADD COLUMN message_id INTEGER"
        )


MIGRATIONS = (
    (1, _migrate_phone_number),
    (2, _migrate_chat_message_references),
    (3, _migrate_daily_message_ids),
)


async def apply_migrations(connection: AsyncConnection):
    await connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    result = await connection.exec_driver_sql(
        "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
    )
    current_version = result.scalar_one()

    for version, migration in MIGRATIONS:
        if version <= current_version:
            continue
        await migration(connection)
        await connection.exec_driver_sql(
            "INSERT INTO schema_migrations (version) VALUES (?)", (version,)
        )
