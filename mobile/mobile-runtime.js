/* Kinloop mobile setup and same-origin API bridge. Stores only the backend origin. */
(() => {
  'use strict';
  const KEY = 'kinloop.backend-origin.v1';
  const DEFAULT_BACKEND = 'https://welcoming-tranquility-production-6b178da7.up.railway.app';
  const clean = value => {
    const parsed = new URL(String(value || '').trim());
    if (parsed.protocol !== 'https:') throw new Error('Use the HTTPS address of your deployed Kinloop server.');
    if (parsed.username || parsed.password || parsed.search || parsed.hash || (parsed.pathname !== '/' && parsed.pathname !== ''))
      throw new Error('Enter only the server origin, for example https://kinloop.example.com');
    return parsed.origin;
  };

  let saved = '';
  try { saved = clean(localStorage.getItem(KEY) || DEFAULT_BACKEND); } catch (_) { saved = clean(DEFAULT_BACKEND); }
  window.KINLOOP_API_BASE = saved;

  // This static UI uses inline JS/CSS, local resources and one configured API host.
  // Install before the app's inline script executes; never allow arbitrary API hosts.
  const policy = document.createElement('meta');
  policy.httpEquiv = 'Content-Security-Policy';
  policy.content = [
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self'${saved ? ` ${saved}` : ''}`,
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'"
  ].join('; ');
  document.head.appendChild(policy);

  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const isRequest = typeof Request !== 'undefined' && input instanceof Request;
    const original = isRequest ? new URL(input.url) : new URL(String(input), window.location.href);
    const isAppApi = original.origin === window.location.origin && (original.pathname === '/api' || original.pathname.startsWith('/api/'));
    if (!isAppApi) return nativeFetch(input, init);
    if (!window.KINLOOP_API_BASE) return Promise.reject(new Error('Connect Kinloop to its deployed HTTPS server in the setup screen first.'));

    const target = window.KINLOOP_API_BASE + original.pathname + original.search;
    if (!isRequest) return nativeFetch(target, { ...(init || {}), mode: 'cors', credentials: 'include' });

    // Rebuild the Request against the remote origin while retaining its HTTP options/body.
    const request = new Request(input, init);
    const options = {
      method: request.method,
      headers: request.headers,
      mode: 'cors',
      credentials: 'include',
      cache: request.cache,
      redirect: request.redirect,
      referrer: request.referrer,
      referrerPolicy: request.referrerPolicy,
      integrity: request.integrity,
      keepalive: request.keepalive,
      signal: request.signal
    };
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      // Buffer the small API payload for WebViews that lack fetch duplex streams.
      return request.clone().arrayBuffer().then(body => nativeFetch(target, { ...options, body }));
    }
    return nativeFetch(target, options);
  };

  function setup() {
    if (window.KINLOOP_API_BASE) return;
    const style = document.createElement('style');
    style.textContent = '#kinloopSetup{position:fixed;inset:0;z-index:2147483647;background:#f3f5f2;color:#17231f;display:grid;place-items:center;padding:22px;font:15px/1.5 system-ui,-apple-system,sans-serif}#kinloopSetup .card{width:min(100%,440px);background:#fff;border:1px solid #e3e9e5;border-radius:18px;padding:25px;box-shadow:0 12px 40px #17332718}#kinloopSetup h1{font:700 28px/1.15 Georgia,serif;margin:0 0 8px}#kinloopSetup p{color:#697671;margin:0 0 18px}#kinloopSetup label{display:block;font-weight:650;margin:0 0 6px}#kinloopSetup input{width:100%;box-sizing:border-box;border:1px solid #cfd9d2;border-radius:10px;padding:12px;font:inherit}#kinloopSetup button{width:100%;margin-top:12px;border:0;border-radius:10px;background:#176b52;color:#fff;padding:12px;font:700 15px system-ui}#kinloopSetup .error{min-height:22px;color:#a53131;font-size:13px;margin:8px 0 0}';
    document.head.appendChild(style);
    const box = document.createElement('section');
    box.id = 'kinloopSetup';
    box.innerHTML = '<div class="card"><h1>Connect Kinloop</h1><p>To use profiles, posts, messages and the rest of Kinloop, connect this app to your deployed server. The app does not include or simulate a backend.</p><form><label for="kinloopBackend">Backend HTTPS address</label><input id="kinloopBackend" type="url" inputmode="url" autocomplete="url" placeholder="https://kinloop.example.com" required><button type="submit">Connect and continue</button><div class="error" role="alert" aria-live="polite"></div></form></div>';
    document.body.appendChild(box);
    const form = box.querySelector('form');
    form.addEventListener('submit', event => {
      event.preventDefault();
      const error = box.querySelector('.error');
      try {
        const origin = clean(form.querySelector('input').value);
        localStorage.setItem(KEY, origin);
        window.location.reload();
      } catch (e) { error.textContent = e.message || 'Enter a valid HTTPS server address.'; }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup, { once: true });
  else setup();
})();
