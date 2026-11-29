import threading

_state_lock = threading.Lock()

# Shared runtime state for the Upeti transition.
upeti_state = {
    "active": True,
    "username": "pementolan",
    "avatarUrl": "https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=400&auto=format&fit=crop&q=80",
    "giftName": "Galaxy",
    "giftCount": 1,
    "giftIconUrl": "https://img.icons8.com/color/96/gift.png",
}


def get_upeti_state():
    with _state_lock:
        return dict(upeti_state)


def update_upeti_state(**kwargs):
    with _state_lock:
        upeti_state.update(kwargs)
        return dict(upeti_state)


def toggle_upeti_active(active=None):
    with _state_lock:
        if active is None:
            upeti_state["active"] = not upeti_state["active"]
        else:
            upeti_state["active"] = bool(active)
        return dict(upeti_state)
