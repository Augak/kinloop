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


## Push notifications (native opt-in)

The Capacitor wrapper requests notification permission only after a signed-in user sees the in-app explanation and taps **Save preferences**. The first-run choice is remembered; **Push settings** remains available in the app. Declining or disabling notifications removes registered server tokens. Logout also removes that account's device tokens. The app does not request contacts, location, or other unrelated permissions. Browser/PWA installs do not ask for push permission in this implementation.

Push delivery stays disabled until all provider setup below is completed. No token is returned to the client after registration: tokens are encrypted in SQLite using `KINLOOP_PUSH_TOKEN_KEY` and indexed by a SHA-256 digest. Preferences default off. Only direct-message and follow events are sent automatically; community invitations are a separate, explicit admin operation. The service caps successful delivery at three pushes per user per rolling 24 hours. Likes/replies remain in-app so ordinary activity does not become noisy.

### Firebase and server configuration

1. Create a Firebase project and register the Android package `org.kinloop.app` and iOS bundle identifier (set the final bundle ID before release). Configure Android FCM; the Capacitor plugin supplies the Firebase SDK integration, and `google-services.json` must be added to the generated Android app module. For iOS, upload an APNs authentication key in Firebase, enable the Push Notifications capability/signing entitlement in Xcode, add `GoogleService-Info.plist` to the iOS target, and follow Capacitor's v7 instructions for forwarding APNs registration callbacks in `AppDelegate.swift`. These platform-specific files/changes are not generated or configured in this repository.
2. Set up a Firebase Admin service account for the backend. Mount the JSON key outside the repository with restrictive file permissions; set `GOOGLE_APPLICATION_CREDENTIALS` to its server-side path and `FIREBASE_PROJECT_ID` to the project ID. Never commit service-account JSON or include it in the app.
3. Generate a separate Fernet key and put it in the server's secret manager as `KINLOOP_PUSH_TOKEN_KEY`:

   ```sh
   python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
   ```

   Back up this key securely: losing it makes already-stored device tokens undecryptable. Do not rotate it without re-encrypting or removing old tokens.
4. If community invitations are needed, set a long random `KINLOOP_PUSH_ADMIN_TOKEN` in the server secret manager. Authenticated server operators can call `POST /api/admin/push/community` with `Authorization: Bearer <secret>` and JSON `{ "user_id": 123, "message": "Hey, do this with me." }`. Only users who opted into both push and community updates can receive these. Never expose this admin token in the app or logs.
5. Install the new dependencies and sync native projects. Add Firebase's `google-services.json` and iOS `GoogleService-Info.plist` to their respective native projects locally/through secure build configuration only; exclude them from commits unless reviewed for public-safe configuration. Build and test on real Android/iOS devices before distribution.

The `/api/push/preferences` endpoint reports `ready: false` until the server has its encryption key and Firebase project credentials. In that state the app does not request operating-system permission. Push is not live merely because the client or backend code is present; the backend must be deployed and configured, and each user must opt in.

### OS delivery behavior and iOS callback

The backend sends an FCM visible `notification` payload (not data-only): high priority and the `kinloop_activity` Android channel (which uses the system default sound), plus an APNs alert with sound. The app creates that Android channel before asking for opt-in and again before registering on a later launch. This lets Android/iOS display the alert from their system push services while Kinloop is backgrounded or the screen is off; it does not depend on a JavaScript timer or an always-running service. iOS foreground alert/sound/badge presentation is enabled in `capacitor.config.ts`.

Delivery still depends on valid Firebase/APNs credentials, a working network, user permission and OS policy. Android Doze, force-stop, disabled channel/app notifications, iOS Focus/Scheduled Summary, Low Power Mode, device shutdown, and vendor battery policies can delay or suppress alerts. This is not a promise of immediate or guaranteed delivery. The implementation deliberately does not use silent/data-only background wakeups or ask users to disable battery optimization.

In the generated iOS `AppDelegate.swift`, include Capacitor's APNs callbacks inside the `AppDelegate` class (in addition to enabling the Push Notifications capability and configuring Firebase/APNs as above):

```swift
func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
    NotificationCenter.default.post(name: .capacitorDidRegisterForRemoteNotifications, object: deviceToken)
}

func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
    NotificationCenter.default.post(name: .capacitorDidFailToRegisterForRemoteNotifications, object: error)
}
```

The native iOS project is generated by `npx cap add ios` and is not stored in this source checkout; verify these methods are present before building. Add Android `google-services.json` only to the generated app module, and do not commit Firebase credentials or per-device tokens.
