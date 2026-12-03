import logging
import queue
import tkinter as tk
from tkinter import scrolledtext
import webbrowser

from background.like_process import award_top_likers_rewards, get_likers_payload
from background.message_process import (
    register_comment_listener,
    unregister_comment_listener,
)
from utils.extensions import socketio
from utils.settings import (
    get_public_overlay_settings,
    get_settings,
    reset_settings,
    update_settings,
)

logger = logging.getLogger(__name__)

BG_INK = "#07070a"
BG_CARD = "#0f1018"
BG_ITEM = "#141622"
BG_ITEM_ACTIVE = "#132933"
BG_INPUT = "#08090e"
BG_TERM = "#050508"
BORDER = "#232636"
FG_BONE = "#f4f2ea"
FG_MUTED = "#9a9aa8"
ACCENT_ACID = "#e6ff1a"
ACCENT_CYAN = "#00f0ff"
ACCENT_AMBER = "#fbbf24"
ACCENT_RED = "#ff2d3d"
ACCENT_GREEN = "#22c55e"

STATUS_STYLES = {
    "IDLE": ("#52525b", "#e4e4e7"),
    "STARTING": (ACCENT_CYAN, BG_INK),
    "CHECKING": (ACCENT_CYAN, BG_INK),
    "CONNECTING": (ACCENT_CYAN, BG_INK),
    "CONNECTED": (ACCENT_ACID, BG_INK),
    "OFFLINE": (ACCENT_AMBER, BG_INK),
    "DISCONNECTED": (ACCENT_AMBER, BG_INK),
    "STOPPING": ("#71717a", "#ffffff"),
    "STOPPED": ("#3f3f46", "#d4d4d8"),
    "ERROR": (ACCENT_RED, "#ffffff"),
}

MAX_TERMINAL_LINES = 1500
MAX_COMMENTS = 50


def _format_comment_preview(comment):
    """Build readable plain text for a comment (including an [emote] tag for emote-only chats)."""
    text = str(comment.get("message") or "").strip()
    if text:
        return text
    segments = comment.get("segments") or []
    emote_count = sum(1 for seg in segments if seg.get("type") == "emote")
    if emote_count:
        return "[emote]" if emote_count == 1 else f"[{emote_count} emotes]"
    return "(empty message)"


class QueueLogHandler(logging.Handler):
    """Thread-safe logging handler that forwards formatted log records into a queue for the UI."""

    def __init__(self, log_queue):
        super().__init__()
        self._queue = log_queue

    def emit(self, record):
        try:
            msg = self.format(record)
            self._queue.put_nowait((record.levelno, msg))
        except queue.Full:
            pass
        except Exception:
            self.handleError(record)


