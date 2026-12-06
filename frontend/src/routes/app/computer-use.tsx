import { useEffect, useRef, useState } from 'react';
import { createFileRoute, Link } from '@tanstack/react-router';
import { AppWindow as WindowIcon, ArrowUp, Check, ChevronDown, ExternalLink, Loader2, Monitor, Pause, Play, RefreshCw, Square } from 'lucide-react';
import { nativeStatus, nativeWindows, previewWindow, requestNativePermission, isDesktopComputerUse } from '../../api/computer-use';
import { useComputerUseStore } from '../../store/computerUseStore';
import { WindowPreview } from '../../components/computer-use/WindowPreview';
import { SessionRecordings } from '../../components/computer-use/SessionRecordings';
import { useAuthStore } from '../../store/authStore';
import type { AppWindow, NativeStatus, WindowFrame } from '../../types/computer-use';

export const Route = createFileRoute('/app/computer-use')({ component: ComputerUsePage });

function ComputerUsePage() {
  const store = useComputerUseStore();
  const [status, setStatus] = useState<NativeStatus | null>(null);
  const [windows, setWindows] = useState<AppWindow[]>([]);
  const [selected, setSelected] = useState('');
  const [selectedFrame, setSelectedFrame] = useState<WindowFrame | null>(null);
  const [instruction, setInstruction] = useState('');
  const [answer, setAnswer] = useState('');
  const [setupError, setSetupError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const messages = useRef<HTMLDivElement>(null);
  const session = store.session;
  const ownerId = useAuthStore(s => s.user?.id || 'local');
  const signedIn = useAuthStore(s => !!s.token);
  const running = !!session && ['running', 'paused', 'needs_input'].includes(session.status);
  const canFollowUp = !!session && (running || session.status === 'completed');
  const permitted = status?.supported && status.accessibility && status.screen_recording && status.private_input_available;
  async function refresh() {
    setLoading(true); setSetupError(null);
    try {
      const current = await nativeStatus(); setStatus(current);
      if (current.supported && current.screen_recording) setWindows(await nativeWindows());
    } catch (error) { setSetupError(error instanceof Error ? error.message : String(error)); }
    finally { setLoading(false); }
  }
  useEffect(() => { void refresh(); }, []);
  useEffect(() => {
    let cancelled = false;
    const target = windows.find(w => `${w.pid}:${w.id}` === selected);
    if (!target || session) { setSelectedFrame(null); return; }
    void previewWindow(target).then(frame => { if (!cancelled) setSelectedFrame(frame); }).catch(error => { if (!cancelled) setSetupError(String(error)); });
    return () => { cancelled = true; };
  }, [selected, windows, !!session]);
  useEffect(() => { if (messages.current) messages.current.scrollTop = messages.current.scrollHeight; }, [session?.messages.length, session?.question]);
  const submit = async () => {
    if (!instruction.trim()) return;
    if (session) { if (canFollowUp) await store.control('message', instruction.trim()); }
    else {
      const window = windows.find(w => `${w.pid}:${w.id}` === selected);
      if (!window || !permitted) return;
      await store.start(window, instruction.trim());
    }
    if (!useComputerUseStore.getState().error) setInstruction('');
  };
  const exportLog = () => {
    if (!session) return;
    const { frame: _frame, ...log } = session;
    const url = URL.createObjectURL(new Blob([JSON.stringify(log, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = `computer-use-${session.id}.json`; link.click(); URL.revokeObjectURL(url);
  };
  return <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
    <header className="flex items-center justify-between gap-4 border-b bg-white px-7 py-5">
      <div><h1 className="flex items-center gap-2 text-lg font-semibold"><Monitor className="size-5" /> Computer Use <span className="rounded-md bg-violet-100 px-2 py-0.5 text-[10px] font-semibold text-violet-700">POC</span></h1>
        <p className="mt-1 text-xs text-muted-foreground">Choose an app, describe a task, and keep working while Claude handles it.</p></div>
      <div className="flex items-center gap-2">
        {!signedIn && <Link to="/login" onClick={() => useAuthStore.getState().clearAuth()} className="rounded-lg border border-border px-3 py-2 text-xs">Sign in to Clariti</Link>}
        <button className="rounded-lg border px-3 py-2 text-xs disabled:opacity-40" onClick={() => store.reset()} disabled={running || store.busy}>New session</button>
        {session && <button className="rounded-lg border px-3 py-2 text-xs" onClick={exportLog}>Export log</button>}
      </div>
    </header>
    {(setupError || store.error) && <div role="alert" className="mx-6 mt-4 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{setupError || store.error}</div>}
    {(!status || !permitted) && <div className="mx-6 mt-4 rounded-xl border bg-white p-4 text-sm">
      {!isDesktopComputerUse() ? <p>Open this playground in the Clariti desktop app. The POC requires macOS 14 or newer.</p> :
      status && !status.supported ? <p>Background Computer Use currently requires macOS 14 or newer.</p> : <>
        <p className="font-medium">Allow Clariti to see and control the selected app</p>
        <p className="mt-1 text-xs text-muted-foreground">Enable Accessibility and Screen Recording in macOS settings. Screen Recording changes may require reopening Clariti.</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button className="rounded-lg border px-3 py-2 text-xs" onClick={async () => { try { await requestNativePermission('accessibility'); await refresh(); } catch (e) { setSetupError(String(e)); } }}>{status?.accessibility ? '✓ Accessibility' : 'Allow Accessibility'}</button>
          <button className="rounded-lg border px-3 py-2 text-xs" onClick={async () => { try { await requestNativePermission('screen_recording'); await refresh(); } catch (e) { setSetupError(String(e)); } }}>{status?.screen_recording ? '✓ Screen Recording' : 'Allow Screen Recording'}</button>
          <button className="rounded-lg px-3 py-2 text-xs underline" onClick={refresh}>Check again</button>
        </div>
        {status?.accessibility && status.screen_recording && !status.private_input_available && <p className="mt-2 text-red-600">The native background input route is unavailable on this Mac.</p>}
      </>}
    </div>}
    <div className="grid min-h-0 flex-1 grid-cols-[minmax(340px,0.85fr)_minmax(360px,1.15fr)] gap-5 overflow-hidden p-6">
      <section className="flex min-h-0 flex-col rounded-2xl border bg-white">
        <div className="border-b p-4">
          <label className="mb-2 block text-xs font-medium text-muted-foreground" htmlFor="target-window">Application window</label>
          <div className="flex gap-2"><div className="relative min-w-0 flex-1"><WindowIcon className="pointer-events-none absolute left-3 top-3 size-4 text-muted-foreground" />
            <select id="target-window" className="w-full appearance-none rounded-lg border bg-white py-2.5 pl-9 pr-7 text-xs disabled:opacity-60" value={session ? `${session.window.pid}:${session.window.id}` : selected} onChange={e => setSelected(e.target.value)} disabled={!!session || loading}>
              <option value="">Select a window…</option>
              {session && !windows.some(w => w.id === session.window.id && w.pid === session.window.pid) && <option value={`${session.window.pid}:${session.window.id}`}>{session.window.app_name} — {session.window.title}</option>}
              {windows.map(w => <option key={`${w.pid}:${w.id}`} value={`${w.pid}:${w.id}`}>{w.app_name} — {w.title}</option>)}
            </select><ChevronDown className="pointer-events-none absolute right-2 top-3 size-4 text-muted-foreground" /></div>
            <button aria-label="Refresh app windows" className="rounded-lg border px-3 disabled:opacity-40" onClick={refresh} disabled={loading || !!session}>{loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}</button>
          </div>
          <p className="mt-2 text-[11px] text-muted-foreground">The selected app and its windows/dialogs. Other apps stay outside this session.</p>
          <label className="mt-2 flex items-center gap-2 text-[11px] text-muted-foreground"><input type="checkbox" checked={store.record} disabled={!!session} onChange={e => store.setRecord(e.target.checked)} />Record this experiment locally</label>
        </div>
        <div ref={messages} className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          {!session && <div className="py-8 text-center text-sm text-muted-foreground"><p className="font-medium text-foreground">What would you like to try?</p><p className="mx-auto mt-2 max-w-xs text-xs leading-relaxed">For example: “Fill out this form using these values, then check the confirmation.” You can ask for swipes, shortcuts, scrolling, and other test actions.</p></div>}
          {session?.messages.map((m, i) => <div key={i} className={`whitespace-pre-wrap rounded-xl px-4 py-3 text-sm leading-relaxed ${m.role === 'user' ? 'ml-7 bg-violet-50 text-violet-950' : 'mr-5 bg-zinc-50'}`}><div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{m.role === 'user' ? 'You' : 'Claude'}</div>{m.text}</div>)}
          {running && <div aria-live="polite" className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className={`size-3.5 ${session?.status === 'running' ? 'animate-spin' : ''}`} />{session?.phase}</div>}
          {session && !running && <div className={`rounded-lg p-3 text-xs ${session.status === 'completed' ? 'bg-emerald-50 text-emerald-800' : 'bg-amber-50 text-amber-900'}`}>{session.phase}</div>}
        </div>
        {session?.question && <form className="mx-4 mb-3 rounded-xl border border-amber-200 bg-amber-50 p-3" onSubmit={e => { e.preventDefault(); void store.control('answer', answer); setAnswer(''); }}>
          <p className="mb-2 text-sm">{session.question}</p><div className="flex gap-2"><input aria-label="Requested information" type="password" autoComplete="off" value={answer} onChange={e => setAnswer(e.target.value)} className="min-w-0 flex-1 rounded-lg border bg-white p-2 text-sm" /><button className="rounded-lg bg-amber-900 px-3 text-xs text-white" disabled={!answer}>Send</button></div><p className="mt-1 text-[10px] text-muted-foreground">Only used for this task. Omitted from the activity log.</p>
        </form>}
        <div className="border-t p-3"><textarea aria-label="Task instructions" className="w-full resize-none rounded-lg border-0 bg-zinc-50 p-3 text-sm outline-none focus:ring-1 focus:ring-violet-300" rows={3}
          placeholder={session ? canFollowUp ? 'Add an instruction or ask a follow-up…' : 'Start a new session to try again.' : 'Tell Claude what to do in the selected app…'} value={instruction} onChange={e => setInstruction(e.target.value)} disabled={!!session && !canFollowUp}
          onKeyDown={e => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); void submit(); } }} />
          <div className="mt-2 flex items-center justify-between"><span className="text-[10px] text-muted-foreground">Uses Clariti’s Claude configuration · ⌘ Enter to send</span>
            <button className="flex items-center gap-1.5 rounded-lg bg-violet-600 px-4 py-2 text-xs font-medium text-white disabled:opacity-40" disabled={!instruction.trim() || store.busy || (!session && (!selected || !permitted)) || (!!session && !canFollowUp)} onClick={submit}>{store.busy ? <Loader2 className="size-3.5 animate-spin" /> : <ArrowUp className="size-3.5" />}{session ? 'Send' : 'Run'}</button>
          </div>
        </div>
      </section>
      <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl border bg-white">
        <div className="flex items-center justify-between border-b px-4 py-3"><div className="flex items-center gap-2 text-xs font-medium"><span className={`size-2 rounded-full ${running ? 'animate-pulse bg-emerald-500' : 'bg-zinc-300'}`} />{running ? 'Live app preview' : session ? 'Last observed app state' : 'App preview'}</div>
          <div className="flex gap-2">{running && <><button aria-label={session?.status === 'paused' ? 'Resume task' : 'Pause task'} className="rounded-lg border p-2" disabled={session?.status === 'needs_input'} onClick={() => store.control(session?.status === 'paused' ? 'resume' : 'pause')}>{session?.status === 'paused' ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}</button><button aria-label="Stop task" className="rounded-lg border p-2 text-red-600" onClick={() => store.control('stop')}><Square className="size-3.5" /></button></>}
            <button className="flex items-center gap-1 rounded-lg border px-2 py-1 text-xs disabled:opacity-40" disabled={!session} onClick={() => store.popOut()}><ExternalLink className="size-3.5" />Pop out</button>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-auto bg-zinc-100 p-3"><WindowPreview frame={session?.frame || selectedFrame} /></div>
        {session?.recording_error && <p className="px-4 py-2 text-xs text-amber-700">{session.recording_error}</p>}
        {session && store.record && <SessionRecordings ownerId={ownerId} sessionId={session.id} running={running} />}
        <div className="flex items-center justify-between border-y px-4 py-2 text-[11px] text-muted-foreground"><label className="flex items-center gap-2"><input type="checkbox" checked={store.autoFloat} onChange={e => store.setAutoFloat(e.target.checked)} />Float preview when a task starts</label><span>{session ? `${session.turns} / ${session.max_turns} turns` : 'Session-local experiments'}</span></div>
        <details className="max-h-44 overflow-auto" open={!!session?.activity.length}><summary className="cursor-pointer px-4 py-3 text-xs font-medium">Activity {session?.activity.length ? `(${session.activity.length})` : ''}</summary>
          <div className="space-y-2 px-4 pb-4">{session?.activity.map(a => <div key={a.id} className="flex gap-2 text-xs">{a.success ? <Check className="mt-0.5 size-3 text-emerald-600" /> : <span className="text-red-500">!</span>}<span>{a.label}{a.error && <span className="mt-1 block text-red-600">{a.error}</span>}</span></div>)}</div>
        </details>
      </section>
    </div>
  </div>;
}
