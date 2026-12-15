package org.kinloop.app;

import android.os.Bundle;
import android.webkit.CookieManager;
import android.webkit.WebView;

import com.getcapacitor.BridgeActivity;

/** Keeps the HTTPS API session cookie available to the bundled cross-origin WebView app. */
public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Android disables third-party cookies by default for target SDK 21+.
        // Kinloop's bundled localhost UI uses credentialed HTTPS requests to its
        // explicitly configured backend; leave TLS and SameSite=None; Secure intact.
        if (getBridge() != null && getBridge().getWebView() != null) {
            WebView webView = getBridge().getWebView();
            CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);
        }
    }
}
