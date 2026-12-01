from contextlib import closing
import importlib.util
import logging
from pathlib import Path
import sqlite3
import sys

logger = logging.getLogger(__name__)

_IS_FROZEN = getattr(sys, "frozen", False)
_APP_DIR = (
    Path(sys.executable).resolve().parent
    if _IS_FROZEN
    else Path(__file__).resolve().parent.parent
)
_BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", _APP_DIR))

DB_PATH = _APP_DIR / "datas" / "viewers.db"
BASE_DIR = _BUNDLE_DIR / "datas"


def initialize_database(db_path=None):
    target_path = Path(db_path) if db_path is not None else DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(str(target_path), timeout=10.0)) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")

        # 1. Create the tracking table first
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tb_migrate (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tb_name TEXT NOT NULL,
                migration_file TEXT NOT NULL UNIQUE,
                migrated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.commit()

        # 2. List all migration files and their corresponding table names
        migrations = [
            ("tb_viewers", "migrate_tb_viewers.py"),
            ("tb_members", "migrate_tb_members.py"),
            ("tb_stats", "migrate_tb_stats.py"),
            ("tb_viewers_alter_daily", "migrate_alter_tb_stats.py"),
            ("tb_roles", "migrate_tb_roles.py"),
            ("tb_viewers_alter_roles", "migrate_alter_tb_roles_viewer.py"),
            ("tb_history", "migrate_tb_history.py"),
            ("tb_stats_alter_refresh_pic", "migrate_alter_tb_stats_refresh_pic.py"),
            ("tb_indexes", "migrate_indexes.py"),
            ("tb_daily_points", "migrate_tb_daily_points.py"),
            ("tb_pending_registrations", "migrate_tb_pending_registrations.py"),
        ]

        for tb_name, migration_file in migrations:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT 1 FROM tb_migrate WHERE migration_file = ?",
                (migration_file,),
            )
            if cursor.fetchone():
                logger.debug("Skipping (already migrated): %s", migration_file)
                continue

            file_path = BASE_DIR / migration_file
            if not file_path.exists():
                logger.warning("Migration file '%s' not found.", migration_file)
                continue

            logger.info("Applying migration: %s for '%s'...", migration_file, tb_name)
            spec = importlib.util.spec_from_file_location(migration_file[:-3], file_path)
            migration_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration_module)

            if not hasattr(migration_module, "run_migration"):
                raise AttributeError(
                    f"Migration file '{migration_file}' must contain a 'run_migration(connection)' function."
                )

            migration_module.run_migration(connection)
            connection.execute(
                "INSERT INTO tb_migrate (tb_name, migration_file) VALUES (?, ?)",
                (tb_name, migration_file),
            )
            connection.commit()
            logger.info("Successfully migrated and logged: %s", migration_file)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    initialize_database()
