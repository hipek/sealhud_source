# SealHUD

**SealHUD** is a modern and advanced web-based HUD for **RaceRoom Racing Experience**.

Originally inspired by the OtterHud project, SealHUD is now a fully independent project with its own identity, architecture, and long-term vision, focused on stability, customization, and continuous evolution.

---

## 🧩 About the Project

SealHUD is an actively maintained project that delivers a modern HUD experience for the RaceRoom community, featuring:

- Redesigned and modernized widgets  
- Improved telemetry integration and data accuracy  
- Compatibility with the latest RaceRoom versions  
- Ongoing maintenance and feature improvements by the SealHUD Team  

The goal is to provide a reliable, flexible, and future-proof HUD for sim racers.<br>

---

## 🚀 How to Use

1. In your **Steam Library**, right-click on *RaceRoom Racing Experience* → **Properties** → **Launch Options**  
2. Add the following parameter: -webHudUrl=https://sealhud.github.io/
3. Make sure your **CrewChief** or **dash.exe** is updated to the latest version (only one of the two is required):  
👉 [Download CrewChief](https://thecrewchief.org/forumdisplay.php?28-Download-and-Links)<br>
👉 [Download dash.zip (latest)](https://sealhud.github.io/dash.zip)

**VERY IMPORTANT:**<br>
RaceRoom's shared memory requires local TCP port 8070 to share data. Certain third-party services (such as Razer Haptic) use this port, causing a conflict that prevents SealHUD from working. Check if TCP port 8070 is currently in use on your computer (using Windows Resource Monitor / resmon.exe). If it is, you can either disable the service using Windows Services (services.msc) or change the communication port used with RaceRoom, as described in this post: [SealHUD Forum Thread - change WebSocket Port on CrewChief](https://forum.kw-studios.com/index.php?threads/sealhud-webhud.20675/page-21#post-261276)

---

## 💬 Live Chat

SealHUD can combine Twitch and YouTube live chat in one widget. Each message has a small source icon, and viewer counts show per platform. No Twitch login is needed. YouTube requires a Google Cloud API key.

1. Open SealHUD **Settings** and enable the **Twitch Chat** widget.
2. Set **Change Twitch Channel** and/or **Change YouTube Channel**. Twitch accepts channel login; YouTube accepts exact channel title or `@handle`.
3. Drag the chat where you want it. Use the mouse wheel or the **−/+** buttons (shown on hover) to make it smaller or bigger.

Channel settings are shared by all three layouts. Common Twitch bots (Nightbot, StreamElements, …) are hidden by default; use **Edit Bot List** to change which Twitch accounts are hidden.

### Twitch viewer count proxy

The optional backend endpoint at `http://localhost:8334/api/twitch/viewers?channel=CHANNEL` reads viewer count from Twitch Helix. It returns `{"channel":"CHANNEL","viewer_count":N}`; offline channels return zero. The proxy obtains an app access token with Twitch's client credentials flow and refreshes it automatically before expiry. No refresh token needed. The HUD's Twitch count currently still uses DecAPI; Twitch proxy credentials are only needed when calling this backend endpoint directly.

The proxy reads `.env` from the repository root when started without Docker. Copy `.env.example` to `.env` and set credentials for platforms you use:

- `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET`: optional Twitch app credentials for the proxy's Twitch viewer endpoint.
- `YOUTUBE_API_KEY`: API key from a Google Cloud project with YouTube Data API v3 enabled, needed for YouTube live stream, viewer count, and chat.

Keep `.env` private; it is ignored by Git. Credentials stay in the proxy and never go to HUD. Restrict the Google key to YouTube Data API v3 in Google Cloud Console. Start Docker proxy with `docker compose up --build twitch-proxy`. The Google API has daily quota limits. Proxy caches live-broadcast searches for 30 minutes; a newly started stream may take up to 30 minutes to appear. Chat polls no faster than every two minutes to control quota use. Exact YouTube channel title lookup uses a quota-costly search once per proxy process; `@handle` lookup uses the cheaper handle API. One configured channel fits within the standard daily quota in normal use; multiple channels or larger usage may need a quota increase in Google Cloud Console. A channel display title must match exactly; use its `@handle` when possible.

Proxy endpoints: `/health`, `/api/twitch/viewers?channel=CHANNEL`, `/api/youtube/viewers?channel=CHANNEL`, and `/api/youtube/chat?channel=CHANNEL`. YouTube chat endpoint accepts the paging token returned by its previous response and returns the next recommended polling interval.

#### Windows without Docker

Install Python 3.13 or 3.14 from [python.org](https://www.python.org/downloads/windows/). The proxy uses Python's standard library, so no packages or `pip install` steps are needed. During installation, enable the Python Launcher (`py`) or add Python to `PATH`. Copy `.env.example` to `.env` in the repository root and set the credentials listed above for the platforms you use.

In PowerShell, from the SealHUD repository folder, start the proxy:

```powershell
.\twitch_proxy.bat
```

The batch file selects Python 3.14 first, then 3.13, using the Python Launcher or a matching `python` on `PATH`. It starts the server in that console; keep the window open while using it. Set `PORT` before launch to change the port; default is `8000` (Docker maps its port to host port `8334`). Check `http://localhost:8000/health` and the relevant API endpoint. Environment variables already set in the shell override matching `.env` values.

---

## 📦 Building Artifacts

Build the production files with Docker (no local Node.js needed):

```bash
make artifacts
```

The static files are written to `.artifacts/`. Copy its contents to any HTTP server and point RaceRoom at it with `-webHudUrl=http://<server>/`. Run `make clean-artifacts` to empty the folder.

---

## 🤝 Contributing

Contributions are welcome!  
If you wish to collaborate with the development or maintenance of SealHUD, feel free to open issues or pull requests.  
Every improvement helps the community.

🔗 Special thanks to [CORSFIX](https://www.corsfix.com) for providing a reliable CORS proxy service.

---

## 💬 Discussion & Updates

You can follow news, updates, and discussions about SealHUD here:

🔗 [KW Studios Forum Thread](https://forum.kw-studios.com/index.php?threads/sealhud-webhud.20675/)

---

## ⚖️ License & Credits

> **Note:** All code in this project is licensed under the [MIT License](LICENSE).

© 2026 **Diego Junges** and SealHUD contributors.

---

## ☕ Support the Project

If you enjoy using SealHUD and would like to support continued development, donations are greatly appreciated.  
Your support helps maintain the project and fund future improvements.

🔗 [PayPal Donation Link](https://www.paypal.com/donate/?hosted_button_id=85SPZAJT797MS)

---

### Drive Safe,  
**SealHUD Team**
