def run_migration(connection):
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_viewers_username_nocase
        ON tb_viewers (LOWER(username))
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_viewers_email
        ON tb_viewers (email)
        WHERE email IS NOT NULL AND email != ''
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_stats_points_desc
        ON tb_stats (points DESC)
        """
    )
