import logging
import sqlite3
import threading

from flask import Blueprint, jsonify, redirect, render_template, request, session

from background.event_dispatcher import dispatch_tiktok_event
from controller.admin_controller import (
    add_points_to_viewer,
    create_role,
    get_admin_viewers_data,
    toggle_viewer_membership,
    update_viewer_role,
)
from controller.alert_controller import (
    add_history_entry,
    calculate_message_cost,
    deduct_points,
)
from utils.auth import role_required, roles_allowed
from utils.config import ENABLE_DEV_TOOLS
from utils.db import db_connection
from utils.extensions import socketio
from utils.state import toggle_upeti_active

logger = logging.getLogger(__name__)

controls_bp = Blueprint("controls", __name__)

# Must match the transition animation length (3.6s in news-transition.html)
NEWS_TRANSITION_DURATION = 3.6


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


# --- VIEWER DASHBOARD & MESSAGE ALERTS ---

@controls_bp.route("/dashboard")
def get_profile():
    return _render_dashboard("dashboard/profiles.html")


@controls_bp.route("/dashboard/alerting")
def dashboard_alerting():
    return _render_dashboard("dashboard/alerting.html")


@controls_bp.route("/api/trigger/msg-alert", methods=["POST"])
def trigger_msg_alert():
    if "user_id" not in session:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()
    if not message:
        return jsonify({"success": False, "message": "Pesan tidak boleh kosong!"}), 400

    cost = calculate_message_cost(message)
    success, points = deduct_points(session["user_id"], cost)
    if not success:
        return jsonify({
            "success": False,
            "message": f"Poin Anda tidak cukup! Butuh {cost:,} Pts, poin Anda saat ini {points:,} Pts.",
        }), 400

    add_history_entry(session["user_id"], message)
    socketio.emit("message_alert", {
        "username": session.get("username", "Kesatria"),
        "message": message,
    })
    return jsonify({
        "success": True,
        "message": "Alert berhasil dikirim ke layar!",
        "remaining_points": points,
    }), 200


# --- CONTROL PANELS (Admin / Moderator) ---

@controls_bp.route("/control")
@roles_allowed(1, 2)
def control_panel():
    return render_template("dashboard/control.html")


@controls_bp.route("/moderator/control")
@roles_allowed(1, 2)
def moderator_control_panel():
    return render_template("controls/mod-panel.html")


@controls_bp.route("/admin/control")
@roles_allowed(1)
def admin_control_panel():
    return render_template("controls/admin-panel.html")


@controls_bp.route("/admin/news")
@roles_allowed(1)
def news_panel():
    return render_template("controls/news-panel.html")


# --- ADMIN & MODERATOR VIEWER APIS ---

@controls_bp.route("/api/admin/viewers", methods=["GET"])
@role_required(1)
def api_get_viewers():
    return jsonify(get_admin_viewers_data(request.args))


@controls_bp.route("/api/moderator/viewers", methods=["GET"])
@role_required(1, 2)
def api_moderator_viewers():
    return jsonify(get_admin_viewers_data(request.args))


@controls_bp.route("/api/admin/viewers/<int:viewer_id>/role", methods=["POST"])
@role_required(1)
def api_update_role(viewer_id):
    data = request.get_json(silent=True) or {}
    try:
        update_viewer_role(viewer_id, data.get("role_id"))
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Invalid role_id"}), 400
    return jsonify({"success": True, "message": "Role berhasil diperbarui!"})


@controls_bp.route("/api/admin/viewers/<int:viewer_id>/toggle-member", methods=["POST"])
@role_required(1)
def api_toggle_member(viewer_id):
    is_member = toggle_viewer_membership(viewer_id)
    return jsonify({"success": True, "is_member": is_member})


