export interface RecordingMarker {
  stepNumber: number;
  offsetMs: number;
}

export interface LocalRecording {
  id: string;
  ownerId: string;
  featureId: string;
  runId: string;
  testId: string;
  title?: string;
  status: 'starting' | 'recording' | 'finalizing' | 'ready' | 'partial' | 'unavailable';
  startedAt: number;
  durationMs: number;
  sizeBytes: number;
  mimeType: string;
  width?: number;
  height?: number;
  error?: string;
  markers: RecordingMarker[];
  playbackUrl?: string;
}

export interface RecordingBridge {
  port: number;
  token: string;
}
