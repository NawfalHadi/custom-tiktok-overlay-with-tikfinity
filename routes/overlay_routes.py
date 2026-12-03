import sqlite3

from flask import Blueprint, abort, jsonify, render_template, request, send_from_directory

from background.like_process import get_likers_payload
from utils.config import APP_DIR, BUNDLE_DIR
from utils.db import db_connection, get_leaderboards
from utils.settings import get_public_overlay_settings

overlay_bp = Blueprint("overlay", __name__)

MAX_MEMBERS_LIMIT = 1000


def _parse_limit(raw_limit, default=500):
    try:
        value = int(raw_limit)
    except (TypeError, ValueError):
        return default
    return min(max(1, value), MAX_MEMBERS_LIMIT)


# --- PUBLIC READ-ONLY OVERLAY DATA APIS ---

@overlay_bp.route("/api/leaderboards", methods=["GET"])
def api_leaderboards():
    return jsonify(get_leaderboards())


@overlay_bp.route("/api/likers", methods=["GET"])
def api_likers():
    return jsonify(get_likers_payload())


@overlay_bp.route("/api/settings", methods=["GET"])
def api_public_settings():
    return jsonify(get_public_overlay_settings())


@overlay_bp.route("/api/members", methods=["GET"])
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


# --- SCENES & OVERLAY PAGES (OBS / TikTok Live Studio) ---

@overlay_bp.route("/")
def overlay_home():
    return render_template("scene/home.html")


@overlay_bp.route("/ending")
def ending_page():
    return render_template("scene/ending.html")


@overlay_bp.route("/credit")
def credit_page():
    return render_template("scene/credit.html")


@overlay_bp.route("/leaderboard")
def leaderboard():
    return render_template("overlay/leaderboard.html")


@overlay_bp.route("/comments-overlay")
def comments_overlay():
    return render_template("comments.html")


@overlay_bp.route("/upeti")
def upeti_page():
    return render_template("overlay/upeti.html")


@overlay_bp.route("/upeti-transition")
def upeti_transition_page():
    return render_template("overlay/upeti-transition.html")


@overlay_bp.route("/kaisars")
def kaisars_page():
    return render_template("overlay/kaisars.html")


@overlay_bp.route("/transition")
def transition_overlay():
    return render_template("overlay/kaisar-transition.html")


@overlay_bp.route("/news-transition")
def news_transition_page():
    return render_template("overlay/news-transition.html")


@overlay_bp.route("/news-overlay")
def news_overlay_page():
    return render_template("overlay/news.html")


@overlay_bp.route("/msg-alert")
def msg_alert_overlay():
    return render_template("alert/message_alert.html")


# --- HUD OVERLAY PAGES ---

@overlay_bp.route("/gift-hud")
def gift_hud_page():
    return render_template("hud/gift-hud.html")


@overlay_bp.route("/info")
def info_page():
    return render_template("hud/join-hud.html")


@overlay_bp.route("/points-hud")
def points_check_hud_page():
    return render_template("hud/points-hud.html")


@overlay_bp.route("/comments-hud")
def comments_hud_page():
    return render_template("hud/comments-hud.html")


@overlay_bp.route("/jar-hud")
def jar_hud_page():
    return render_template("hud/jar-hud.html")


@overlay_bp.route("/likers-hud")
def likers_hud_page():
    return render_template("hud/likers-hud.html")


@overlay_bp.route("/sfx/<path:filename>")
def serve_sfx(filename):
    """Serve custom audio SFX from writable sfx/ folder next to the .exe (fallback to bundled static/assets/sfx)."""
    from werkzeug.exceptions import NotFound

    for directory in (APP_DIR / "sfx", BUNDLE_DIR / "static" / "assets" / "sfx"):
        if directory.is_dir():
            try:
                return send_from_directory(str(directory), filename)
            except NotFound:
                continue
    abort(404)
