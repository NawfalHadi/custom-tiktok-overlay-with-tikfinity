from functools import wraps
from flask import jsonify, redirect, session


def role_required(*allowed_roles):
    """API guard: returns JSON 401/403 unless logged in with one of allowed_roles."""
    if not allowed_roles:
        allowed_roles = (1,)

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                return jsonify({"success": False, "message": "Unauthorized. Please login."}), 401

            if session.get("id_role") not in allowed_roles:
                return jsonify({"success": False, "message": "Access denied."}), 403

            return f(*args, **kwargs)
        return decorated_function
    return decorator


def roles_allowed(*allowed_roles):
    """Page guard: redirects to /login if unauthenticated, 403 if role not permitted."""
    if not allowed_roles:
        allowed_roles = (1,)

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                return redirect("/login")
            if session.get("id_role") not in allowed_roles:
                return "Access denied", 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator
