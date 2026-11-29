def run_migration(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS tb_pending_registrations (
            verify_code TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            password TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_pending_reg_expires
        ON tb_pending_registrations (expires_at)
        """
    )
