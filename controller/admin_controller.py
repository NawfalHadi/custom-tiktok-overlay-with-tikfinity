import math

from utils.db import add_daily_points, add_points, db_connection

MAX_PER_PAGE = 100


def _parse_positive_int(raw_value, default, minimum=1, maximum=None):
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return default
    if value < minimum:
        return minimum
    if maximum is not None and value > maximum:
        return maximum
    return value


def get_admin_viewers_data(request_args):
    """
    Fetches paginated, sorted, and filtered viewer data from viewers.db
    without exposing password hashes.
    """
    page = _parse_positive_int(request_args.get("page", 1), default=1, minimum=1)
    per_page = _parse_positive_int(
        request_args.get("per_page", 10),
        default=10,
        minimum=1,
        maximum=MAX_PER_PAGE,
    )
    search = (request_args.get("search") or "").strip()
    sort_by = request_args.get("sort_by", "created_at")
    sort_dir = (request_args.get("sort_dir") or "desc").lower()

    filter_unowned = request_args.get("unowned_only", "0")
    filter_member = request_args.get("member_only", "all")

    valid_sorts = {
        "id": "v.id",
        "username": "v.username",
        "email": "v.email",
        "points": "COALESCE(s.points, 0)",
        "created_at": "v.created_at",
        "joined_at": "m.joined_at",
    }
    order_column = valid_sorts.get(sort_by, "v.created_at")
    order_direction = "ASC" if sort_dir == "asc" else "DESC"

    base_query = """
        FROM tb_viewers v
        LEFT JOIN tb_stats s ON v.id = s.id_viewer
        LEFT JOIN tb_members m ON v.id = m.id_viewer
        LEFT JOIN tb_roles r ON v.id_role = r.id
        WHERE 1=1
    """
    params = []

    if search:
        base_query += " AND (v.username LIKE ? OR v.email LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    if filter_unowned == "1":
        base_query += " AND (v.email IS NULL OR v.password IS NULL OR v.email = '')"

    if filter_member == "yes":
        base_query += " AND m.id IS NOT NULL"
    elif filter_member == "no":
        base_query += " AND m.id IS NULL"

    with db_connection() as conn:
        conn.row_factory = lambda cursor, row: {
            col[0]: row[idx] for idx, col in enumerate(cursor.description)
        }
        cursor = conn.cursor()

        cursor.execute(f"SELECT COUNT(DISTINCT v.id) AS total {base_query}", params)
        count_row = cursor.fetchone()
        total_items = count_row["total"] if count_row else 0
        total_pages = math.ceil(total_items / per_page) if total_items > 0 else 1

        offset = (page - 1) * per_page
        data_sql = f"""
            SELECT
                v.id,
                v.username,
                v.email,
                v.profile_picture_url,
                v.created_at,
                COALESCE(s.points, 0) AS points,
                CASE WHEN m.id IS NOT NULL THEN 1 ELSE 0 END AS is_member,
                m.id AS member_id,
                m.is_announced,
                m.joined_at,
                CASE WHEN (v.email IS NULL OR v.email = '' OR v.password IS NULL) THEN 1 ELSE 0 END AS is_unowned,
                COALESCE(r.roles_name, 'Viewer') AS role_name,
                v.id_role
            {base_query}
            ORDER BY {order_column} {order_direction}
            LIMIT ? OFFSET ?
        """
        cursor.execute(data_sql, params + [per_page, offset])
        rows = cursor.fetchall()

        cursor.execute("SELECT id, roles_name FROM tb_roles ORDER BY id ASC")
        roles = cursor.fetchall()

    return {
        "data": rows,
        "roles": roles,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total_items": total_items,
            "total_pages": total_pages,
        },
    }


def update_viewer_role(viewer_id, role_id):
    """Updates viewer role ID (None clears role back to default Viewer)."""
    normalized_role = None if role_id in ("", None) else int(role_id)
    with db_connection() as conn:
        conn.execute(
            "UPDATE tb_viewers SET id_role = ? WHERE id = ?",
            (normalized_role, viewer_id),
        )


def toggle_viewer_membership(viewer_id):
    """Toggles viewer membership in tb_members."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM tb_members WHERE id_viewer = ?", (viewer_id,))
        existing = cursor.fetchone()
        if existing:
            conn.execute("DELETE FROM tb_members WHERE id_viewer = ?", (viewer_id,))
            return False
        conn.execute(
            "INSERT INTO tb_members (id_viewer, is_announced, joined_at) VALUES (?, 0, CURRENT_TIMESTAMP)",
            (viewer_id,),
        )
        return True


def add_points_to_viewer(viewer_id, points):
    """Adds points to a specific viewer's all-time and daily totals."""
    with db_connection() as conn:
        add_points(conn, viewer_id, points)
        add_daily_points(conn, viewer_id, points)


def create_role(role_name):
    """Inserts a new role into tb_roles."""
    with db_connection() as conn:
        conn.execute("INSERT INTO tb_roles (roles_name) VALUES (?)", (role_name,))
