# Kinloop mobile (Android + iOS)

This folder contains a Capacitor wrapper for the existing Kinloop UI (`../index.html`). `npm run prepare:web` copies the current source UI to `www/` and adds the mobile HTTPS/API bridge; it does not change the web app or logo assets. The wrapper does not include a backend. Profiles, sign-in, feed, messages, jobs and other data features need a deployed Kinloop Flask server.

## Backend setup

Deploy the Flask service on a publicly reachable HTTPS origin. The in-app setup accepts only an HTTPS origin (no path, credentials, query, or fragment) and stores that origin locally; it stores no password or token. Do not use localhost/LAN backend URLs.

For a deliberate mobile deployment, opt in to the exact app origins and secure cookie settings, for example:

```sh
KINLOOP_MOBILE_CORS=1 \
KINLOOP_CORS_ORIGINS='capacitor://localhost,http://localhost' \
COOKIE_SECURE=1 \
SECRET_KEY='a-long-random-deployment-secret' \
python server.py
```

`KINLOOP_CORS_ORIGINS` is a comma-separated exact-origin allowlist; wildcard, path-bearing and credential-bearing entries are rejected. Include only the origins actually used by your installed Capacitor/WebView versions. Defaults vary by platform/configuration; these are common iOS (`capacitor://localhost`) and Android (`http://localhost`) origins. The API itself must be HTTPS. Mobile opt-in fails at startup unless secure cookies are enabled, sets Flask session cookies to `SameSite=None; Secure; HttpOnly`, rejects mobile-origin API requests that Flask does not see as HTTPS, and returns credentialed CORS headers only for allowlisted origins. If TLS terminates at a reverse proxy, configure Flask/Wsgi to trust the proxy's HTTPS scheme only from that proxy; do not trust arbitrary client-supplied forwarded headers. Keep a stable secret key, authorization, backups and operational protections in deployment.

Automated tests cover preflight, allowlist rejection, wildcard rejection, secure cookie attributes, HTTPS enforcement and persistence of an authenticated session. CORS is not authentication. Test the final deployed server and both device WebViews; WebKit cookie/privacy behavior can still vary by OS version.

## Build

Requires Node.js 20+ and npm, Python 3, Android Studio + Android SDK + JDK for Android builds, and macOS + Xcode/CocoaPods for iOS builds. `org.kinloop.app` is provisional; change the app ID before publishing.

```sh
cd mobile
npm install
npm run prepare:web       # sync latest ../index.html into www/
npx cap add android       # once
npx cap add ios           # once
npm run sync              # prepare web assets and sync generated projects
npx cap open android      # open/build in Android Studio
npx cap open ios          # open/build in Xcode on macOS
```

Build/sign the Android APK in Android Studio and the iOS archive/IPA in Xcode. The wrapper keeps the UI bundled and maps relative `/api` fetches (including `Request` objects, queries, bodies and credentials) to the chosen HTTPS server. Its mobile CSP permits local app resources and only the configured API origin for network connections; no broad navigation or cleartext backend exception is enabled.

## Current workspace status

Only Node.js v20.19.2 is available. npm/npx, Java/JDK, adb/Android SDK tools and Xcode are absent, and only about 0.4 GB of disk space is free. Native Capacitor dependencies/projects and installable APK/IPA were therefore not generated here. Do not claim a native build was verified; run the commands above on a machine with the listed SDKs and space.
