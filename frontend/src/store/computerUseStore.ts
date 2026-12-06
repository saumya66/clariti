import { create } from 'zustand';
import { useAuthStore } from './authStore';
import type { AppWindow, ComputerUseSession } from '../types/computer-use';
import { createComputerUseSession, getComputerUseSession, controlComputerUseSession, showComputerUsePreview } from '../api/computer-use';

const active = (s: ComputerUseSession | null) => !!s && ['running', 'paused', 'needs_input'].includes(s.status);
let pollTimer: ReturnType<typeof setInterval> | null = null;
let polling = false;
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

interface ComputerUseState {
  session: ComputerUseSession | null; token: string | null; busy: boolean; error: string | null; autoFloat: boolean; record: boolean;
  setAutoFloat(value: boolean): void;
  setRecord(value: boolean): void;
  start(window: AppWindow, instruction: string): Promise<void>;
  control(command: string, text?: string): Promise<void>;
  popOut(): Promise<void>;
  reset(): void;
}

/** Module-owned polling keeps tasks alive when the playground route unmounts. */
export const useComputerUseStore = create<ComputerUseState>((set, get) => {
  const stopPolling = () => { if (pollTimer) clearInterval(pollTimer); pollTimer = null; };
  const poll = async () => {
    const { session, token } = get(); if (!session || !token || polling) return;
    polling = true;
    try {
      const result = await getComputerUseSession(session.id, token);
      if (get().session?.id === session.id) {
        set({ session: result, error: null }); if (!active(result)) stopPolling();
      }
    } catch (error) { set({ error: message(error) }); }
    finally { polling = false; }
  };
  const startPolling = () => { stopPolling(); pollTimer = setInterval(poll, 500); void poll(); };
  return {
    session: null, token: null, busy: false, error: null, autoFloat: true, record: true,
    setAutoFloat: value => set({ autoFloat: value }),
    setRecord: value => set({ record: value }),
    start: async (window, instruction) => {
      if (get().busy || active(get().session)) return;
      set({ busy: true, error: null });
      try {
        const { control_token, ...session } = await createComputerUseSession(window, instruction, get().record);
        set({ session, token: control_token }); startPolling();
        if (get().autoFloat) await get().popOut();
      } catch (error) { set({ error: message(error) }); }
      finally { set({ busy: false }); }
    },
    control: async (command, text = '') => {
      const { session, token } = get(); if (!session || !token) return;
      try {
        const result = await controlComputerUseSession(session.id, token, command, text);
        if (get().session?.id !== session.id) return;
        set({ session: result, error: null });
        if (active(result)) startPolling(); else stopPolling();
      } catch (error) { if (get().session?.id === session.id) set({ error: message(error) }); }
    },
    popOut: async () => {
      const { session, token } = get(); if (!session || !token) return;
      try { await showComputerUsePreview(session.id, token); }
      catch (error) { set({ error: message(error) }); }
    },
    reset: () => {
      if (active(get().session)) return;
      stopPolling(); void window.electronAPI?.hideComputerUsePreview();
      set({ session: null, token: null, error: null });
    },
  };
});

useAuthStore.subscribe((state, previous) => {
  if (previous.token && state.token !== previous.token && useComputerUseStore.getState().session) {
    void useComputerUseStore.getState().control('stop').finally(() => useComputerUseStore.getState().reset());
  }
});
