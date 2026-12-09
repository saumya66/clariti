export interface NativeBridge { base_url: string; token: string }
export interface AppWindow {
  id: string; pid: number; title: string; app_name: string; bundle_id: string;
  bounds: { left: number; top: number; width: number; height: number };
}
export interface NativeStatus {
  supported: boolean; screen_recording: boolean; accessibility: boolean; private_input_available: boolean;
}
export interface WindowFrame {
  window: AppWindow; image: string; width: number; height: number; cursor?: { x: number; y: number };
  capture_backend?: 'screen_capture_kit' | 'window_server';
}
export type SessionStatus = 'ready' | 'running' | 'paused' | 'needs_input' | 'completed' | 'stopped' | 'error';
export interface ComputerUseSession {
  id: string; status: SessionStatus; phase: string; window: AppWindow; frame: WindowFrame | null;
  turns: number; max_turns: number; question: string | null;
  recording_error?: string | null;
  messages: { role: 'user' | 'assistant'; text: string }[];
  activity: { id: string; label: string; success: boolean; error?: string; timestamp: number }[];
}
export interface PreviewConnection { sessionId: string; controlToken: string; baseUrl: string }
