import * as React from 'react';
import { LocalEvidencePanel } from './LocalEvidencePanel';
import type { LocalRecording } from '@/types/recordings';

const ignorePlayable = () => {};

/** Opens videos without fetching projects, tests, or results from the cloud. */
export function LocalRecordingsLibrary({ ownerId }: { ownerId: string }) {
  const [recordings, setRecordings] = React.useState<LocalRecording[]>([]);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [error, setError] = React.useState('');
  const [loading, setLoading] = React.useState(true);
  const [revision, refresh] = React.useReducer(value => value + 1, 0);
  React.useEffect(() => {
    let cancelled = false;
    setLoading(true); setError('');
    if (!window.electronAPI?.listRecordings) {
      setError('Local recordings are available in the Clariti desktop app.'); setLoading(false);
      return;
    }
    window.electronAPI.listRecordings({ ownerId }).then(items => {
      if (!cancelled) setRecordings(items.sort((a, b) => b.startedAt - a.startedAt));
    }).catch(() => { if (!cancelled) setError('Could not read local recordings.'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [ownerId, revision]);
  const selected = recordings.find(item => item.id === selectedId);
  return <section className="rounded-xl border bg-card p-5">
    <div className="flex items-center justify-between gap-3">
      <h2 className="text-sm font-semibold">Local recordings</h2>
      <button onClick={() => refresh()} className="text-xs text-primary hover:underline">Refresh</button>
    </div>
    <p className="mt-1 text-xs text-muted-foreground">Saved only on this machine. Open these videos offline, including after restarting Clariti.</p>
    {error && <p role="alert" className="mt-3 text-xs text-destructive">{error}</p>}
    {loading && <p className="mt-3 text-xs text-muted-foreground">Loading recordings…</p>}
    {!loading && !error && recordings.length === 0 && <p className="mt-3 text-xs text-muted-foreground">No local recordings yet. Run a test to create one.</p>}
    <div className="mt-3 max-h-60 space-y-1 overflow-y-auto">
      {recordings.map(item => <button key={item.id} onClick={() => setSelectedId(item.id)}
        aria-label={`Open recording for ${item.title || `Test ${item.testId}`}`}
        className={`w-full rounded-lg border px-3 py-2 text-left text-xs ${selectedId === item.id ? 'border-primary bg-primary/5' : 'border-transparent hover:bg-muted/50'}`}>
        <span className="block truncate font-medium">{item.title || `Test ${item.testId}`}</span>
        <span className="mt-1 block text-muted-foreground">{new Date(item.startedAt).toLocaleString()} · {item.status}</span>
      </button>)}
    </div>
    {selected && <LocalEvidencePanel key={selected.id} ownerId={ownerId} runId={selected.runId}
      testId={selected.testId} running={['starting', 'recording'].includes(selected.status)}
      onPlayableChange={ignorePlayable} onDeleted={() => { setSelectedId(null); refresh(); }} />}
  </section>;
}
