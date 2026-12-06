import { systemPreferences } from 'electron';

/** Electron owns video capture; the Python sidecar's permission check alone is
 * insufficient. Reading getMediaAccessStatus never requests consent. */
export function createScreenPermissionRequest(deps: {
  platform: string;
  granted: () => boolean;
  request: (openSettings: boolean) => void;
}) {
  let requested = false;
  return (openSettings = false): boolean => {
    if (deps.platform !== 'darwin' || deps.granted()) return true;
    if (!requested || openSettings) {
      requested = true;
      try { deps.request(openSettings); }
      catch (error) {
        requested = false;
        console.error('[recording] Could not request Screen Recording permission:', error);
      }
    }
    return deps.granted();
  };
}

export const requestScreenRecordingPermission = createScreenPermissionRequest({
  platform: process.platform,
  granted: () => systemPreferences.getMediaAccessStatus('screen') === 'granted',
  request: openSettings => {
    // Existing packaged native dependency: calls CGRequestScreenCaptureAccess
    // in Clariti itself. It opens the privacy pane on explicit user request.
    const permissions = require('node-mac-permissions') as typeof import('node-mac-permissions');
    permissions.askForScreenCaptureAccess(openSettings);
  },
});
