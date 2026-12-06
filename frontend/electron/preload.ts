import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('electronAPI', {
  getBackendUrl: () => ipcRenderer.invoke('get-backend-url'),
  platform: process.platform,
  getComputerUseBridge: () => ipcRenderer.invoke('computer-use-bridge'),
  computerUseCall: (method: string, params: Record<string, unknown> = {}) => ipcRenderer.invoke('computer-use-call', method, params),
  showComputerUsePreview: (connection: import('../src/types/computer-use').PreviewConnection) => ipcRenderer.invoke('computer-use-preview-show', connection),
  hideComputerUsePreview: () => ipcRenderer.invoke('computer-use-preview-hide'),
  requestUserAttention: () => ipcRenderer.invoke('request-user-attention'),
  getRecordingBridge: () => ipcRenderer.invoke('recording-bridge'),
  listRecordings: (query: { ownerId: string; runId?: string }) => ipcRenderer.invoke('recordings-list', query),
  deleteRecording: (query: { ownerId: string; id: string }) => ipcRenderer.invoke('recordings-delete', query),
  exportRecording: (query: { ownerId: string; id: string }) => ipcRenderer.invoke('recordings-export', query),

  // macOS permission checking — reads Clariti.app TCC status via systemPreferences
  checkPermissions: (): Promise<{ screen_recording: boolean; accessibility: boolean }> =>
    ipcRenderer.invoke('check-permissions'),

  // Opens System Preferences → Screen Recording so the user can grant access.
  requestScreenRecording: (): Promise<boolean> =>
    ipcRenderer.invoke('request-screen-recording'),

  // Opens System Preferences → Accessibility (prompts if not yet decided).
  requestAccessibility: (): Promise<boolean> =>
    ipcRenderer.invoke('request-accessibility'),
});
