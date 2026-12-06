import type { WindowFrame } from '../../types/computer-use';

/** A shared coordinate-aligned mirror; its pointer is not the physical cursor. */
export function WindowPreview({ frame }: { frame: WindowFrame | null }) {
  if (!frame) return <div className="flex min-h-72 items-center justify-center text-sm text-muted-foreground">The selected app will appear here when you run a task.</div>;
  return <div className="relative mx-auto w-full overflow-hidden rounded-lg bg-zinc-950" style={{ aspectRatio: `${frame.width}/${frame.height}` }}>
    <img className="block h-full w-full" src={`data:image/png;base64,${frame.image}`} alt={`Capture of ${frame.window.app_name}: ${frame.window.title}`} />
    {frame.cursor && <svg aria-label="Agent pointer" className="pointer-events-none absolute h-7 w-5 drop-shadow" viewBox="0 0 20 28"
      style={{ left: `${100 * frame.cursor.x / frame.window.bounds.width}%`, top: `${100 * frame.cursor.y / frame.window.bounds.height}%` }}>
      <path d="M1 1 L1 22 L6 16 L11 27 L16 24 L10 14 L19 14 Z" fill="#548cff" stroke="white" strokeWidth="1.5" />
    </svg>}
  </div>;
}
