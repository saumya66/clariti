// Used only by the isolated native smoke test, not included in the app bundle.
import * as React from 'react';
import { createRoot } from 'react-dom/client';
import { LocalEvidencePanel } from '../src/components/LocalEvidencePanel';
import { LocalRecordingsLibrary } from '../src/components/LocalRecordingsLibrary';
import { ScreenRecordingNotice } from '../src/components/ScreenRecordingNotice';
import { Sidebar, SidebarInset, SidebarProvider, SidebarTrigger } from '../src/components/ui/sidebar';
import type { EvidencePlayerHandle } from '../src/components/LocalEvidencePanel';

const evidence = React.createRef<EvidencePlayerHandle>();

createRoot(document.getElementById('root')!).render(
  <div className="flex h-screen flex-col overflow-hidden">
  <header className="h-12 shrink-0 border-b p-3 text-center">Clariti</header>
  <SidebarProvider className="min-h-0 flex-1 overflow-hidden" data-app-header>
    <Sidebar collapsible="icon"><div className="p-3"><SidebarTrigger />Clariti</div></Sidebar>
    <SidebarInset className="min-h-0 overflow-hidden">
    <ScreenRecordingNotice />
  <main className="overflow-auto p-5">
    <h1 className="px-2 text-xl font-semibold">Checkout — Passed</h1>
    <p className="mt-2 px-2 text-sm text-muted-foreground">Expected: the checkout window responds to the test.</p>
    <button id="watch-step" className="px-2 text-xs underline" onClick={() => evidence.current?.seekStep(1)}>Watch step 1</button>
    <LocalEvidencePanel ref={evidence} ownerId="smoke" runId="run" testId="test" running={false}
      onPlayableChange={playable => { document.body.dataset.playable = String(playable); }} />
    <LocalEvidencePanel ownerId="smoke" runId="partial-run" testId="partial-test" running={true}
      onPlayableChange={() => {}} />
    <LocalRecordingsLibrary ownerId="smoke" />
  </main>
    </SidebarInset>
  </SidebarProvider>
  </div>
);
