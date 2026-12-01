# How to Run (`ovrlyTkfnty`)

This app connects directly to TikTok LIVE using [`isaackogan/TikTokLive`](https://github.com/isaackogan/TikTokLive) — no TikFinity desktop app required.

## 1. Setup
Install dependencies:
```powershell
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and configure:
- `FLASK_SECRET_KEY` — strong random hex string
- `TIKTOK_UNIQUE_ID` — your TikTok username (default: `@buergerteriyaki`)
- `SIGN_API_KEY` — optional free EulerStream signing key from https://www.eulerstream.com (recommended for stable streams)

## 2. Start the Server & Control UI
Start `main.py` **before** opening TikTok Live Studio or starting the tunnel so overlays load cleanly without `502 Bad Gateway` errors:
```powershell
python main.py
```
This opens the **desktop Control Center UI** (nothing starts until you click **START**):
- Editable TikTok username (default `@buergerteriyaki`)
- **START** button launches the Flask + Socket.IO server (`http://localhost:5000`), background workers, and TikTok LIVE listener together
- Live Web Server & Listener status indicators plus an embedded **Terminal** log viewer

*(To run without the GUI window and auto-start the listener in console mode, run `python main.py --headless`.)*

## 3. Tunnel (for TikTok Live Studio)
Because TikTok Live Studio does not allow local IPs like `127.0.0.1`, expose port `5000` with `cloudflared.exe`:
```powershell
.\cloudflared.exe tunnel --url http://localhost:5000
```
