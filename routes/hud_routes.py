from flask import Blueprint, jsonify, render_template, request

from utils.auth import role_required
from utils.extensions import socketio

hud_bp = Blueprint("hud", __name__)


@hud_bp.route("/api/trigger/points", methods=["POST"])
@role_required(1, 2)
def trigger_points():
    data = request.get_json(silent=True) or {}

    socketio.emit("trigger_points_check", {
        "username": data.get("username", "User"),
        "points": data.get("points", 0),
        "avatarUrl": data.get("avatarUrl", ""),
    })

    return jsonify({"success": True})


@hud_bp.route("/gift-hud")
def gift_hud_page():
    return render_template("hud/gift-hud.html")


@hud_bp.route("/jar-hud")
def jar_hud_page():
    return render_template("hud/jar-hud.html")


@hud_bp.route("/info")
def info_page():
    """Join notification HUD."""
    return render_template("hud/join-hud.html")


@hud_bp.route("/points-hud")
def points_check_hud_page():
    return render_template("hud/points-hud.html")


@hud_bp.route("/comments-hud")
def comments_hud_page():
    """Comments HUD overlay."""
    return render_template("hud/comments-hud.html")
