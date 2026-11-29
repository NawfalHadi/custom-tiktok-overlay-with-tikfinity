def run_migration(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS tb_daily_points (
            day TEXT NOT NULL,
            id_viewer INTEGER NOT NULL,
            points INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, id_viewer),
            FOREIGN KEY (id_viewer) REFERENCES tb_viewers(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_daily_points_day_pts
        ON tb_daily_points (day, points DESC)
        """
    )
