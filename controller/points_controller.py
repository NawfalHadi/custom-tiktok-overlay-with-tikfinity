from utils.db import db_connection, get_today_top_viewers, get_top_viewers

TOP_ALL_TIME = 3
TOP_TODAY = 5


def get_all_time_top(limit=TOP_ALL_TIME):
    """Sang Satria Sedunia: top viewers by total points from tb_stats."""
    with db_connection() as conn:
        return get_top_viewers(conn, limit)


def get_today_top(limit=TOP_TODAY):
    """Prajurit Hari Ini: top viewers by points earned today from tb_daily_points."""
    with db_connection() as conn:
        return get_today_top_viewers(conn, limit)


def get_leaderboards():
    """Both boards in one dict, ready to send to the overlay."""
    with db_connection() as conn:
        return {
            "all_time": get_top_viewers(conn, TOP_ALL_TIME),
            "today": get_today_top_viewers(conn, TOP_TODAY),
        }
