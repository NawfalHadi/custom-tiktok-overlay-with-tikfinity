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

## 2. Start the Server
Start `main.py` **before** opening TikTok Live Studio or starting the tunnel so overlays load cleanly without `502 Bad Gateway` errors (even while your stream is offline, the listener polls automatically and connects once you go live):
```powershell
python main.py
```

## 3. Tunnel (for TikTok Live Studio)
Because TikTok Live Studio does not allow local IPs like `127.0.0.1`, expose port `5000` with `cloudflared.exe`:
```powershell
.\cloudflared.exe tunnel --url http://localhost:5000
```
