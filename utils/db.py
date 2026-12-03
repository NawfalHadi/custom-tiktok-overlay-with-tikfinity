from contextlib import contextmanager
from datetime import datetime
import sqlite3

from utils.config import DB_PATH, MEMBER_POINT_MULTIPLIER


@contextmanager
def db_connection(db_path=None):
    """Open a SQLite connection with foreign keys & busy timeout, commit on success, roll back on error."""
    target_path = db_path or DB_PATH
    conn = sqlite3.connect(str(target_path), timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def find_viewer(connection, username):
    """Return (id, last_daily_claim, is_member) or None. Case-insensitive."""
    return connection.execute(
        """
        SELECT v.id, v.last_daily_claim, EXISTS(
            SELECT 1 FROM tb_members AS m WHERE m.id_viewer = v.id
        )
        FROM tb_viewers AS v
        WHERE LOWER(v.username) = LOWER(?)
        """,
        (username,),
    ).fetchone()


def find_viewer_detail(connection, username):
    """Return (id, username, profile_picture_url, points) or None. Case-insensitive."""
    return connection.execute(
        """
        SELECT v.id, v.username, v.profile_picture_url, COALESCE(s.points, 0)
        FROM tb_viewers AS v
        LEFT JOIN tb_stats AS s ON v.id = s.id_viewer
        WHERE LOWER(v.username) = LOWER(?)
        """,
        (username,),
    ).fetchone()


def create_viewer(connection, username, profile_url=""):
    """Insert a viewer and their stats row. Returns the new viewer id."""
    cursor = connection.execute(
        "INSERT INTO tb_viewers (username, profile_picture_url) VALUES (?, ?)",
        (username, profile_url),
    )
    viewer_id = cursor.lastrowid
    connection.execute(
        "INSERT OR IGNORE INTO tb_stats (id_viewer, points) VALUES (?, ?)",
        (viewer_id, 0),
    )
    return viewer_id


def get_or_create_viewer(connection, username, profile_url=""):
    """Return (id, last_daily_claim, is_member), creating the viewer + stats row if absent."""
    viewer = find_viewer(connection, username)
    if viewer is not None:
        return viewer

    try:
        create_viewer(connection, username, profile_url)
    except sqlite3.IntegrityError:
        # Another thread inserted the same username concurrently.
        pass
    return find_viewer(connection, username)


def update_profile_picture_viewer(connection, username, new_profile_url):
    """Update a viewer's profile picture at most once per day."""
    cursor = connection.execute(
        """
        UPDATE tb_stats
        SET last_refresh_picture = CURRENT_TIMESTAMP
        WHERE id_viewer = (
            SELECT id FROM tb_viewers WHERE LOWER(username) = LOWER(?)
        )
        AND (
            last_refresh_picture IS NULL
            OR last_refresh_picture <= datetime('now', '-1 day')
        )
        """,
        (username,),
    )
    if cursor.rowcount == 0:
        return False

    connection.execute(
        "UPDATE tb_viewers SET profile_picture_url = ? WHERE LOWER(username) = LOWER(?)",
        (new_profile_url, username),
    )
    return True


def add_member(connection, viewer_id):
    """Add a viewer to tb_members. Returns True if a row was inserted."""
    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO tb_members (id_viewer, joined_at)
        VALUES (?, CURRENT_TIMESTAMP)
        """,
        (viewer_id,),
    )
    return cursor.rowcount > 0


def member_multiplier(is_member):
    if not is_member:
        return 1.0
    from utils.settings import get_setting
    return float(get_setting("member_point_multiplier", MEMBER_POINT_MULTIPLIER))


def add_points(connection, viewer_id, points):
    """Add points to a viewer's all-time total in tb_stats."""
    connection.execute(
        """
        INSERT INTO tb_stats (id_viewer, points) VALUES (?, ?)
        ON CONFLICT(id_viewer) DO UPDATE SET points = points + excluded.points
        """,
        (viewer_id, points),
    )


def add_daily_points(connection, viewer_id, points, day=None):
    """Add points to a viewer's daily tally in tb_daily_points."""
    if points <= 0:
        return
    target_day = day or datetime.now().strftime("%Y-%m-%d")
    connection.execute(
        """
        INSERT INTO tb_daily_points (day, id_viewer, points) VALUES (?, ?, ?)
        ON CONFLICT(day, id_viewer) DO UPDATE SET points = points + excluded.points
        """,
        (target_day, viewer_id, points),
    )


def get_top_viewers(connection, limit=3):
    """Return the top viewers by all-time points from tb_stats."""
    rows = connection.execute(
        """
        SELECT v.username, v.profile_picture_url, s.points
        FROM tb_stats AS s
        JOIN tb_viewers AS v ON v.id = s.id_viewer
        ORDER BY s.points DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {"rank": i + 1, "username": r[0], "avatar": r[1] or "", "points": r[2]}
        for i, r in enumerate(rows)
    ]


def get_today_top_viewers(connection, limit=5, day=None):
    """Return today's top viewers by points with avatars in a single indexed JOIN."""
    target_day = day or datetime.now().strftime("%Y-%m-%d")
    rows = connection.execute(
        """
        SELECT v.username, v.profile_picture_url, d.points
        FROM tb_daily_points AS d
        JOIN tb_viewers AS v ON v.id = d.id_viewer
        WHERE d.day = ?
        ORDER BY d.points DESC
        LIMIT ?
        """,
        (target_day, limit),
    ).fetchall()
    return [
        {"rank": i + 1, "username": r[0], "avatar": r[1] or "", "points": r[2]}
        for i, r in enumerate(rows)
    ]


def get_leaderboards(all_time_limit=3, today_limit=5):
    """Return both all-time and today leaderboards in one dict for overlays."""
    with db_connection() as conn:
        return {
            "all_time": get_top_viewers(conn, all_time_limit),
            "today": get_today_top_viewers(conn, today_limit),
        }
