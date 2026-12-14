import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'org.kinloop.app',
  appName: 'Kinloop',
  webDir: 'www',
  bundledWebRuntime: false,
  // Keep the UI bundled. API traffic goes to the HTTPS URL configured in-app.
  server: {
    cleartext: false,
    allowNavigation: []
  },
  ios: {
    contentInset: 'automatic'
  },
  android: {
    allowMixedContent: false
  },
  plugins: {
    PushNotifications: {
      presentationOptions: ['badge', 'sound', 'alert']
    }
  }
};

export default config;
