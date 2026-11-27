from flask import Blueprint, jsonify, render_template
from controller.points_controlller import get_leaderboards

overlay_bp = Blueprint("overlay", __name__)

@overlay_bp.route("/")
def overlay_home():
    return render_template("templates/scene/home.html")

@overlay_bp.route("/control")
def control_panel():
    return render_template("templates/dashboard/control.html")

# =====

@overlay_bp.route("/api/leaderboards", methods=["GET"])
def api_leaderboards():
    return jsonify(get_leaderboards())

@overlay_bp.route("/leaderboard")
def leaderboard():
    return render_template("templates/overlay/leaderboard.html")

# =======
@overlay_bp.route("/comments-overlay")
def comments_overlay():
    return render_template("templates/comments.html")

@overlay_bp.route("/upeti")
def upeti_page():
    return render_template("templates/overlay/upeti.html")

@overlay_bp.route("/upeti-transition")
def upeti_transition_page():
    return render_template("templates/overlay/upeti-transition.html")

@overlay_bp.route("/kaisars")
def kaisars_page():
    return render_template("templates/overlay/kaisars.html")

@overlay_bp.route("/transition")
def transition_overlay():
    return render_template("templates/overlay/kaisar-transition.html")

@overlay_bp.route("/ending")
def ending_page():
    return render_template("templates/scene/ending.html")

@overlay_bp.route("/credit")
def credit_page():
    return render_template("templates/scene/credit.html")
