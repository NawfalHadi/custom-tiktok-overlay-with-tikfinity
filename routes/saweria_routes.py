import hashlib
import hmac
import logging

from flask import Blueprint, jsonify, request

from utils.config import SAWERIA_STREAM_KEY
from utils.extensions import socketio

logger = logging.getLogger(__name__)

saweria_bp = Blueprint("saweria_bp", __name__)


def _verify_saweria_signature(raw_body, signature_header):
    """Verify HMAC-SHA256 signature from Saweria when SAWERIA_STREAM_KEY is configured."""
    if not SAWERIA_STREAM_KEY:
        logger.warning(
            "SAWERIA_STREAM_KEY is not configured; accepting webhook without HMAC verification."
        )
        return True
    if not signature_header:
        return False
    expected = hmac.new(
        SAWERIA_STREAM_KEY.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def _parse_amount(raw_amount):
    try:
        return int(float(raw_amount))
    except (TypeError, ValueError):
        return 0


@saweria_bp.route("/api/saweria/webhook", methods=["POST"])
def handle_saweria_webhook():
    signature = request.headers.get("Saweria-Callback-Signature", "")
    if not _verify_saweria_signature(request.get_data(), signature):
        logger.warning("[Saweria Webhook] Invalid or missing webhook signature.")
        return jsonify({"status": "error", "message": "Invalid signature"}), 401

    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"status": "error", "message": "No JSON payload found"}), 400

        donor_name = str(data.get("donator_name") or data.get("name") or "Anonymous")
        amount = _parse_amount(data.get("amount") or data.get("nominal") or 0)
        message = str(data.get("message") or data.get("comment") or "")

        logger.info(
            "[Saweria Webhook] Donation from %s: Rp %s",
            donor_name,
            f"{amount:,}",
        )

        socketio.emit("saweria_donation", {
            "username": donor_name,
            "amount": amount,
            "message": message,
        })

        return jsonify({"status": "success", "message": "Webhook processed successfully"}), 200
    except Exception:
        logger.exception("[Saweria Webhook Error] Failed to process webhook")
        return jsonify({"status": "error", "message": "Internal server error"}), 500
