# Data Flow & Architecture Guide (`ovrlyTkfnty`)

This guide explains **how data enters, moves through, gets saved, and leaves** your application—and gives you a clear decision rule for **when to create an HTTP route, a controller, a background processor, or just call `socketio.emit()`** when you build new features.

---

## 1. High-Level System Overview

Your app has **3 entry points** for data and **2 ways** to send data to screens (OBS overlays & dashboards):

```mermaid
flowchart LR
    subgraph Inputs["1. Data Sources (Inputs)"]
        TF["TikTok LIVE\n(isaackogan/TikTokLive)"]
        SW["Saweria Webhook\n(POST /api/saweria/webhook)"]
        BR["Browser Users\n(Admin / Mod / Viewers)"]
    end

    subgraph App["2. Flask + Socket.IO Server (main.py)"]
        LS["listener.py"]
        ED["event_dispatcher.py\n(In-process Queue)"]
        BG["background/*\n(message, gift, point, streak)"]
        RT["routes/*\n(HTTP + Socket.IO handlers)"]
        CT["controller/*\n(Business logic & SQL queries)"]
    end

    subgraph Storage["3. Storage"]
        DB[("SQLite (datas/viewers.db)\nWAL Mode")]
        MEM["In-Memory State\n(streaks, cooldowns, upeti_state)"]
    end

    subgraph Outputs["4. Outputs (Screens)"]
        OBS["OBS / TikTok Live Studio\n(Overlays & HUDs)"]
        UI["Dashboards\n(Admin / Mod / Profile)"]
    end

    TF --> LS
    LS -->|"socketio.emit('tiktok_event')"| OBS
    LS -->|"dispatch_tiktok_event()"| ED
    ED --> BG
    BG --> DB
    BG --> MEM
    BG -->|"socketio.emit(...)"| OBS
    BG -->|"socketio.emit('new_comment')"| UI

    SW --> RT
    BR -->|"HTTP GET / POST"| RT
    BR -->|"Socket.IO emit"| RT
    RT --> CT
    CT --> DB
    RT -->|"JSON / HTML"| UI
    RT -->|"socketio.emit(...)"| OBS
```

---

## 2. The 4 Concrete Data Flows

### Flow A: Live TikTok Events (Chat, Gift, Follow, Member)
**Does it need an HTTP route?** **No.** TikTok events come in through `isaackogan/TikTokLive` in `listener.py` (which polls `is_live()` while offline so Flask stays up 24/7) and stay **100% in-process** inside Python.

```mermaid
sequenceDiagram
    participant TF as TikTok LIVE (TikTokLive)
    participant LS as listener.py
    participant Q as event_dispatcher.py
    participant MP as message_process.py
    participant GP as gift_process.py
    participant PP as point_process.py
    participant DB as SQLite (viewers.db)
    participant UI as Overlays / Mod Panel

    TF->>LS: TikTokLive event (Comment / Gift / Follow / Join)
    LS-->>UI: socketio.emit("tiktok_event", normalized_data)
    LS->>Q: dispatch_tiktok_event(normalized_data)
    Q->>MP: 1. process_message_event(data)
    MP->>DB: get_or_create_viewer() / !verify / !points
    MP-->>UI: emit("new_comment") / emit("trigger_points_check")
    Q->>GP: 2. process_gift_event(data)
    GP->>DB: add_member() if giftId == 7934
    GP-->>UI: emit("streak_update") / emit("trigger_upeti_transition")
    Q->>PP: 3. process_point_event(data)
    PP->>DB: add_points() + add_daily_points()
```

**Why strict order (1 → 2 → 3) matters:**
1. `message_process.py` ensures the viewer exists first (and handles chat commands like `!verify`, `!points`, `!refimg`).
2. `gift_process.py` safely updates membership & 5-second sliding streaks in memory (`streak_process.py`).
3. `point_process.py` awards points into `tb_stats` (all-time) and `tb_daily_points` (today).

---

### Flow B: Periodic Background Timers (No User Action Needed)
**Does it need an HTTP route?** **No.** Two daemon threads started by `background/point_process.py` (`start_point_workers()`) run on a loop:

| Worker | Interval | Reads From | Writes / Emits To |
| :--- | :---: | :--- | :--- |
| `watch_time_worker` | Every 5 min (`300s`) | `active_viewers` dict (in memory) | Batched SQLite update → `tb_stats` + `tb_daily_points` |
| `leaderboard_worker` | Every 2 min (`120s`) | `controller/points_controller.py` → SQLite | `socketio.emit("leaderboard_update", data)` → `leaderboard.html` |

---

### Flow C: Browser User Actions (Admin, Mod, Viewer Dashboard)
**Does it need an HTTP route?** **Yes**, whenever a browser needs to **load a page**, **fetch data**, or **change data in the database** with authentication (`@role_required` / `@roles_allowed`).

1. **Read-Only Page / Data** (e.g., `/admin/control` → `GET /api/admin/viewers`):
   `Browser` → `routes/dashboard_routes.py` (checks `@role_required(1)`) → `controller/admin_controller.py` → `SQLite` → `JSON response`.