@controls_bp.route("/api/admin/viewers/<int:viewer_id>/add-points", methods=["POST"])
@role_required(1)
def api_add_points(viewer_id):
    data = request.get_json(silent=True) or {}
    try:
        points = int(data.get("points", 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "message": "Nilai poin tidak valid!"}), 400

    if points <= 0:
        return jsonify({"success": False, "message": "Poin harus lebih dari 0!"}), 400

    add_points_to_viewer(viewer_id, points)
    return jsonify({"success": True, "message": "Poin berhasil ditambahkan!"})


@controls_bp.route("/api/admin/roles", methods=["POST"])
@role_required(1)
def api_create_role():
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


# --- LIVE OVERLAY CONTROLS (Admin / Mod) ---

@controls_bp.route("/api/members/<int:member_id>/announce", methods=["POST"])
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


@controls_bp.route("/api/upeti/toggle", methods=["POST"])
@role_required(1, 2)
def toggle_upeti_state():
    data = request.get_json(silent=True) or {}
    requested_active = data.get("active") if "active" in data else None
    state = toggle_upeti_active(requested_active)

    socketio.emit("trigger_upeti_transition", state)
    socketio.emit("update_upeti_state", state)
    return jsonify({"success": True, "active": state["active"]})


@controls_bp.route("/breaktriger", methods=["POST"])
@role_required(1, 2)
def break_trigger():
    data = request.get_json(silent=True) or {}
    socketio.emit("trigger_transition", {
        "username": data.get("username", "UNKNOWN"),
        "avatarUrl": data.get("avatarUrl", "https://via.placeholder.com/150"),
    })
    return jsonify({"status": "success"}), 200


@controls_bp.route("/api/admin/news", methods=["POST"])
@role_required(1)
def api_submit_news():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    subtext = (data.get("subtext") or "").strip()
    transition_image = (data.get("transitionImage") or "").strip()
    overlay_image = (data.get("overlayImage") or "").strip() or None
    highlight_text = (data.get("highlightText") or "").strip()

    if not text:
        return jsonify({"success": False, "message": "News text wajib diisi!"}), 400
    if not transition_image:
        return jsonify({"success": False, "message": "Transition image wajib diisi!"}), 400

    socketio.emit("news_transition", {"image": transition_image})
    overlay_payload = {
        "text": text,
        "subtext": subtext,
        "image": overlay_image,
        "title": highlight_text,
    }
    threading.Timer(
        NEWS_TRANSITION_DURATION,
        socketio.emit,
        args=("news_overlay", overlay_payload),
    ).start()
    return jsonify({"success": True, "message": "News dikirim ke layar!"})


@controls_bp.route("/api/admin/news/hide", methods=["POST"])
@role_required(1)
def api_hide_news():
    socketio.emit("news_hide", {})
    return jsonify({"success": True, "message": "News disembunyikan."})


# --- DEV TOOLS (Admin + ENABLE_DEV_TOOLS=1 Only) ---

@controls_bp.route("/fake-api-panel")
@roles_allowed(1)
def fake_api_panel():
    if not ENABLE_DEV_TOOLS:
        return "Dev tools disabled (set ENABLE_DEV_TOOLS=1 in .env)", 403
    return render_template("controls/api-panel.html")


@controls_bp.route("/api/fake-trigger", methods=["POST"])
@role_required(1)
def fake_trigger():
    if not ENABLE_DEV_TOOLS:
        return jsonify({
            "status": "error",
            "message": "Dev tools are disabled. Set ENABLE_DEV_TOOLS=1 in .env to enable.",
        }), 403

    payload = request.get_json(silent=True) or {}
    socketio.emit("tiktok_event", payload)
    dispatch_tiktok_event(payload)
    return jsonify({"status": "success", "event": payload.get("event")}), 200


# --- SOCKET.IO MODERATOR RELAYS ---

@socketio.on("show_comment")
def relay_show_comment(data):
    if session.get("id_role") not in (1, 2):
        return
    socketio.emit("show_comment", data)


@socketio.on("hide_comment")
def relay_hide_comment(_=None):
    if session.get("id_role") not in (1, 2):
        return
    socketio.emit("hide_comment", {})
