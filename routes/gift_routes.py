from flask import Blueprint, jsonify, render_template, request

from background.event_dispatcher import dispatch_tiktok_event
from background.gift_process import emit_gift_streak, emit_jar_gift
from utils.auth import role_required, roles_allowed
from utils.config import ENABLE_DEV_TOOLS
from utils.extensions import socketio
from utils.state import toggle_upeti_active

gift_bp = Blueprint("gift", __name__)


@gift_bp.route("/api/upeti/toggle", methods=["POST"])
@role_required(1, 2)
def toggle_upeti_state():
    data = request.get_json(silent=True) or {}
    requested_active = data.get("active") if "active" in data else None
    state = toggle_upeti_active(requested_active)

    socketio.emit("trigger_upeti_transition", state)
    socketio.emit("update_upeti_state", state)
    return jsonify({"success": True, "active": state["active"]})


@gift_bp.route("/api/gift-event", methods=["POST"])
@role_required(1)
def gift_event_endpoint():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "User")
    avatar_url = str(data.get("avatarUrl") or "")
    gift_name = str(data.get("giftName") or "Gift")
    try:
        diamond_count = int(data.get("diamondCount", 1))
        repeat_count = int(data.get("repeatCount", 1))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid numeric fields"}), 400

    total_streak = emit_gift_streak(
        username=username,
        avatar_url=avatar_url,
        gift_name=gift_name,
        diamond_count=diamond_count,
        repeat_count=repeat_count,
    )
    coins = max(0, diamond_count) * max(1, repeat_count)
    if coins > 0:
        emit_jar_gift(
            username=username,
            coins=coins,
            gift_name=gift_name,
            repeat_count=repeat_count,
            avatar_url=avatar_url,
        )
    return jsonify({"status": "success", "total_streak": total_streak, "coins": coins}), 200


@gift_bp.route("/breaktriger", methods=["POST"])
@role_required(1, 2)
def break_trigger():
    data = request.get_json(silent=True) or {}
    socketio.emit("trigger_transition", {
        "username": data.get("username", "UNKNOWN"),
        "avatarUrl": data.get("avatarUrl", "https://via.placeholder.com/150"),
    })
    return jsonify({"status": "success"}), 200


@gift_bp.route("/api/fake-trigger", methods=["POST"])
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


@gift_bp.route("/fake-api-panel")
@roles_allowed(1)
def fake_api_panel():
    if not ENABLE_DEV_TOOLS:
        return "Dev tools disabled (set ENABLE_DEV_TOOLS=1 in .env)", 403
    return render_template("controls/api-panel.html")
