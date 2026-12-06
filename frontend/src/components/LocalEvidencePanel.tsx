import * as React from 'react';
import { ChevronDown, Download, Loader2, Trash2, Video } from 'lucide-react';
import type { LocalRecording } from '@/types/recordings';

export interface EvidencePlayerHandle { seekStep: (stepNumber: number) => void }

function clock(ms: number) {
  const seconds = Math.floor(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

export const LocalEvidencePanel = React.forwardRef<EvidencePlayerHandle, {
  ownerId: string; runId?: string | null; testId?: string | null;
  sourceTestId?: string; running: boolean; onPlayableChange: (playable: boolean) => void;
  onDeleted?: () => void;
}>(function LocalEvidencePanel({ ownerId, runId, testId, sourceTestId, running, onPlayableChange, onDeleted }, ref) {
  const [recording, setRecording] = React.useState<LocalRecording | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState('');
  const [deleted, setDeleted] = React.useState(false);
  const [broken, setBroken] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [expanded, setExpanded] = React.useState(false);
  const contentId = React.useId();
  const pendingSeek = React.useRef<number | null>(null);
  const video = React.useRef<HTMLVideoElement>(null);
  const playable = Boolean(recording?.playbackUrl) && !broken;
  React.useEffect(() => { onPlayableChange(playable); return () => onPlayableChange(false); }, [playable, onPlayableChange]);
  React.useEffect(() => { setExpanded(false); pendingSeek.current = null; }, [ownerId, runId, testId, sourceTestId]);

  React.useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    setRecording(null); setLoading(true); setError(''); setDeleted(false); setBroken(false);
    async function refresh() {
      try {
        if (!runId || !testId || !window.electronAPI?.listRecordings) {
          if (!cancelled) setLoading(false);
          return;
        }
        const recordings = await window.electronAPI.listRecordings({ ownerId, runId });
        if (!cancelled) {
          const found = recordings.filter(item => item.testId === (sourceTestId || testId))
            .sort((a, b) => b.startedAt - a.startedAt)[0] || null;
          setRecording(found);
          setLoading(false);
          if ((!found && running) || (found && ['starting', 'recording', 'finalizing'].includes(found.status))) {
            timer = setTimeout(() => { void refresh(); }, 2000);
          }
        }
      } catch {
        if (!cancelled) { setError('Could not read recordings on this machine.'); setLoading(false); }
      }
    }
    void refresh();
    // Finalization may outlive a disconnected stream. Stop polling terminal files.
    return () => { cancelled = true; clearTimeout(timer); };
  }, [ownerId, runId, testId, sourceTestId, running]);

  const seek = React.useCallback((offsetMs: number) => {
    setExpanded(true);
    pendingSeek.current = offsetMs;
    const element = video.current;
    if (!element || !playable || element.readyState < 1) return;
    element.currentTime = Math.min(Math.max(0, offsetMs / 1000),
      Number.isFinite(element.duration) ? element.duration : offsetMs / 1000);
    pendingSeek.current = null;
    requestAnimationFrame(() => { if (element.isConnected) element.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); });
  }, [playable]);
  React.useImperativeHandle(ref, () => ({
    seekStep: stepNumber => {
      const marker = recording?.markers.find(item => item.stepNumber === stepNumber);
      if (marker) seek(Math.max(0, marker.offsetMs - 1000));
    },
  }), [recording, seek]);

  if (!testId) return null;
  const capturing = recording?.status === 'recording' || recording?.status === 'starting';
  const finalizing = recording?.status === 'finalizing';

  return (
    <section className="mx-2 mt-4 shrink-0 overflow-hidden rounded-xl border border-border bg-card" aria-label="Test recording">
      <button type="button" aria-expanded={expanded} aria-controls={contentId}
        className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-muted/30"
        onClick={() => { if (expanded) video.current?.pause(); setExpanded(!expanded); }}>
        <Video className="size-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium">Test recording</span>
          <span className="block text-[11px] text-muted-foreground">Only on this machine{recording?.durationMs ? ` · ${clock(recording.durationMs)}` : ''}</span>
        </span>
        {capturing && <span className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-red-600"><span aria-hidden="true" className="recording-indicator size-2 rounded-full bg-red-500" />Recording</span>}
        {finalizing && <span className="text-xs text-muted-foreground">Saving…</span>}
        {!capturing && !finalizing && recording?.status === 'unavailable' && <span className="text-xs text-amber-700">Unavailable</span>}
        {!capturing && !finalizing && recording?.status === 'partial' && <span className="text-xs text-amber-700">Partial</span>}
        {playable && <span className="text-xs text-muted-foreground">{expanded ? 'Hide video' : 'View video'}</span>}
        <ChevronDown className={`size-4 shrink-0 text-muted-foreground transition-transform ${expanded ? 'rotate-180' : ''}`} />
      </button>
      <div id={contentId} hidden={!expanded} className="border-t border-border p-4">
      {sourceTestId && <p className="mb-3 text-xs text-muted-foreground">Evidence from the test that verified this result. This test was not recorded separately.</p>}
      {recording?.status === 'partial' && <p className="mb-3 text-xs text-amber-700">Partial recording — execution or recording was interrupted.</p>}
      {playable && recording && (
        <>
          <div className="flex justify-center rounded-lg border border-border bg-muted/30 p-2">
            <video key={recording.id} ref={video} src={recording.playbackUrl} controls preload={expanded ? 'auto' : 'metadata'}
              className="max-h-[440px] max-w-full rounded-md bg-black object-contain"
              onLoadedMetadata={() => { if (pendingSeek.current !== null) seek(pendingSeek.current); }}
              onError={() => setBroken(true)} />
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
            <span className="text-muted-foreground">{clock(recording.durationMs)} · {(recording.sizeBytes / 1048576).toFixed(1)} MB · WebM</span>
            <label className="ml-auto flex items-center gap-1.5">Speed
              <select defaultValue="1" aria-label="Playback speed" className="rounded border bg-background p-1"
                onChange={event => { if (video.current) video.current.playbackRate = Number(event.target.value); }}>
                {[0.5, 1, 1.5, 2].map(rate => <option key={rate} value={rate}>{rate}×</option>)}
              </select>
            </label>
            <button disabled={busy} className="inline-flex items-center gap-1 hover:text-primary disabled:opacity-50" onClick={async () => {
              setBusy(true); setError('');
              try { await window.electronAPI.exportRecording({ ownerId, id: recording.id }); }
              catch { setError('Could not export this recording.'); }
              finally { setBusy(false); }
            }}><Download className="size-3.5" />Download</button>
          </div>
          {recording.markers.length > 0 && <div className="mt-3 flex max-h-24 flex-wrap gap-2 overflow-y-auto" aria-label="Recorded activity timestamps">
            {recording.markers.map((marker, index) => <button key={index}
              className="rounded-md border px-2 py-1 text-xs text-muted-foreground hover:border-primary hover:text-primary"
              onClick={() => seek(Math.max(0, marker.offsetMs - 1000))}>
              {clock(marker.offsetMs)} · Step {marker.stepNumber}
            </button>)}
          </div>}
        </>
      )}
      {!playable && <p className="text-xs leading-relaxed text-muted-foreground">
        {loading ? <><Loader2 className="mr-1 inline size-3 animate-spin" />Looking for local recording…</>
          : broken ? 'This recording could not be played. You can try downloading the saved file.'
          : capturing ? 'Recording the selected app window. Video will be available when this test ends. No audio is recorded.'
          : finalizing ? 'Finishing the recording…'
          : deleted ? 'Recording deleted from this machine.'
          : recording?.status === 'unavailable' ? 'Recording unavailable for this test.'
          : running ? 'Preparing local recording…'
          : 'No recording is available on this machine. Older runs and runs from other machines may not have local evidence.'}
      </p>}
      {recording?.error && <p className="mt-2 text-xs text-amber-700">{recording.error}</p>}
      {error && <p role="alert" className="mt-2 text-xs text-red-600">{error}</p>}
      {recording && !capturing && !finalizing && <div className="mt-3 flex items-center justify-end gap-3">
        {broken && <button className="text-xs underline" onClick={() => { void window.electronAPI.exportRecording({ ownerId, id: recording.id }).catch(() => setError('Could not export recording.')); }}>Download saved file</button>}
        <button disabled={busy} className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-red-600" onClick={async () => {
          if (!window.confirm('Delete this recording from this machine? This cannot be undone. Test results will be kept.')) return;
          setBusy(true); setError('');
          try { await window.electronAPI.deleteRecording({ ownerId, id: recording.id }); setRecording(null); setDeleted(true); onDeleted?.(); }
          catch { setError('Could not delete this recording.'); }
          finally { setBusy(false); }
        }}><Trash2 className="size-3.5" />Delete recording</button>
      </div>}
      </div>
    </section>
  );
});
