import * as React from 'react';
import { Monitor } from 'lucide-react';

export function ScreenRecordingNotice() {
  const [missing, setMissing] = React.useState(false);
  const [requested, setRequested] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');
  React.useEffect(() => {
    if (window.electronAPI?.platform !== 'darwin') return;
    let cancelled = false;
    const check = () => {
      void window.electronAPI.checkPermissions().then(status => {
        if (!cancelled) setMissing(!status.screen_recording);
      }).catch(() => { /* A permission-read failure must not block the app. */ });
    };
    check();
    const timer = setInterval(check, 3000);
    window.addEventListener('focus', check);
    return () => { cancelled = true; clearInterval(timer); window.removeEventListener('focus', check); };
  }, []);
  if (!missing) return null;
  return <aside role="status" aria-label="Screen Recording permission" className="flex w-full min-w-0 shrink-0 flex-wrap items-center gap-3 border-b border-amber-200 bg-amber-50 px-5 py-3 text-amber-950">
    <Monitor className="size-4 shrink-0" />
    <div className="min-w-[180px] flex-1 text-xs leading-relaxed">
      <p className="font-semibold">Enable test recordings</p>
      <p>{requested
        ? 'Enable Clariti in Screen Recording settings, then fully quit and reopen Clariti. Run the test again to create a recording.'
        : 'Allow Screen Recording so Clariti can save videos of the app window during tests. Videos stay on this machine.'}</p>
      {error && <p className="mt-1">{error}</p>}
    </div>
    <button disabled={busy} className="shrink-0 rounded-lg border border-amber-300 bg-white px-3 py-2 text-xs font-medium disabled:opacity-50"
      onClick={async () => {
        setBusy(true); setError('');
        try {
          const granted = await window.electronAPI.requestScreenRecording();
          setMissing(!granted); setRequested(true);
        } catch { setError('Open System Settings → Privacy & Security → Screen Recording, enable Clariti, then reopen it.'); }
        finally { setBusy(false); }
      }}>{busy ? 'Requesting…' : requested ? 'Open Screen Recording settings' : 'Allow screen recording'}</button>
  </aside>;
}