2. **State-Changing Action + Live Screen Alert** (e.g., Viewer sends Message Alert `POST /api/trigger/msg-alert`):
   `Browser` → `routes/alert_routes.py` (checks `session["user_id"]`) → `controller/alert_controller.py` (deducts points atomically & saves history in SQLite) → `socketio.emit("message_alert", ...)` → `templates/alert/message_alert.html` plays alert on stream.
3. **Live Moderator Relay** (e.g., Mod clicks a comment in `mod-panel.html` to pin it on stream):
   `mod-panel.html` → `socket.emit("show_comment", comment)` → `routes/alert_routes.py` (`@socketio.on("show_comment")` verifies `session["id_role"] in (1, 2)`) → `socketio.emit("show_comment", comment)` → `comments-hud.html` displays it. *(No DB write needed, so pure Socket.IO relay is enough!)*

---

### Flow D: External Webhooks (Saweria Donations)
**Does it need an HTTP route?** **Yes**, because an external server (Saweria) pushes data to you over HTTP `POST`.

`Saweria Server` → `POST /api/saweria/webhook` (`routes/saweria_routes.py`) → verifies `Saweria-Callback-Signature` (HMAC-SHA256) → `socketio.emit("saweria_donation", ...)` → Frontend overlays.

---

## 3. Decision Guide: Route vs. Controller vs. Background vs. `emit` Only

When you want to add a **new feature**, use this cheat sheet to decide where your code belongs:

| What You Are Building | Need an HTTP Route? | Need a Controller? | Need `socketio.emit()`? | Where to Put It |
| :--- | :---: | :---: | :---: | :--- |
| **React to a TikTok Live event** (e.g., new `!rank` chat command or new gift effect) | **No** | Optional (if complex DB query) | **Yes** (if an overlay should react) | `background/message_process.py`, `gift_process.py`, or `point_process.py` |
| **Show a new OBS overlay page** (e.g., `/poll-overlay`) | **Yes** (`GET` returning `render_template`) | No | **Yes** (server pushes updates to it) | `routes/overlay_routes.py` or `routes/hud_routes.py` + `templates/` |
| **Admin/Mod button that only triggers a visual effect** (e.g., play sound/transition, no DB change) | **Yes** (`POST` with `@role_required`) *or* authenticated `@socketio.on(...)` | No | **Yes** | `routes/` (protected by `utils/auth.py`) |
| **Admin/Viewer action that reads or modifies SQLite** (e.g., redeem item, edit viewer, add news) | **Yes** (`GET`/`POST` with auth guard) | **Yes** (keep SQL out of routes) | Only if overlays must update live | `routes/*` → `controller/*` → `utils/db.py` |
| **Periodic scheduled task** (e.g., auto-reset weekly leaderboard, auto-announce) | **No** | Optional | **Yes** (if pushing to overlays) | `background/` daemon thread started in `main.py` |
| **Receive data from an external service** (e.g., Saweria, Discord, Trakteer) | **Yes** (`POST` webhook with signature check) | Optional (if saving donations to DB) | **Yes** | New blueprint in `routes/` registered in `main.py` |

### Golden Rules to Keep the Codebase Clean as You Expand
1. **Never make `requests.post("http://127.0.0.1:5000/...")` from inside `background/`** — you are already in the same Python process! Call Python functions and `socketio.emit(...)` directly.
2. **Routes handle HTTP & Auth; Controllers handle Logic & SQL.** Keep `routes/*.py` thin: validate input, check `@role_required`, call a controller function, emit to Socket.IO if needed, return JSON/HTML.
3. **Every `POST` route or `@socketio.on(...)` handler that triggers overlays or edits data MUST check auth** (via `utils/auth.py` or webhook HMAC) because your app is exposed over `cloudflared`.
4. **Never write to CSV/JSON files on hot paths.** Put durable data in SQLite (`datas/migrate_*.py` + `utils/db.py`) and temporary sliding-window/cooldown data in locked in-memory structures (`deque` / `dict` with pruning).

---

## 4. Quick Map of Socket.IO Events

| Event Name | Direction | Emitted By | Listened By |
| :--- | :--- | :--- | :--- |
| `tiktok_event` | Server → Client | `listener.py` (and `/api/fake-trigger`) | `join-hud.html` (and any raw overlay) |
| `new_comment` | Server → Client | `background/message_process.py` | `mod-panel.html` |
| `show_comment` / `hide_comment` | Mod → Server → HUD | `mod-panel.html` → `routes/alert_routes.py` | `comments-hud.html` |
| `trigger_points_check` | Server → Client | `background/message_process.py` / `routes/hud_routes.py` | `points-hud.html` |
| `streak_update` | Server → Client | `background/gift_process.py` | `gift-hud.html` |
| `trigger_upeti_transition` / `update_upeti_state` | Server → Client | `background/gift_process.py` / `routes/gift_routes.py` | `upeti-transition.html`, `upeti.html` |
| `trigger_transition` | Server → Client | `routes/gift_routes.py` (`/breaktriger`) | `kaisar-transition.html` |
| `leaderboard_update` | Server → Client | `background/point_process.py` | `leaderboard.html` |
| `message_alert` | Server → Client | `routes/alert_routes.py` | `message_alert.html` |
| `news_transition` / `news_overlay` / `news_hide` | Server → Client | `routes/news_routes.py` | `news-transition.html`, `news.html` |
| `saweria_donation` | Server → Client | `routes/saweria_routes.py` | Donation alert overlay |
