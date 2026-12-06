import { contextBridge, ipcRenderer } from 'electron';

// Dedicated capture renderer: it cannot access arbitrary files or application IPC.
contextBridge.exposeInMainWorld('recordingWorker', {
  onCommand: (callback: (command: unknown) => void) =>
    ipcRenderer.on('recording-command', (_event, command) => callback(command)),
  emit: (event: unknown) => ipcRenderer.invoke('recording-worker-event', event),
});
