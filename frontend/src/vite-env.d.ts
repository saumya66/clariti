/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_CLOUD_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

interface Window {
  electronAPI: {
    getBackendUrl: () => Promise<string>;
    platform: string;
    getComputerUseBridge: () => Promise<import('./types/computer-use').NativeBridge>;
    computerUseCall: (method: string, params?: Record<string, unknown>) => Promise<unknown>;
    showComputerUsePreview: (connection: import('./types/computer-use').PreviewConnection) => Promise<void>;
    hideComputerUsePreview: () => Promise<void>;
    requestUserAttention: () => Promise<void>;
    getRecordingBridge: () => Promise<import('./types/recordings').RecordingBridge>;
    listRecordings: (query: { ownerId: string; runId?: string }) => Promise<import('./types/recordings').LocalRecording[]>;
    deleteRecording: (query: { ownerId: string; id: string }) => Promise<void>;
    exportRecording: (query: { ownerId: string; id: string }) => Promise<void>;
    checkPermissions: () => Promise<{ screen_recording: boolean; accessibility: boolean }>;
    requestScreenRecording: () => Promise<boolean>;
    requestAccessibility: () => Promise<boolean>;
  };
}
