import { useEffect, useState } from 'react';
import type { LocalRecording } from '../../types/recordings';

/** Reuses Clariti's local recording lifecycle and export UI contract. */
export function SessionRecordings({ ownerId, sessionId, running }: { ownerId: string; sessionId: string; running: boolean }) {
  const [items, setItems] = useState<LocalRecording[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false; let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const values = await window.electronAPI.listRecordings({ ownerId, runId: sessionId });
        if (cancelled) return;
        setItems(values.sort((a, b) => a.startedAt - b.startedAt));
        if (running || values.some(v => ['starting', 'recording', 'finalizing'].includes(v.status))) timer = setTimeout(refresh, 1500);
      } catch { if (!cancelled) setError('Could not read local recordings.'); }
    };
    void refresh(); return () => { cancelled = true; clearTimeout(timer); };
  }, [ownerId, sessionId, running]);
  return <details className="max-h-80 overflow-auto border-t"><summary className="cursor-pointer px-4 py-3 text-xs font-medium">Local recordings {items.length ? `(${items.length})` : ''}</summary>
    <div className="space-y-3 px-4 pb-4">{error && <p className="text-xs text-red-600">{error}</p>}{!items.length && <p className="text-xs text-muted-foreground">{running ? 'Starting recording…' : 'No recording was saved for this experiment.'}</p>}
      {items.map(item => <div key={item.id} className="rounded-lg border p-2"><div className="mb-2 flex items-center justify-between text-xs"><span>{item.title || 'App window'} · {item.status}</span>
        {item.playbackUrl && <button className="underline" onClick={() => window.electronAPI.exportRecording({ ownerId, id: item.id })}>Export video</button>}</div>
        {item.playbackUrl && <video className="max-h-56 w-full rounded bg-black" src={item.playbackUrl} controls preload="metadata" />}
        {item.error && <p className="text-xs text-amber-700">{item.error}</p>}
      </div>)}
    </div>
  </details>;
}
