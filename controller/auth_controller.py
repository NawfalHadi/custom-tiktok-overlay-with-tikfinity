import logging
import secrets
import sqlite3
import time

from werkzeug.security import check_password_hash, generate_password_hash

from utils.config import PENDING_REGISTRATION_TTL
from utils.db import create_viewer, db_connection, find_viewer

logger = logging.getLogger(__name__)


def _purge_expired_pending(conn, now_ts):
    conn.execute(
        "DELETE FROM tb_pending_registrations WHERE expires_at <= ?",
        (now_ts,),
    )


def generate_verify_code(conn):
    """Generate a cryptographically random 6-digit code unique in tb_pending_registrations."""
    for _ in range(20):
        code = f"{secrets.randbelow(900000) + 100000}"
        exists = conn.execute(
            "SELECT 1 FROM tb_pending_registrations WHERE verify_code = ?",
            (code,),
        ).fetchone()
        if not exists:
            return code
    raise RuntimeError("Unable to generate a unique verification code")


def create_pending_registration(email, raw_password):
    """Hash password and store a time-limited pending registration in SQLite."""
    normalized_email = email.strip().lower()
    hashed_password = generate_password_hash(raw_password)
    now_ts = int(time.time())
    expires_at = now_ts + PENDING_REGISTRATION_TTL

    with db_connection() as conn:
        _purge_expired_pending(conn, now_ts)
        verify_code = generate_verify_code(conn)
        conn.execute(
            """
            INSERT INTO tb_pending_registrations (verify_code, email, password, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (verify_code, normalized_email, hashed_password, now_ts, expires_at),
        )
    return verify_code


def authenticate_user(email, raw_password):
    """Verify email and password hash, returning user dict with points or None."""
    normalized_email = (email or "").strip().lower()
    if not normalized_email or not raw_password:
        return None

    try:
        with db_connection() as conn:
            conn.row_factory = sqlite3.Row
            user = conn.execute(
                """
                SELECT v.id, v.username, v.email, v.password, v.profile_picture_url, v.id_role, s.points
                FROM tb_viewers v
                LEFT JOIN tb_stats s ON v.id = s.id_viewer
                WHERE LOWER(v.email) = LOWER(?)
                """,
                (normalized_email,),
            ).fetchone()

        if user and user["password"] and check_password_hash(user["password"], raw_password):
            return {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
                "profile_picture_url": user["profile_picture_url"] or "https://via.placeholder.com/150",
                "id_role": user["id_role"],
                "points": user["points"] if user["points"] is not None else 0,
            }
        return None
    except Exception:
        logger.exception("[LOGIN ERROR] Authentication query failed")
        return None


def verify_code_from_tiktok(username, code_input, profile_url=""):
    """Link a TikTok viewer account to a valid, non-expired pending registration."""
    code_clean = str(code_input).strip()
    now_ts = int(time.time())

    try:
        with db_connection() as conn:
            _purge_expired_pending(conn, now_ts)
            row = conn.execute(
                """
                SELECT email, password
                FROM tb_pending_registrations
                WHERE verify_code = ? AND expires_at > ?
                """,
                (code_clean, now_ts),
            ).fetchone()

            if not row:
                logger.info("[VERIFY FAILED] Code '%s' not found or expired.", code_clean)
                return False

            email, hashed_password = row
            viewer = find_viewer(conn, username)
            if viewer:
                viewer_id = viewer[0]
            else:
                viewer_id = create_viewer(conn, username, profile_url)

            conn.execute(
                """
                UPDATE tb_viewers
                SET email = ?, password = ?, verify_code = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (email, hashed_password, code_clean, viewer_id),
            )
            conn.execute(
                "DELETE FROM tb_pending_registrations WHERE verify_code = ?",
                (code_clean,),
            )

        logger.info("[VERIFICATION SUCCESS] @%s linked to email %s", username, email)
        return True
    except sqlite3.IntegrityError:
        logger.warning("[VERIFY FAILED] Email conflict while linking @%s.", username)
        return False
    except Exception:
        logger.exception("[DATABASE ERROR] Failed to verify code for @%s", username)
        return False
