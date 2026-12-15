/* Native push permissions, preferences and registration. No token is kept in browser storage. */
(() => {
  const capacitor = window.Capacitor;
  const native = !!(capacitor && typeof capacitor.isNativePlatform === 'function' && capacitor.isNativePlatform());
  const plugin = native && capacitor.Plugins && capacitor.Plugins.PushNotifications;
  if (!plugin) return;

  const choiceKey = 'kinloop.push.prompt-choice.v1';
  let registeredToken = null;
  let listenersReady = false;
  const api = async (path, options = {}) => {
    const response = await fetch('/api' + path, {
      credentials: 'include',
      ...options,
      headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.headers || {}) }
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || 'Could not update notification settings.');
    return data;
  };
  const platform = () => capacitor.getPlatform() === 'ios' ? 'ios' : 'android';
  const androidChannelId = 'kinloop_activity';

  async function configureNotificationChannel() {
    if (platform() !== 'android') return;
    if (typeof plugin.createChannel !== 'function') throw new Error('This Kinloop build cannot configure Android notifications. Update the app and try again.');
    await plugin.createChannel({
      id: androidChannelId,
      name: 'Kinloop activity',
      description: 'Direct messages, follows and community invitations.',
      importance: 4,
      vibration: true
    });
  }

  async function saveDevice(token) {
    registeredToken = token;
    try { await api('/push/device', { method: 'POST', body: JSON.stringify({ token, platform: platform() }) }); }
    catch (_) { window.dispatchEvent(new CustomEvent('kinloop-push-error')); }
  }
  async function setupListeners() {
    if (listenersReady) return;
    listenersReady = true;
    await plugin.addListener('registration', event => {
      if (event && event.value) saveDevice(event.value).catch(() => {});
    });
    await plugin.addListener('registrationError', () => {
      window.dispatchEvent(new CustomEvent('kinloop-push-error'));
    });
  }
  async function permissionAndRegister() {
    await setupListeners();
    await configureNotificationChannel();
    let permission = await plugin.checkPermissions();
    if (permission.receive === 'prompt' || permission.receive === 'prompt-with-rationale') {
      permission = await plugin.requestPermissions();
    }
    if (permission.receive !== 'granted') {
      await api('/push/preferences', { method: 'PUT', body: JSON.stringify({ enabled: false }) });
      localStorage.setItem(choiceKey, 'denied');
      throw new Error('Notifications are off. You can enable them in your device settings, then try again here.');
    }
    await api('/push/preferences', { method: 'PUT', body: JSON.stringify({ enabled: true, community_updates: true }) });
    await plugin.register();
    localStorage.setItem(choiceKey, 'enabled');
  }
  async function disablePush() {
    await api('/push/preferences', { method: 'PUT', body: JSON.stringify({ enabled: false }) });
    await api('/push/device', { method: 'DELETE' });
    registeredToken = null;
    try { await plugin.unregister(); } catch (_) { /* Device may already be unregistered. */ }
    localStorage.setItem(choiceKey, 'off');
  }
  function ensureDialog() {
    let dialog = document.getElementById('kinloopPushDialog');
    if (dialog) return dialog;
    const style = document.createElement('style');
    style.textContent = '#kinloopPushDialog{border:0;border-radius:18px;padding:0;width:min(440px,calc(100% - 28px));color:#17231f;box-shadow:0 20px 80px #12241b44}#kinloopPushDialog::backdrop{background:#12241b79;backdrop-filter:blur(3px)}#kinloopPushDialog .push-card{padding:24px}#kinloopPushDialog h2{font:26px Georgia,serif;margin:0 0 8px}#kinloopPushDialog p{color:#697671;font-size:14px;line-height:1.55;margin:8px 0 16px}#kinloopPushDialog label{display:flex;gap:10px;align-items:flex-start;margin:14px 0;font-size:14px}#kinloopPushDialog input{margin-top:4px}#kinloopPushDialog .push-actions{display:grid;gap:9px;margin-top:18px}#kinloopPushDialog button{border:0;border-radius:10px;padding:11px 14px;font:700 14px system-ui;cursor:pointer}#kinloopPushEnable{background:#176b52;color:#fff}#kinloopPushDisable{background:#edf2ee;color:#17231f}#kinloopPushLater{background:transparent;color:#697671}#kinloopPushStatus{min-height:20px;color:#a53131;font-size:12px}#kinloopPushSettings{white-space:nowrap}';
    document.head.append(style);
    dialog = document.createElement('dialog');
    dialog.id = 'kinloopPushDialog';
    dialog.innerHTML = '<div class="push-card"><h2>Notification preferences</h2><p id="kinloopPushIntro">Get occasional Kinloop activity alerts and community invitations, such as a note to join someone in an activity. No contacts or location access. You can turn this off at any time.</p><label><input id="kinloopPushEnabled" type="checkbox"> <span>Allow push notifications</span></label><label><input id="kinloopCommunityEnabled" type="checkbox"> <span>Include occasional community invitations</span></label><div id="kinloopPushStatus" role="status" aria-live="polite"></div><div class="push-actions"><button id="kinloopPushEnable">Save preferences</button><button id="kinloopPushLater">Not now</button></div></div>';
    document.body.append(dialog);
    dialog.querySelector('#kinloopPushLater').addEventListener('click', () => { localStorage.setItem(choiceKey, 'later'); dialog.close(); });
    dialog.querySelector('#kinloopPushEnable').addEventListener('click', async () => {
      const status = dialog.querySelector('#kinloopPushStatus');
      const enabled = dialog.querySelector('#kinloopPushEnabled').checked;
      const community = dialog.querySelector('#kinloopCommunityEnabled').checked;
      status.textContent = '';
      try {
        if (enabled) {
          const current = await api('/push/preferences');
          if (!current.ready) throw new Error('Push delivery is not configured on the server yet. No permission was requested.');
          await permissionAndRegister();
          await api('/push/preferences', { method: 'PUT', body: JSON.stringify({ enabled: true, community_updates: community }) });
        } else await disablePush();
        dialog.close();
      } catch (error) { status.textContent = error.message; }
    });
    return dialog;
  }
  async function openSettings() {
    if (!document.querySelector('#logoutButton') || document.querySelector('#logoutButton').classList.contains('hidden')) {
      document.querySelector('#loginButton')?.click();
      return;
    }
    const dialog = ensureDialog();
    const status = dialog.querySelector('#kinloopPushStatus');
    status.textContent = 'Loading…';
    try {
      const prefs = await api('/push/preferences');
      dialog.querySelector('#kinloopPushIntro').textContent = prefs.ready ? 'Get occasional activity alerts and community invitations. No contacts or location access; turn notifications off at any time.' : 'Push delivery is not configured on the Kinloop server yet. Your system permission will not be requested until Firebase and encrypted token storage are configured.';
      dialog.querySelector('#kinloopPushEnabled').checked = !!prefs.enabled;
      dialog.querySelector('#kinloopCommunityEnabled').checked = !!prefs.community_updates;
      status.textContent = '';
    } catch (error) { status.textContent = error.message; }
    dialog.showModal();
  }
  function addSettingsButton() {
    if (document.getElementById('kinloopPushSettings')) return;
    const button = document.createElement('button');
    button.id = 'kinloopPushSettings';
    button.className = 'btn secondary small';
    button.type = 'button';
    button.textContent = 'Push settings';
    button.addEventListener('click', openSettings);
    document.querySelector('.top-actions')?.prepend(button);
  }
  async function showFirstPrompt() {
    if (!document.querySelector('#logoutButton') || document.querySelector('#logoutButton').classList.contains('hidden')) return;
    addSettingsButton();
    if (localStorage.getItem(choiceKey)) return;
    try { if (!(await api('/push/preferences')).ready) return; } catch (_) { return; }
    const dialog = ensureDialog();
    dialog.querySelector('#kinloopPushIntro').textContent = 'Kinloop can send occasional activity alerts and opt-in community invitations, like “Hey, do this with me.” We cap delivery at three pushes per day. No contacts or location access, and you can turn notifications off whenever you like.';
    dialog.querySelector('#kinloopPushEnabled').checked = false;
    dialog.querySelector('#kinloopCommunityEnabled').checked = true;
    dialog.showModal();
    // A first-run prompt must have an explicit in-app explanation before the OS prompt.
  }
  document.addEventListener('submit', event => {
    if (event.target.matches('#authForm')) { let tries = 0; const waitForSession = () => { if (!document.querySelector('#logoutButton')?.classList.contains('hidden')) return showFirstPrompt(); if (++tries < 20) setTimeout(waitForSession, 500); }; setTimeout(waitForSession, 500); }
  });
  document.addEventListener('click', event => {
    if (event.target.closest('#logoutButton')) {
      registeredToken = null;
    }
  }, true);
  document.addEventListener('DOMContentLoaded', async () => {
    addSettingsButton();
    // Signed-out or offline preference lookups are not registration failures.
    let prefs;
    try { prefs = await api('/push/preferences'); } catch (_) { return; }
    if (!prefs.enabled || !prefs.ready) return;
    try {
      await setupListeners();
      await configureNotificationChannel();
      await plugin.register();
    } catch (_) { window.dispatchEvent(new CustomEvent('kinloop-push-error')); }
  });
  // App scripts may have already fired DOMContentLoaded before this script is evaluated.
  if (document.readyState !== 'loading') document.dispatchEvent(new Event('DOMContentLoaded'));
  window.addEventListener('kinloop-push-error', () => {
    const message = 'Kinloop could not register this device for push. Check your connection and try Push settings again.';
    const dialog = document.getElementById('kinloopPushDialog');
    if (dialog && dialog.open) dialog.querySelector('#kinloopPushStatus').textContent = message;
    const toast = document.getElementById('toast');
    if (toast) { toast.textContent = message; toast.classList.add('show'); setTimeout(() => toast.classList.remove('show'), 4000); }
  });
})();
