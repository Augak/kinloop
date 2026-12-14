<div align="center">
  <img src="logo.svg" alt="Kinloop" width="260">
  <h1>Kinloop</h1>
  <p><strong>A small, early-stage professional community for sharing work, ideas, and opportunities.</strong></p>
  <p>
    <img src="https://img.shields.io/badge/status-early%20MVP-1769AA?style=for-the-badge" alt="Status: early MVP">
    <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10 or newer">
    <img src="https://img.shields.io/badge/Flask-3.x-000000?style=for-the-badge&logo=flask&logoColor=white" alt="Flask 3.x">
    <img src="https://img.shields.io/badge/Database-SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite database">
  </p>
  <p><em>Fresh local installs start empty. Screenshots may show fictional demo content.</em></p>
  <img src="icon-square.svg" alt="Kinloop app icon: interwoven loops on navy" width="96">
</div>

> [!IMPORTANT]
> Kinloop is an experimental MVP for local development and evaluation. It is **not production-ready**. Read [Security](#security--deployment-warning) before exposing it to a network.

## At a glance

Kinloop combines a lightweight HTML/CSS/JavaScript interface with a Flask JSON API and SQLite storage. The repository includes an optional Capacitor wrapper for Android and iOS; it is a wrapper around the web UI, **not** a bundled backend or a ready-to-install mobile app.

- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Run locally](#run-locally)
- [Progressive web app (PWA)](#progressive-web-app-pwa)
- [MCP integration](#mcp-integration)
- [Tests](#tests)
- [Configuration](#configuration)
- [Mobile wrapper](#android--ios-wrapper)
- [Security warning](#security--deployment-warning)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

## Features

- **Accounts:** register, log in, log out, and edit your name, headline, and bio. Passwords are stored as Werkzeug password hashes.
- **People:** search member names/usernames, view profiles, follow or unfollow members, and see follower/following counts.
- **Feed:** publish text posts, browse recent activity or filter to followed authors, reply, like, and repost. Saved posts are private bookmarks.
- **Conversations:** one-to-one text messages and account notifications for follows, likes, replies, and messages.
- **Community jobs:** members can share a role with its company, location, description, and an application link.
- **Responsive web UI:** a single `index.html` adapts its navigation and layout to smaller screens.
- **SQLite persistence:** accounts and interactions survive app restarts in the configured database file.

Kinloop starts with an empty database and no sample accounts. Create a second real account in another browser profile if you want to try interactions between members. There are no media uploads, email verification, password reset flow, moderation tools, or production hosting included.

## Screenshots

<div align="center">
  <a href="screenshots/kinloop-desktop-feed.png">
    <img src="screenshots/kinloop-desktop-feed.png" alt="Kinloop desktop feed preview" width="820">
  </a>
  <p><em>Desktop feed · captured from the local app</em></p>
</div>

> [!NOTE]
> The capture contains fictional sample content and a fictional test login (`mara@kinloop.test`); it is illustrative only, not a real member account or evidence of a hosted service. A fresh local database has no seeded demo accounts. No mobile capture is included yet.

## Architecture

```mermaid
flowchart LR
    subgraph Web[Web browser]
        WebUI[index.html · HTML, CSS, JavaScript]
    end
    subgraph Mobile[Optional Capacitor app]
        MobileUI[Bundled web UI in a WebView]
    end
    WebUI -->|same-origin JSON requests| Flask[Flask app · server.py]
    MobileUI -->|Credentialed HTTPS API requests after setup| Flask
    Flask --> SQLite[(SQLite database)]
```

| Part | Location | Role |
| --- | --- | --- |
| Web interface | `index.html` | Single-page UI; talks to the API under `/api`. |
| Application/API | `server.py` | Flask routes, session-based authentication, validation, and SQLite access. |
| Data | `instance/social.sqlite3` by default | Local SQLite database, created when the app initializes. |
| Tests | `tests/test_server.py` | `unittest` API and persistence tests using temporary databases. |
| Mobile wrapper | `mobile/` | Capacitor configuration and scripts that copy the web UI into a mobile WebView build. |
| Brand assets | `logo.svg`, `icon-square.svg` | Wordmark and square app-icon artwork. |

## Run locally

### Requirements

- Python 3.10 or newer
- `pip`

### Install and start

From the repository root:

Create the virtual environment first:

```sh
python -m venv .venv
```

Activate it, then install dependencies and start Kinloop:

```sh
# macOS / Linux
source .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python server.py
```

Open **http://127.0.0.1:5000** in a browser and register an account. The development server listens on `127.0.0.1`; it is intended for local use only. The default SQLite file is `instance/social.sqlite3`, and it persists when the server restarts.

To try two-sided interactions, create another account in a separate browser profile/private window. No accounts are pre-created.

## Tests

Run the API suite from the repository root:

```sh
python -m unittest discover -s tests -v
```

The tests use temporary SQLite databases and cover registration/authentication, profiles, the feed, social actions, bookmarks, messaging, notifications, job posts, and schema initialization/migration behavior.

## Progressive web app (PWA)

**Available locally:** Kinloop includes a web app manifest, app icons, and a service worker. On a secure origin (HTTPS; `http://localhost` is also treated as secure by browsers), open the site in a supported browser and use its browser-provided **Install app** or **Add to Home Screen** option. No separate PWA build step is required. The service worker caches the public app shell, manifest and icons, but never API responses or personal data. When offline, the shell can show a connection-failure screen; social features still require the Flask backend. Installation and offline behavior have not yet been verified on mobile devices. The development server binds to localhost and is for local testing only; there is no public hosted Kinloop URL at present.

## MCP integration

**Available in this repository:** `mcp_server.py` implements a real stdio MCP adapter for the existing Kinloop API. It offers read-only feed, people, profile, jobs, and own-profile tools by default; posting can be enabled explicitly. It requires a running Kinloop backend and credentials supplied privately to the MCP host; the adapter is not a hosted MCP service and is not connected automatically. See [`MCP.md`](MCP.md) for installation, configuration, safety details, tools, and tests.

## Configuration

The app reads these optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | A fresh random value at each process start | Signs Flask session cookies. Set a stable, private value if you need sessions to survive restarts. |
| `DATABASE_PATH` | `<repository>/instance/social.sqlite3` | SQLite database file path. Its parent directory is created automatically. |
| `COOKIE_SECURE` | `0` | Set to `1` to mark session cookies Secure when served over HTTPS. |
| `PORT` | `5000` | Port used by `python server.py`; the app still binds to `127.0.0.1`. |

For a local development session that stays valid between restarts, set a persistent key before launching:

```sh
# macOS / Linux (generate a new value once, then keep it private and stable)
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
python server.py
```

In PowerShell, set `$env:SECRET_KEY` before running `python server.py`. Do not commit a real secret to source control. If no key is configured, a new random key is generated whenever the process starts, so existing sessions will no longer validate after a restart.

## Android & iOS wrapper

`mobile/` uses Capacitor 7 to package the existing web UI in a native WebView. It does **not** ship the Flask server. Mobile sign-in, profiles, messaging, jobs, and other API-backed features require a separately deployed Kinloop backend reachable over HTTPS.

### Prerequisites

- Node.js 20+ and npm
- Python 3 (used by the frontend preparation script)
- Android builds: Android Studio, Android SDK, and the required Java/Gradle toolchain
- iOS builds: macOS, Xcode, and CocoaPods

### Prepare the web bundle and sync Capacitor

```sh
cd mobile
npm install
npm run sync
```

The sync step runs `scripts/prepare.py`, copies the root `index.html` into `mobile/www/`, adds the mobile runtime bridge, then runs `cap sync`. To create native projects once, then open them in the platform IDE:

```sh
npx cap add android
npx cap add ios
npx cap open android
npx cap open ios
```

The configured app ID `org.kinloop.app` is provisional. Building/signing an iOS app requires macOS and Xcode. This repository does not claim that native projects, an APK, or an iOS archive have already been built.

### Mobile backend setup is a deployment task

On first launch, the wrapper asks for the **origin only** of a deployed Kinloop server, such as `https://kinloop.example.com`. It validates HTTPS and stores that origin in the app's local storage; it does not store a password or token. The backend must separately be configured to allow credentialed requests from the actual Capacitor WebView origins, with secure session cookies. The Flask server supports an opt-in origin allowlist and secure cross-origin cookies, but they must be deliberately configured for the deployed HTTPS backend; device sign-in has not yet been verified. Follow [`mobile/MOBILE.md`](mobile/MOBILE.md) for the current CORS/cookie caveats and setup notes; test session persistence on both platforms. A same-origin HTTPS arrangement or another deliberate session transport may be needed, particularly with iOS WebKit.

Do not use wildcard CORS origins with credentials, cleartext HTTP, or a LAN-only/localhost address in the mobile setup screen.

## Security & deployment warning

**Local-development MVP only. Do not expose this app publicly as-is or use it for real sensitive conversations or personal data.** The built-in Flask server is not a production server. The repository does not include a complete production security or operations setup.

Before any public deployment, arrange a proper WSGI server behind HTTPS, stable secret management, secure cookie settings, CSRF protection appropriate to the client, rate limiting, monitoring/logging, backups and recovery, account recovery, moderation/reporting, and a security review. Mobile deployments also need narrowly scoped credentialed CORS and verified session behavior. Keep database and secret files out of public/static directories, and do not treat CORS as authentication.

## Roadmap

The following are **planned, not available today**; they are ideas, not delivery commitments:

- Build and test distributable native Android and iOS apps (the Capacitor wrapper is source code only; no ready-to-install APK or iOS build is included).
- Provide a production-ready online hosted backend and deployment/operations setup. Kinloop is not currently hosted online.
- Explore a dedicated desktop app; the current desktop experience is the responsive web app/PWA, not a separate desktop binary.
- Strengthen account recovery, abuse prevention, and moderation workflows.
- Improve automated coverage and accessibility across web and mobile.
- Validate the native wrapper's server-session behavior on physical Android and iOS devices.

## Contributing

Contributions and focused bug reports are welcome. Before opening a change:

1. Describe the behavior or problem, including steps to reproduce where relevant.
2. Keep changes scoped and avoid adding demo users or fabricated activity.
3. Run `python -m unittest discover -s tests -v` and include any relevant test coverage.
4. For mobile changes, document platform prerequisites and test the affected platform when possible.

There is no contribution or release process documented yet; open an issue or pull request to discuss substantial changes first.

---

<div align="center">
  <sub>Kinloop · an early-stage project. No affiliation with or endorsement by other social-network platforms is implied.</sub>
</div>

### Railway private-beta configuration

This branch adds a safer **private-beta deployment baseline**, not a claim that the app is production-ready. Railway should mount its persistent volume at `/data`; the production default database is `/data/kinloop.sqlite3`. `railway.toml` starts Gunicorn (one worker, four threads) and probes `/healthz`. Keep the project at zero replicas when not in use if desired; Railway usage and volume billing depend on the account's current plan, so verify costs in Railway before enabling service.

Set these Railway service variables before starting a production deployment:

- `KINLOOP_ENV=production`
- `SECRET_KEY` — generate a unique random secret of at least 32 bytes; never commit or share it.
- `COOKIE_SECURE=1`
- `KINLOOP_PUBLIC_ORIGIN=https://<the-exact-Railway-domain>` — no path or trailing slash.
- `KINLOOP_INVITE_CODES` — comma-separated, high-entropy, single-use codes; use one per intended account, share each privately, and rotate by replacing the list. Used codes are recorded as hashes in SQLite. Registration is denied when a code is missing, invalid, or already used.
- `DATABASE_PATH` is optional; if set in production, it must remain inside `/data`.

Set `KINLOOP_CORS_ORIGINS` only when needed, to a comma-separated exact allowlist. Native Capacitor clients additionally require `KINLOOP_MOBILE_CORS=1`, `COOKIE_SECURE=1`, and exact origins (for example `capacitor://localhost` and only the actual app origins). Mobile session persistence still needs real-device testing. Do not enable mobile CORS unless required.

Production fails to start if required secrets, the public HTTPS origin, invite codes, secure cookies, or the mounted-volume database path are missing. Requests are HTTPS-only behind one trusted Railway proxy hop, cookie-authenticated unsafe API requests require an allowed Origin, and API responses are no-store. SQLite-backed per-IP write limits apply (registration 8/hour, login 12/15 minutes, direct messages 40/minute, other writes 120/minute). Do not weaken these checks just to make a health probe pass; `/healthz` is the only HTTP exception.

This is still an early beta: there is no email verification, account recovery, moderation, message end-to-end encryption, database encryption at rest, backup/restore automation, or comprehensive security audit. SQLite is a single-node/single-volume choice, rate limits can be bypassed by distributed sources, and the proxy trust setting assumes exactly one trusted Railway proxy in front of Gunicorn. Never use this beta for highly sensitive conversations or data. Do not push or deploy this branch without a separate review and explicit deployment approval.