class LauncherUI:
    """Desktop control panel, live terminal, and direct comment overlay controller for main.py."""

    def __init__(
        self,
        controller,
        server_url="http://localhost:5000",
        on_start_server=None,
        on_show_comment=None,
        on_hide_comment=None,
    ):
        self.controller = controller
        self.server_url = server_url
        self._on_start_server = on_start_server
        self._on_show_comment = on_show_comment or (lambda comment: socketio.emit("show_comment", comment))
        self._on_hide_comment = on_hide_comment or (lambda: socketio.emit("hide_comment", {}))

        self._server_running = False
        self._log_queue = queue.Queue(maxsize=2000)
        self._state_queue = queue.Queue(maxsize=200)
        self._comment_queue = queue.Queue(maxsize=500)
        self._comments = []  # newest first
        self._shown_comment_id = None
        self._closed = False

        # Hook into Python's root logger so all modules stream into the embedded terminal
        self._log_handler = QueueLogHandler(self._log_queue)
        self._log_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S")
        )
        logging.getLogger().addHandler(self._log_handler)

        # Subscribe to controller state updates & incoming TikTok chat comments
        self.controller._on_state_change = self._enqueue_state
        register_comment_listener(self._enqueue_comment)

        self.root = tk.Tk()
        self.root.title("ovrlyTkfnty // TikTokLive Control Center")
        self.root.geometry("1220x680")
        self.root.minsize(960, 540)
        self.root.configure(bg=BG_INK)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.username_var = tk.StringVar(value=self.controller.get_state()["unique_id"])
        self.autoscroll_var = tk.BooleanVar(value=True)

        self._build_ui()
        self._apply_state(self.controller.get_state())
        self._render_comments()
        self._poll_queues()

    def _enqueue_state(self, state):
        try:
            self._state_queue.put_nowait(state)
        except queue.Full:
            pass

    def _enqueue_comment(self, comment):
        try:
            self._comment_queue.put_nowait(comment)
        except queue.Full:
            pass

    def _build_ui(self):
        container = tk.Frame(self.root, bg=BG_INK, padx=16, pady=14)
        container.pack(fill="both", expand=True)

        # --- Header ---
        header = tk.Frame(container, bg=BG_INK)
        header.pack(fill="x", pady=(0, 12))

        title_block = tk.Frame(header, bg=BG_INK)
        title_block.pack(side="left")

        tk.Label(
            title_block,
            text="OVRLY TKFNTY // TIKTOKLIVE",
            bg=BG_INK,
            fg=ACCENT_ACID,
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")

        tk.Label(
            title_block,
            text="Click START to launch the Flask + Socket.IO server and TikTok LIVE listener",
            bg=BG_INK,
            fg=FG_MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        self.server_badge_frame = tk.Frame(
            header,
            bg=BG_CARD,
            highlightbackground="#52525b",
            highlightthickness=1,
            padx=10,
            pady=5,
        )
        self.server_badge_frame.pack(side="right", anchor="center")
        self.server_badge_label = tk.Label(
            self.server_badge_frame,
            text="● WEB SERVER STOPPED",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Consolas", 9, "bold"),
        )
        self.server_badge_label.pack()

        # --- Main 2-Column Split (Left: Controls + Terminal | Right: Live Comments) ---
        body = tk.Frame(container, bg=BG_INK)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=3, uniform="cols")
        body.columnconfigure(1, weight=2, uniform="cols")
        body.rowconfigure(0, weight=1)

        left_col = tk.Frame(body, bg=BG_INK)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        right_col = tk.Frame(body, bg=BG_INK)
        right_col.grid(row=0, column=1, sticky="nsew")

        # --- Left Top: Controls Card ---
        card = tk.Frame(left_col, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        card.pack(fill="x", pady=(0, 12))

        status_row = tk.Frame(card, bg=BG_CARD)
        status_row.pack(fill="x", pady=(0, 10))

        tk.Label(
            status_row,
            text="LISTENER STATUS:",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Consolas", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        self.status_badge = tk.Label(
            status_row,
            text="IDLE",
            bg="#52525b",
            fg="#ffffff",
            font=("Consolas", 9, "bold"),
            padx=10,
            pady=3,
        )
        self.status_badge.pack(side="left", padx=(0, 10))

        self.status_detail_label = tk.Label(
            status_row,
            text="Ready — click START to listen",
            bg=BG_CARD,
            fg=FG_BONE,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.status_detail_label.pack(side="left", fill="x", expand=True)

        # Username row
        user_row = tk.Frame(card, bg=BG_CARD)
        user_row.pack(fill="x", pady=(0, 8))

        tk.Label(
            user_row,
            text="USERNAME",
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            font=("Consolas", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        self.username_entry = tk.Entry(
            user_row,
            textvariable=self.username_var,
            bg=BG_INPUT,
            fg=FG_BONE,
            insertbackground=ACCENT_ACID,
            relief="flat",
            highlightbackground=BORDER,
            highlightcolor=ACCENT_ACID,
            highlightthickness=1,
            font=("Consolas", 11, "bold"),
        )
        self.username_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.username_entry.bind("<Return>", lambda _e: self._on_apply_username())

        self.apply_btn = tk.Button(
            user_row,
            text="CHANGE",
            command=self._on_apply_username,
            bg="#1f2433",
            fg=ACCENT_CYAN,
            activebackground="#2d3448",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self.apply_btn.pack(side="left")

        # Action buttons row
        btn_row = tk.Frame(card, bg=BG_CARD)
        btn_row.pack(fill="x", pady=(0, 8))

        self.start_btn = tk.Button(
            btn_row,
            text="▶  START",
            command=self._on_start,
            bg=ACCENT_ACID,
            fg=BG_INK,
            activebackground="#ffffff",
            activeforeground=BG_INK,
            disabledforeground="#52525b",
            relief="flat",
            font=("Consolas", 10, "bold"),
            padx=18,
            pady=6,
            cursor="hand2",
        )
        self.start_btn.pack(side="left", padx=(0, 8))

        self.stop_btn = tk.Button(
            btn_row,
            text="■  STOP",
            command=self._on_stop,
            bg=ACCENT_RED,
            fg="#ffffff",
            activebackground="#ff5e6c",
            activeforeground="#ffffff",
            disabledforeground="#71717a",
            relief="flat",
            font=("Consolas", 10, "bold"),
            padx=16,
            pady=6,
            cursor="hand2",
        )
        self.stop_btn.pack(side="left", padx=(0, 8))

        tk.Button(
            btn_row,
            text="⚙ SETUP",
            command=self._open_setup_dialog,
            bg="#1f2433",
            fg=ACCENT_ACID,
            activebackground="#2d3448",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=12,
            pady=6,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            btn_row,
            text="🏆 AWARD LIKERS",
            command=self._on_award_likers,
            bg="#2b1929",
            fg="#ff7bb8",
            activebackground="#472343",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=10,
            pady=6,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            btn_row,
            text="OPEN WEB",
            command=lambda: webbrowser.open(self.server_url),
            bg="#1a1c26",
            fg=FG_BONE,
            activebackground="#2a2d3d",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=10,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

        self.stats_label = tk.Label(
            card,
            text="EVENTS  |  CHAT: 0   GIFT: 0   LIKE: 0   FOLLOW: 0   JOIN: 0",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Consolas", 9),
            anchor="w",
        )
        self.stats_label.pack(fill="x", pady=(2, 0))

        # --- Left Bottom: Terminal Card ---
        term_card = tk.Frame(left_col, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        term_card.pack(fill="both", expand=True)

        term_header = tk.Frame(term_card, bg=BG_CARD)
        term_header.pack(fill="x", pady=(0, 8))

        tk.Label(
            term_header,
            text=">_ LIVE TERMINAL",
            bg=BG_CARD,
            fg=ACCENT_ACID,
            font=("Consolas", 10, "bold"),
        ).pack(side="left")

        tk.Button(
            term_header,
            text="CLEAR",
            command=self._clear_terminal,
            bg="#1f2230",
            fg=FG_MUTED,
            activebackground="#2e3246",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 8, "bold"),
            padx=10,
            pady=3,
            cursor="hand2",
        ).pack(side="right")

        tk.Checkbutton(
            term_header,
            text="Auto-scroll",
            variable=self.autoscroll_var,
            bg=BG_CARD,
            fg=FG_MUTED,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=FG_BONE,
            font=("Segoe UI", 9),
        ).pack(side="right", padx=(0, 12))

        self.terminal = scrolledtext.ScrolledText(
            term_card,
            bg=BG_TERM,
            fg=FG_BONE,
            insertbackground=ACCENT_ACID,
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
            padx=8,
            pady=8,
        )
        self.terminal.pack(fill="both", expand=True)

        self.terminal.tag_config("INFO", foreground="#d4d4dc")
        self.terminal.tag_config("WARNING", foreground=ACCENT_AMBER)
        self.terminal.tag_config("ERROR", foreground="#ff5c6a")
        self.terminal.tag_config("HIGHLIGHT", foreground=ACCENT_ACID)
        self.terminal.tag_config("CYAN", foreground=ACCENT_CYAN)

        # --- Right Column: Live Comments Panel (No Login Required) ---
        chat_card = tk.Frame(right_col, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        chat_card.pack(fill="both", expand=True)

        chat_header = tk.Frame(chat_card, bg=BG_CARD)
        chat_header.pack(fill="x", pady=(0, 8))

        self.chat_count_label = tk.Label(
            chat_header,
            text="LIVE COMMENTS (0)",
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            font=("Consolas", 10, "bold"),
        )
        self.chat_count_label.pack(side="left")

        tk.Button(
            chat_header,
            text="CLEAR",
            command=self._clear_comments,
            bg="#1f2230",
            fg=FG_MUTED,
            activebackground="#2e3246",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 8, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            chat_header,
            text="HIDE OVERLAY",
            command=self._hide_comment,
            bg="#3b1d24",
            fg="#ff7b86",
            activebackground=ACCENT_RED,
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 8, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        # Currently on-screen preview box
        on_screen_box = tk.Frame(
            chat_card,
            bg="#0b1820",
            highlightbackground="#1e4052",
            highlightthickness=1,
            padx=10,
            pady=7,
        )
        on_screen_box.pack(fill="x", pady=(0, 8))

        tk.Label(
            on_screen_box,
            text="ON SCREEN (/comments-hud)",
            bg="#0b1820",
            fg=ACCENT_CYAN,
            font=("Consolas", 8, "bold"),
            anchor="w",
        ).pack(fill="x")

        self.on_screen_label = tk.Label(
            on_screen_box,
            text="Nothing shown.",
            bg="#0b1820",
            fg=FG_MUTED,
            font=("Segoe UI", 9, "italic"),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self.on_screen_label.pack(fill="x", pady=(2, 0))

        # Scrollable comments list
        list_wrap = tk.Frame(chat_card, bg=BG_TERM, highlightbackground=BORDER, highlightthickness=1)
        list_wrap.pack(fill="both", expand=True)

        self.chat_canvas = tk.Canvas(list_wrap, bg=BG_TERM, highlightthickness=0, bd=0)
        self.chat_scrollbar = tk.Scrollbar(list_wrap, orient="vertical", command=self.chat_canvas.yview)
        self.chat_canvas.configure(yscrollcommand=self.chat_scrollbar.set)

        self.chat_scrollbar.pack(side="right", fill="y")
        self.chat_canvas.pack(side="left", fill="both", expand=True)

        self.chat_items_frame = tk.Frame(self.chat_canvas, bg=BG_TERM)
        self.chat_canvas_window = self.chat_canvas.create_window((0, 0), window=self.chat_items_frame, anchor="nw")

        self.chat_items_frame.bind(
            "<Configure>",
            lambda _e: self.chat_canvas.configure(scrollregion=self.chat_canvas.bbox("all")),
        )
        self.chat_canvas.bind(
            "<Configure>",
            lambda e: self.chat_canvas.itemconfigure(self.chat_canvas_window, width=e.width),
        )
        self.chat_canvas.bind("<Enter>", lambda _e: self.root.bind_all("<MouseWheel>", self._on_chat_mousewheel))
        self.chat_canvas.bind("<Leave>", lambda _e: self.root.unbind_all("<MouseWheel>"))

    def _on_chat_mousewheel(self, event):
        self.chat_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _set_server_online(self):
        self._server_running = True
        self.server_badge_frame.configure(highlightbackground=ACCENT_GREEN)
        self.server_badge_label.configure(
            text=f"● WEB SERVER ONLINE  ({self.server_url})",
            fg=ACCENT_GREEN,
        )

    def _on_start(self):
        username = self.username_var.get().strip()
        if not username.lstrip("@").strip():
            self._append_terminal(logging.WARNING, "[UI] Username cannot be empty.")
            return

        if not self._server_running and self._on_start_server:
            try:
                self._on_start_server()
                self._set_server_online()
            except Exception as exc:
                self._append_terminal(logging.ERROR, f"[SERVER ERROR] Failed to start server: {exc}")
                return

        ok, message = self.controller.start(unique_id=username)
        if not ok:
            self._append_terminal(logging.WARNING, f"[UI] {message}")
        else:
            self.username_var.set(self.controller.get_state()["unique_id"])

    def _on_stop(self):
        self.controller.stop()

    def _on_apply_username(self):
        username = self.username_var.get().strip()
        ok, result = self.controller.set_username(username)
        if not ok:
            self._append_terminal(logging.WARNING, f"[UI] {result}")
        else:
            self.username_var.set(result)
            update_settings({"tiktok_unique_id": result}, persist=True)

    def _on_award_likers(self):
        result = award_top_likers_rewards()
        if result["already_awarded"]:
            self._append_terminal(logging.WARNING, f"[LIKERS REWARD] Top 3 rewards already awarded for {result['day']}.")
            return
        if not result["awarded"] and not result["skipped"]:
            self._append_terminal(logging.WARNING, "[LIKERS REWARD] No likers recorded today yet.")
            return
        for item in result["awarded"]:
            self._append_terminal(
                logging.INFO,
                f"[LIKERS REWARD] #{item['rank']} @{item['username']} +{item['points']} pts ({item['likes']} likes)",
            )
        for item in result["skipped"]:
            self._append_terminal(
                logging.WARNING,
                f"[LIKERS REWARD] Skipped #{item['rank']} @{item['username']} ({item['reason']})",
            )

    def _open_setup_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Setup Targets & Rewards — ovrlyTkfnty")
        dialog.configure(bg=BG_INK)
        dialog.geometry("460x560")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        current = get_settings()
        fields = [
            ("streak_target_coins", "Gift Streak Target (Coins)"),
            ("jar_target_coins", "3D Gift Jar Target (Coins)"),
            ("jar_challenge_text", "Jar Challenge Text"),
            ("liker_reward_1", "Top 1 Liker Reward (Pts)"),
            ("liker_reward_2", "Top 2 Liker Reward (Pts)"),
            ("liker_reward_3", "Top 3 Liker Reward (Pts)"),
            ("coin_to_point_multiplier", "Coin -> Point Multiplier"),
            ("member_point_multiplier", "Member Multiplier (e.g. 1.2)"),
            ("chat_point_reward", "Chat Point Reward (Pts)"),
            ("daily_point_reward", "Daily !absen Reward (Pts)"),
            ("watch_time_reward", "Watch-Time Reward (Pts)"),
            ("offline_poll_interval", "Offline Poll Interval (sec)"),
        ]

        wrap = tk.Frame(dialog, bg=BG_INK, padx=18, pady=14)
        wrap.pack(fill="both", expand=True)

        tk.Label(
            wrap,
            text="⚙ SETUP TARGETS & REWARDS",
            bg=BG_INK,
            fg=ACCENT_ACID,
            font=("Consolas", 12, "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            wrap,
            text="Saved to datas/settings.json — no recompile needed.",
            bg=BG_INK,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        form = tk.Frame(wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        form.pack(fill="both", expand=True)

        vars_map = {}
        for idx, (key, label_text) in enumerate(fields):
            row = tk.Frame(form, bg=BG_CARD)
            row.pack(fill="x", pady=3)
            tk.Label(
                row,
                text=label_text,
                bg=BG_CARD,
                fg=FG_BONE,
                font=("Segoe UI", 9),
                width=26,
                anchor="w",
            ).pack(side="left")
            var = tk.StringVar(value=str(current.get(key, "")))
            vars_map[key] = var
            tk.Entry(
                row,
                textvariable=var,
                bg=BG_INPUT,
                fg=ACCENT_ACID,
                insertbackground=ACCENT_ACID,
                relief="flat",
                highlightbackground=BORDER,
                highlightcolor=ACCENT_CYAN,
                highlightthickness=1,
                font=("Consolas", 9, "bold"),
            ).pack(side="right", fill="x", expand=True, ipady=3)

        actions = tk.Frame(wrap, bg=BG_INK)
        actions.pack(fill="x", pady=(12, 0))

        def _save():
            updates = {key: var.get() for key, var in vars_map.items()}
            saved = update_settings(updates, persist=True)
            socketio.emit("settings_update", get_public_overlay_settings())
            socketio.emit("likers_update", get_likers_payload())
            logger.info(
                "[SETUP] Saved settings (streak=%d, jar=%d, likers=%d/%d/%d)",
                saved["streak_target_coins"],
                saved["jar_target_coins"],
                saved["liker_reward_1"],
                saved["liker_reward_2"],
                saved["liker_reward_3"],
            )
            dialog.destroy()

        def _reset():
            defaults = reset_settings(persist=True)
            for key, var in vars_map.items():
                var.set(str(defaults.get(key, "")))
            socketio.emit("settings_update", get_public_overlay_settings())
            socketio.emit("likers_update", get_likers_payload())
            logger.info("[SETUP] Reset settings to defaults.")

        tk.Button(
            actions,
            text="SAVE SETTINGS",
            command=_save,
            bg=ACCENT_ACID,
            fg=BG_INK,
            activebackground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=16,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            actions,
            text="RESET DEFAULTS",
            command=_reset,
            bg="#1f2230",
            fg=FG_MUTED,
            activebackground="#2e3246",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=12,
            pady=6,
            cursor="hand2",
        ).pack(side="left")

    def _show_comment(self, comment):
        self._shown_comment_id = comment.get("id")
        try:
            self._on_show_comment(comment)
            logger.info("[COMMENTS HUD] Showing @%s: %s", comment.get("username"), _format_comment_preview(comment))
        except Exception as exc:
            self._append_terminal(logging.ERROR, f"[COMMENTS HUD] Failed to emit show_comment: {exc}")
        self._render_comments()

    def _hide_comment(self):
        self._shown_comment_id = None
        try:
            self._on_hide_comment()
            logger.info("[COMMENTS HUD] Comment hidden from overlay.")
        except Exception as exc:
            self._append_terminal(logging.ERROR, f"[COMMENTS HUD] Failed to emit hide_comment: {exc}")
        self._render_comments()

    def _clear_comments(self):
        self._comments.clear()
        self._shown_comment_id = None
        self._render_comments()

    def _render_comments(self):
        self.chat_count_label.configure(text=f"LIVE COMMENTS ({len(self._comments)})")

        shown = next((c for c in self._comments if c.get("id") == self._shown_comment_id), None)
        if shown:
            self.on_screen_label.configure(
                text=f"@{shown.get('username', 'User')}: {_format_comment_preview(shown)}",
                fg=FG_BONE,
                font=("Segoe UI", 9, "bold"),
            )
        else:
            self.on_screen_label.configure(
                text="Nothing shown.",
                fg=FG_MUTED,
                font=("Segoe UI", 9, "italic"),
            )

        for child in self.chat_items_frame.winfo_children():
            child.destroy()

        if not self._comments:
            tk.Label(
                self.chat_items_frame,
                text="Waiting for live comments...",
                bg=BG_TERM,
                fg=FG_MUTED,
                font=("Consolas", 9),
                pady=24,
            ).pack(fill="x")
            return

        for comment in self._comments:
            is_shown = comment.get("id") == self._shown_comment_id
            row_bg = BG_ITEM_ACTIVE if is_shown else BG_ITEM
            border_color = ACCENT_CYAN if is_shown else BORDER

            item = tk.Frame(
                self.chat_items_frame,
                bg=row_bg,
                highlightbackground=border_color,
                highlightthickness=1,
                padx=8,
                pady=6,
            )
            item.pack(fill="x", padx=6, pady=4)

            content = tk.Frame(item, bg=row_bg)
            content.pack(side="left", fill="both", expand=True, padx=(0, 8))

            meta = tk.Frame(content, bg=row_bg)
            meta.pack(fill="x")

            tk.Label(
                meta,
                text=f"@{comment.get('username', 'User')}",
                bg=row_bg,
                fg=ACCENT_ACID if is_shown else FG_BONE,
                font=("Consolas", 9, "bold"),
            ).pack(side="left")

            time_str = comment.get("time") or ""
            if time_str:
                tk.Label(
                    meta,
                    text=f" {time_str}",
                    bg=row_bg,
                    fg=FG_MUTED,
                    font=("Consolas", 8),
                ).pack(side="left")

            badges = comment.get("badges") or []
            if badges:
                badge_text = " ".join(f"[{b}]" for b in badges[:3])
                tk.Label(
                    meta,
                    text=f"  {badge_text}",
                    bg=row_bg,
                    fg=ACCENT_CYAN,
                    font=("Consolas", 7, "bold"),
                ).pack(side="left")

            tk.Label(
                content,
                text=_format_comment_preview(comment),
                bg=row_bg,
                fg="#e4e4ec",
                font=("Segoe UI", 9),
                anchor="w",
                justify="left",
                wraplength=280,
            ).pack(fill="x", pady=(3, 0))

            tk.Button(
                item,
                text="SHOWING" if is_shown else "SHOW",
                command=lambda c=comment: self._show_comment(c),
                bg=ACCENT_CYAN if is_shown else "#252838",
                fg=BG_INK if is_shown else FG_BONE,
                activebackground=ACCENT_ACID,
                activeforeground=BG_INK,
                relief="flat",
                font=("Consolas", 8, "bold"),
                padx=10,
                pady=5,
                cursor="hand2",
            ).pack(side="right", anchor="center")

    def _clear_terminal(self):
        self.terminal.configure(state="normal")
        self.terminal.delete("1.0", "end")
        self.terminal.configure(state="disabled")

    def _append_terminal(self, levelno, text):
        if levelno >= logging.ERROR:
            tag = "ERROR"
        elif levelno >= logging.WARNING:
            tag = "WARNING"
        elif any(k in text for k in ("Connected to TikTok LIVE", "is LIVE!", "[NEW MEMBER]", "[JAR GIFT]", "[VERIFY")):
            tag = "HIGHLIGHT"
        elif any(k in text for k in ("[LISTENER]", "[POINTS", "[STREAK]", "[DAILY", "[COMMENTS HUD]")):
            tag = "CYAN"
        else:
            tag = "INFO"

        self.terminal.configure(state="normal")
        self.terminal.insert("end", text + "\n", tag)

        # Keep terminal memory bounded on long streams
        line_count = int(self.terminal.index("end-1c").split(".")[0])
        if line_count > MAX_TERMINAL_LINES:
            self.terminal.delete("1.0", f"{line_count - MAX_TERMINAL_LINES}.0")

        if self.autoscroll_var.get():
            self.terminal.see("end")
        self.terminal.configure(state="disabled")

    def _apply_state(self, state):
        status = state["status"]
        bg, fg = STATUS_STYLES.get(status, ("#52525b", "#ffffff"))
        self.status_badge.configure(text=status, bg=bg, fg=fg)
        self.status_detail_label.configure(text=state["detail"])

        running = state["running"]
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")

        stats = state.get("stats") or {}
        self.stats_label.configure(
            text=(
                f"TARGET: {state['unique_id'] or '(none)'}   |   "
                f"CHAT: {stats.get('chat', 0)}   "
                f"GIFT: {stats.get('gift', 0)}   "
                f"LIKE: {stats.get('like', 0)}   "
                f"FOLLOW: {stats.get('follow', 0)}   "
                f"JOIN: {stats.get('member', 0)}"
            )
        )

    def _poll_queues(self):
        if self._closed:
            return

        # Drain log messages
        for _ in range(100):
            try:
                levelno, msg = self._log_queue.get_nowait()
                self._append_terminal(levelno, msg)
            except queue.Empty:
                break

        # Drain incoming comments
        comments_added = False
        for _ in range(50):
            try:
                comment = self._comment_queue.get_nowait()
                self._comments.insert(0, comment)
                if len(self._comments) > MAX_COMMENTS:
                    self._comments.pop()
                comments_added = True
            except queue.Empty:
                break
        if comments_added:
            self._render_comments()

        # Drain state updates (only need latest)
        latest_state = None
        while True:
            try:
                latest_state = self._state_queue.get_nowait()
            except queue.Empty:
                break
        if latest_state is not None:
            self._apply_state(latest_state)

        self.root.after(100, self._poll_queues)

    def _on_close(self):
        self._closed = True
        self.controller._on_state_change = None
        unregister_comment_listener(self._enqueue_comment)
        try:
            self.controller.stop()
        except Exception:
            pass
        logging.getLogger().removeHandler(self._log_handler)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_launcher_ui(controller, server_url="http://localhost:5000", on_start_server=None):
    ui = LauncherUI(controller, server_url=server_url, on_start_server=on_start_server)
    ui.run()
