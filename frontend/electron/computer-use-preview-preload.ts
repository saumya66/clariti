import { contextBridge, ipcRenderer } from 'electron';
contextBridge.exposeInMainWorld('computerUsePreview', {
  onState: (listener: (state: unknown) => void) => ipcRenderer.on('computer-use-preview-state', (_event, state) => listener(state)),
  control: (command: string) => ipcRenderer.invoke('computer-use-preview-control', command),
});
