import sqlite3

from flask import Blueprint, jsonify, request

from utils.auth import role_required
from utils.db import db_connection

member_bp = Blueprint("member", __name__)

MAX_MEMBERS_LIMIT = 1000


def _parse_limit(raw_limit, default=500):
    try:
        value = int(raw_limit)
    except (TypeError, ValueError):
        return default
    return min(max(1, value), MAX_MEMBERS_LIMIT)


@member_bp.route("/api/members", methods=["GET"])
def get_members():
    """Public read-only members list for OBS scenes (ending/credit) and control panel."""
    search = (request.args.get("search") or "").strip()
    sort_dir = (request.args.get("sort") or "desc").lower()
    filter_announced = request.args.get("announced", "")
    limit = _parse_limit(request.args.get("limit", 500))

    query = """
        SELECT m.id, m.id_viewer, v.username, v.profile_picture_url,
               m.is_announced, m.created_at, m.joined_at
        FROM tb_members m
        JOIN tb_viewers v ON m.id_viewer = v.id
        WHERE 1=1
    """
    params = []

    if search:
        query += " AND v.username LIKE ?"
        params.append(f"%{search}%")

    if filter_announced in ("0", "1"):
        query += " AND m.is_announced = ?"
        params.append(int(filter_announced))

    order = "ASC" if sort_dir == "asc" else "DESC"
    query += f" ORDER BY m.created_at {order} LIMIT ?"
    params.append(limit)

    with db_connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()

    return jsonify([dict(row) for row in rows])


@member_bp.route("/api/members/<int:member_id>/announce", methods=["POST"])
@role_required(1, 2)
def toggle_announce(member_id):
    data = request.get_json(silent=True) or {}
    new_status = 1 if data.get("is_announced", 1) else 0

    with db_connection() as conn:
        conn.execute(
            "UPDATE tb_members SET is_announced = ? WHERE id = ?",
            (new_status, member_id),
        )

    return jsonify({"success": True, "member_id": member_id, "is_announced": new_status})
