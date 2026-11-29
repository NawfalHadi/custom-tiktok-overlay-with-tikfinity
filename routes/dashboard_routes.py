import logging
import sqlite3

from flask import Blueprint, jsonify, redirect, render_template, request, session

from controller.admin_controller import (
    add_points_to_viewer,
    create_role,
    get_admin_viewers_data,
    toggle_viewer_membership,
    update_viewer_role,
)
from utils.auth import role_required, roles_allowed
from utils.db import db_connection

logger = logging.getLogger(__name__)

dashboard_bp = Blueprint("dashboard", __name__)


def _load_user_profile(user_id):
    with db_connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT v.username, v.email, v.profile_picture_url, COALESCE(s.points, 0) AS points
            FROM tb_viewers v
            LEFT JOIN tb_stats s ON v.id = s.id_viewer
            WHERE v.id = ?
            """,
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def _render_dashboard(template):
    if "user_id" not in session:
        return redirect("/login")

    user = _load_user_profile(session["user_id"])
    if not user:
        session.clear()
        return redirect("/login")

    return render_template(template, user=user)


@dashboard_bp.route("/dashboard")
def get_profile():
    return _render_dashboard("dashboard/profiles.html")


@dashboard_bp.route("/dashboard/alerting")
def dashboard_alerting():
    return _render_dashboard("dashboard/alerting.html")


# --- ADMIN ROUTES (Role 1 Only) ---

@dashboard_bp.route("/admin/control")
@roles_allowed(1)
def admin_control_panel():
    """Renders the admin control panel template (admin-panel.html)."""
    return render_template("controls/admin-panel.html")


@dashboard_bp.route("/api/admin/viewers", methods=["GET"])
@role_required(1)
def api_get_viewers():
    """Paginated, sorted, and filtered viewers list (Admin only)."""
    result = get_admin_viewers_data(request.args)
    return jsonify(result)


# --- MODERATOR ROUTES (Role 1 & 2) ---

@dashboard_bp.route("/moderator/control")
@roles_allowed(1, 2)
def moderator_control_panel():
    """Renders the moderator panel (mod-panel.html)."""
    return render_template("controls/mod-panel.html")


@dashboard_bp.route("/api/moderator/viewers", methods=["GET"])
@role_required(1, 2)
def api_moderator_viewers():
    """Read-only viewers list for the moderator panel (Admin + Moderator)."""
    return jsonify(get_admin_viewers_data(request.args))


# --- MUTATION ROUTES (Role 1 Only) ---

@dashboard_bp.route("/api/admin/viewers/<int:viewer_id>/role", methods=["POST"])
@role_required(1)
def api_update_role(viewer_id):
    """Update a viewer's role (Role 1 only)."""
    data = request.get_json(silent=True) or {}
    role_id = data.get("role_id")
    try:
        update_viewer_role(viewer_id, role_id)
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Invalid role_id"}), 400
    return jsonify({"success": True, "message": "Role berhasil diperbarui!"})


@dashboard_bp.route("/api/admin/viewers/<int:viewer_id>/toggle-member", methods=["POST"])
@role_required(1)
def api_toggle_member(viewer_id):
    """Toggle a viewer's membership status (Role 1 only)."""
    is_member = toggle_viewer_membership(viewer_id)
    return jsonify({"success": True, "is_member": is_member})


@dashboard_bp.route("/api/admin/viewers/<int:viewer_id>/add-points", methods=["POST"])
@role_required(1)
def api_add_points(viewer_id):
    """Add points to a viewer (Role 1 only)."""
    data = request.get_json(silent=True) or {}
    try:
        points = int(data.get("points", 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Nilai poin tidak valid!"}), 400

    if points <= 0:
        return jsonify({"success": False, "message": "Poin harus lebih dari 0!"}), 400

    add_points_to_viewer(viewer_id, points)
    return jsonify({"success": True, "message": "Poin berhasil ditambahkan!"})


@dashboard_bp.route("/api/admin/roles", methods=["POST"])
@role_required(1)
def api_create_role():
    """Create a new role in tb_roles (Role 1 only)."""
    data = request.get_json(silent=True) or {}
    role_name = (data.get("role_name") or "").strip()
    if not role_name:
        return jsonify({"success": False, "error": "Nama role wajib diisi!"}), 400

    try:
        create_role(role_name)
        return jsonify({"success": True, "message": f"Role '{role_name}' berhasil dibuat!"})
    except sqlite3.IntegrityError:
        return jsonify({"success": False, "error": "Role sudah ada!"}), 409
    except Exception:
        logger.exception("Failed to create role '%s'", role_name)
        return jsonify({"success": False, "error": "Gagal membuat role."}), 500
