import { getBaseUrl } from './config';
import { useAuthStore } from '../store/authStore';
import type { AppWindow, ComputerUseSession, NativeStatus, PreviewConnection, WindowFrame } from '../types/computer-use';

export const isDesktopComputerUse = () => !!window.electronAPI?.computerUseCall;
export async function nativeStatus(): Promise<NativeStatus> {
  if (!isDesktopComputerUse()) return { supported: false, accessibility: false, screen_recording: false, private_input_available: false };
  return window.electronAPI.computerUseCall('status') as Promise<NativeStatus>;
}
export const nativeWindows = () => window.electronAPI.computerUseCall('windows') as Promise<AppWindow[]>;
export const previewWindow = (window: AppWindow) => globalThis.window.electronAPI.computerUseCall('preview_window', { pid: window.pid, window_id: window.id }) as Promise<WindowFrame>;
export const requestNativePermission = (kind: 'accessibility' | 'screen_recording') =>
  window.electronAPI.computerUseCall('request_permissions', { kind });

async function request<T>(path: string, token: string, body?: unknown): Promise<T> {
  const response = await fetch((await getBaseUrl()) + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : 'Computer Use request failed.');
  return value;
}
export async function createComputerUseSession(window: AppWindow, instruction: string, record: boolean) {
  const bridge = await globalThis.window.electronAPI.getComputerUseBridge();
  const recording_bridge = record ? await globalThis.window.electronAPI.getRecordingBridge().catch(() => null) : null;
  return request<ComputerUseSession & { control_token: string }>('/computer-use/sessions', useAuthStore.getState().token || '', {
    bridge, window, instruction, recording_bridge, owner_id: useAuthStore.getState().user?.id || 'local',
  });
}
export const getComputerUseSession = (id: string, token: string) => request<ComputerUseSession>(`/computer-use/sessions/${id}`, token);
export const controlComputerUseSession = (id: string, token: string, command: string, text = '') =>
  request<ComputerUseSession>(`/computer-use/sessions/${id}/control`, token, { command, text });
export async function showComputerUsePreview(id: string, controlToken: string) {
  const value: PreviewConnection = { sessionId: id, controlToken, baseUrl: await getBaseUrl() };
  await window.electronAPI.showComputerUsePreview(value);
}
