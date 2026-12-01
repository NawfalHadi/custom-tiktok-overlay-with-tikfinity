import logging
import queue
import tkinter as tk
from tkinter import scrolledtext
import webbrowser

BG_INK = "#07070a"
BG_CARD = "#0f1018"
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
    """Desktop control panel and live terminal for main.py."""

    def __init__(self, controller, server_url="http://localhost:5000", on_start_server=None):
        self.controller = controller
        self.server_url = server_url
        self._on_start_server = on_start_server
        self._server_running = False
        self._log_queue = queue.Queue(maxsize=2000)
        self._state_queue = queue.Queue(maxsize=200)
        self._closed = False

        # Hook into Python's root logger so all modules stream into the embedded terminal
        self._log_handler = QueueLogHandler(self._log_queue)
        self._log_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S")
        )
        logging.getLogger().addHandler(self._log_handler)

        # Subscribe to controller state updates
        self.controller._on_state_change = self._enqueue_state

        self.root = tk.Tk()
        self.root.title("ovrlyTkfnty // TikTokLive Control Center")
        self.root.geometry("860x620")
        self.root.minsize(720, 500)
        self.root.configure(bg=BG_INK)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.username_var = tk.StringVar(value=self.controller.get_state()["unique_id"])
        self.autoscroll_var = tk.BooleanVar(value=True)

        self._build_ui()
        self._apply_state(self.controller.get_state())
        self._poll_queues()

    def _enqueue_state(self, state):
        try:
            self._state_queue.put_nowait(state)
        except queue.Full:
            pass

    def _build_ui(self):
        container = tk.Frame(self.root, bg=BG_INK, padx=18, pady=16)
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

        # --- Controls Card ---
        card = tk.Frame(container, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14)
        card.pack(fill="x", pady=(0, 12))

        # Status row
        status_row = tk.Frame(card, bg=BG_CARD)
        status_row.pack(fill="x", pady=(0, 12))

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
        self.status_badge.pack(side="left", padx=(0, 12))

        self.status_detail_label = tk.Label(
            status_row,
            text="Ready — click START to listen",
            bg=BG_CARD,
            fg=FG_BONE,
            font=("Segoe UI", 10),
        )
        self.status_detail_label.pack(side="left", fill="x", expand=True)

        # Username + buttons row
        controls_row = tk.Frame(card, bg=BG_CARD)
        controls_row.pack(fill="x", pady=(0, 10))

        tk.Label(
            controls_row,
            text="TIKTOK USERNAME",
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            font=("Consolas", 9, "bold"),
        ).pack(side="left", padx=(0, 10))

        self.username_entry = tk.Entry(
            controls_row,
            textvariable=self.username_var,
            bg=BG_INPUT,
            fg=FG_BONE,
            insertbackground=ACCENT_ACID,
            relief="flat",
            highlightbackground=BORDER,
            highlightcolor=ACCENT_ACID,
            highlightthickness=1,
            font=("Consolas", 11, "bold"),
            width=24,
        )
        self.username_entry.pack(side="left", ipady=6, padx=(0, 8))
        self.username_entry.bind("<Return>", lambda _e: self._on_apply_username())

        self.apply_btn = tk.Button(
            controls_row,
            text="CHANGE",
            command=self._on_apply_username,
            bg="#1f2433",
            fg=ACCENT_CYAN,
            activebackground="#2d3448",
            activeforeground="#ffffff",
            relief="flat",
            font=("Consolas", 9, "bold"),
            padx=12,
            pady=6,
            cursor="hand2",
        )
        self.apply_btn.pack(side="left", padx=(0, 14))

        self.start_btn = tk.Button(
            controls_row,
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
            controls_row,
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
            controls_row,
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

        # Event stats strip
        self.stats_label = tk.Label(
            card,
            text="EVENTS  |  CHAT: 0    GIFT: 0    FOLLOW: 0    JOIN: 0",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Consolas", 9),
            anchor="w",
        )
        self.stats_label.pack(fill="x", pady=(2, 0))

        # --- Terminal Card ---
        term_card = tk.Frame(container, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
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
        elif any(k in text for k in ("[LISTENER]", "[POINTS", "[STREAK]", "[DAILY")):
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
