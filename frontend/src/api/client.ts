// API Client for Clariti Backend
// Per frontend_architecture_guide: Axios with interceptors

import axios from 'axios';
import { getBaseUrl, getCloudBaseUrl } from './config';
import { useAuthStore } from '@/store/authStore';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Cloud API client (auth, projects) - calls cloud backend directly
const cloudApiClient = axios.create({
  baseURL: getCloudBaseUrl(),
  headers: {
    'Content-Type': 'application/json',
  },
});

// Local: Set baseURL from getBaseUrl, add auth token when available
apiClient.interceptors.request.use(
  async (config) => {
    config.baseURL = await getBaseUrl();
    const token = useAuthStore.getState().token;
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Cloud: Add auth token when available
cloudApiClient.interceptors.request.use(
  (config) => {
    config.baseURL = getCloudBaseUrl();
    const token = useAuthStore.getState().token;
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Response: Clear auth on 401 (invalid/expired token)
const clearAuthOn401 = (error: unknown) => {
  if ((error as { response?: { status?: number } })?.response?.status === 401) {
    useAuthStore.getState().clearAuth();
  }
  return Promise.reject(error);
};
apiClient.interceptors.response.use((r) => r, clearAuthOn401);
cloudApiClient.interceptors.response.use((r) => r, clearAuthOn401);

export default apiClient;

// Re-export for streaming (fetch required - Axios doesn't support SSE in browser)
export { getBaseUrl } from './config';

// ---- Permissions ----

export interface PermissionsStatus {
  screen_recording: boolean;
  accessibility: boolean;
}

export async function getPermissions(): Promise<PermissionsStatus> {
  // These statuses apply to backend screenshots and input automation. Electron
  // separately checks/requests its own Screen Recording access for saved videos.
  try {
    const res = await apiClient.get<PermissionsStatus>('/permissions');
    return {
      screen_recording: res.data.screen_recording ?? false,
      accessibility: res.data.accessibility ?? false,
    };
  } catch {
    return { screen_recording: false, accessibility: false };
  }
}

/**
 * Trigger the native macOS permission dialog for the given permission type
 * by calling the actual restricted API inside the backend process:
 *   - screen_recording → CGWindowListCopyWindowInfo  (fires Screen Recording prompt)
 *   - accessibility    → AXIsProcessTrustedWithOptions(prompt=True) (fires Accessibility prompt)
 *   - all              → both
 *
 * Returns the permission status after the call (may still be false if the
 * user hasn't granted yet — they'll need to toggle in System Preferences).
 */
export async function requestPermission(
  type: 'screen_recording' | 'accessibility' | 'all',
): Promise<PermissionsStatus> {
  const res = await apiClient.post<PermissionsStatus>('/permissions/request', { type });
  return res.data;
}

export interface WindowInfo {
  id: string;
  title: string;
  app_name: string;
  bounds: {
    left: number;
    top: number;
    width: number;
    height: number;
  };
}

export interface StepResult {
  step_number: number;
  current_state: string;
  action: string;
  target?: string;
  value?: string;
  reasoning: string;
  success: boolean;
  coordinates?: [number, number];
  error?: string;
}

export interface AutoResponse {
  status: 'success' | 'partial' | 'failed' | 'max_steps_reached';
  goal: string;
  success: boolean;
  steps_taken: number;
  max_steps: number;
  final_state: string;
  steps: StepResult[];
}

export interface ExecutionRequest {
  instruction: string;
  window_title: string;
  max_steps?: number;
}

// Fetch available windows
export async function getWindows(): Promise<WindowInfo[]> {
  if (window.electronAPI?.platform === 'darwin') {
    return await window.electronAPI.computerUseCall('windows') as WindowInfo[];
  }
  const response = await apiClient.get<WindowInfo[]>('/windows');
  return response.data;
}

// Check backend health
export async function checkHealth(): Promise<boolean> {
  try {
    const response = await apiClient.get('/windows', {
      timeout: 3000,
    });
    return response.status === 200;
  } catch {
    return false;
  }
}

// =============================================================================
// Auth (proxy to cloud)
// =============================================================================

export interface AuthUser {
  id: string;
  email: string;
  name?: string;
  avatar_url?: string;
  created_at: string;
  updated_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: AuthUser;
}

export async function login(email: string, password: string): Promise<AuthResponse> {
  const response = await cloudApiClient.post<AuthResponse>('/api/v1/auth/login', {
    email,
    password,
  });
  return response.data;
}

export async function register(
  email: string,
  password: string,
  name?: string
): Promise<AuthResponse> {
  const response = await cloudApiClient.post<AuthResponse>('/api/v1/auth/register', {
    email,
    password,
    name,
  });
  return response.data;
}

export async function getMe(): Promise<AuthUser> {
  const response = await cloudApiClient.get<AuthUser>('/api/v1/auth/me');
  return response.data;
}

// =============================================================================
// Projects (requires auth; proxied to cloud)
// =============================================================================

export interface Project {
  id: string;
  user_id: string;
  name: string;
  description?: string | null;
  context_summary?: string | null;
  source_memory?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreateInput {
  name: string;
  description?: string;
  context_summary?: string;
  source_memory?: string;
}

export interface ProjectUpdateInput {
  name?: string;
  description?: string;
  context_summary?: string;
  source_memory?: string | null;
}

// =============================================================================
// Features (cloud direct)
// =============================================================================

export interface Feature {
  id: string;
  project_id: string;
  name: string;
  description?: string | null;
  context_summary?: string | null;
  status: string;
  provider: string;
  created_at: string;
  updated_at: string;
}

export async function createCloudFeature(
  projectId: string,
  name: string,
  description?: string
): Promise<Feature> {
  const response = await cloudApiClient.post<Feature>('/api/v1/features/', {
    project_id: projectId,
    name,
    description,
  });
  return response.data;
}

export async function listFeaturesByProject(projectId: string): Promise<Feature[]> {
  const response = await cloudApiClient.get<Feature[]>(
    `/api/v1/features/by-project/${projectId}`
  );
  return response.data;
}

// =============================================================================
// Project Context Items (cloud direct)
// =============================================================================

export interface CloudContextItem {
  id: string;
  level: 'project' | 'feature';
  level_id: string;
  type: 'image' | 'text';
  filename?: string | null;
  /** base64 string for images; raw text content for text items */
  content?: string | null;
  file_size?: number | null;
  created_at: string;
}

export async function listProjectContextItems(projectId: string): Promise<CloudContextItem[]> {
  const response = await cloudApiClient.get<CloudContextItem[]>('/api/v1/context-items/', {
    params: { level: 'project', level_id: projectId },
  });
  return response.data;
}

export interface CloudContextUpdateCallbacks {
  onProgress?: (message: string) => void;
  onDone?: (contextSummary: string) => void;
  onError?: (message: string) => void;
}

export async function updateProjectContext(
  projectId: string,
  images: File[],
  texts: string[],
  callbacks: CloudContextUpdateCallbacks
): Promise<void> {
  const token = useAuthStore.getState().token;
  const imagePayloads = images.length > 0
    ? await Promise.all(images.map(async (f) => ({
        filename: f.name,
        content_b64: await fileToBase64(f),
        file_size: f.size,
      })))
    : [];

  const response = await streamLocalFetch(`/cloud/project/${projectId}/update-context`, {
    images: imagePayloads,
    texts,
    token,
  });

  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((err as { detail?: string }).detail || 'Request failed');
  }

  await readSSEStream(response, (event) => {
    const e = event as { event: string; message?: string; context_summary?: string };
    switch (e.event) {
      case 'progress':
        callbacks.onProgress?.(e.message ?? '');
        break;
      case 'done':
        callbacks.onDone?.(e.context_summary ?? '');
        break;
      case 'error':
        callbacks.onError?.(e.message ?? 'Unknown error');
        break;
    }
  });
}

export async function listProjects(): Promise<Project[]> {
  const response = await cloudApiClient.get<Project[]>('/api/v1/projects/');
  return response.data;
}

export async function createProject(input: ProjectCreateInput): Promise<Project> {
  const response = await cloudApiClient.post<Project>('/api/v1/projects/', input);
  return response.data;
}

export async function getProject(projectId: string): Promise<Project> {
  const response = await cloudApiClient.get<Project>(`/api/v1/projects/${projectId}`);
  return response.data;
}

export async function updateProject(
  projectId: string,
  input: ProjectUpdateInput
): Promise<Project> {
  const response = await cloudApiClient.patch<Project>(
    `/api/v1/projects/${projectId}`,
    input
  );
  return response.data;
}

export async function deleteProject(projectId: string): Promise<void> {
  await cloudApiClient.delete(`/api/v1/projects/${projectId}`);
}

// Execute autonomous task
export async function executeAuto(request: ExecutionRequest): Promise<AutoResponse> {
  const response = await apiClient.post<AutoResponse>('/auto', {
    instruction: request.instruction,
    window_title: request.window_title,
    max_steps: request.max_steps || 15,
  });
  return response.data;
}

// Get screenshot of a window
export async function getWindowScreenshot(windowTitle: string): Promise<string> {
  if (window.electronAPI?.platform === 'darwin') {
    const targets = await window.electronAPI.computerUseCall('windows') as import('../types/computer-use').AppWindow[];
    const matches = targets.filter(target => target.title === windowTitle);
    if (matches.length !== 1) throw new Error('Refresh and select a uniquely named app window.');
    const frame = await window.electronAPI.computerUseCall('preview_window', {
      pid: matches[0].pid, window_id: matches[0].id,
    }) as import('../types/computer-use').WindowFrame;
    return frame.image;
  }
  const response = await apiClient.get<{ screenshot: string }>(
    `/screenshot?window_title=${encodeURIComponent(windowTitle)}`
  );
  return response.data.screenshot;
}

// =============================================================================
// SSE Streaming Types
// =============================================================================

export interface SSEStartEvent {
  event: 'start';
  goal: string;
  window: string;
  max_steps: number;
}

export interface SSEStatusEvent {
  event: 'status';
  message: string;
}

export interface SSEStepEvent {
  event: 'step';
  step: StepResult;
}

export interface SSECompleteEvent {
  event: 'complete';
  status: string;
  success: boolean;
  steps_taken: number;
  final_state: string;
}

export interface SSEErrorEvent {
  event: 'error';
  message: string;
}

export type SSEEvent = SSEStartEvent | SSEStatusEvent | SSEStepEvent | SSECompleteEvent | SSEErrorEvent;

export interface StreamCallbacks {
  onStart?: (data: SSEStartEvent) => void;
  onStatus?: (message: string) => void;
  onStep?: (step: StepResult) => void;
  onComplete?: (data: SSECompleteEvent) => void;
  onError?: (message: string) => void;
}

// =============================================================================
// Feature Context Types
// =============================================================================

export interface ContextItem {
  id: string;
  type: 'image' | 'document' | 'video' | 'text';
  source_name: string;
  extracted: Record<string, unknown>;
  created_at: string;
}

export interface FeatureContext {
  id: string;
  name: string;
  description: string;
  status: 'draft' | 'ready' | 'processing' | 'completed';
  created_at: string;
  items: ContextItem[];
  summary: {
    total_items: number;
    images: number;
    documents: number;
    videos: number;
    text_notes: number;
  };
}

export interface CreateContextRequest {
  name: string;
  description?: string;
}

// =============================================================================
// Feature Context API
// =============================================================================

export async function createFeatureContext(request: CreateContextRequest): Promise<{
  context_id: string;
  name: string;
  created_at: string;
}> {
  const response = await apiClient.post('/feature/create', request);
  return response.data;
}

export async function listFeatureContexts(): Promise<FeatureContext[]> {
  const response = await apiClient.get<{ contexts: FeatureContext[] }>('/feature/list');
  return response.data.contexts;
}

export async function getFeatureContext(contextId: string): Promise<FeatureContext> {
  const response = await apiClient.get<{ context: FeatureContext }>(`/feature/${contextId}`);
  return response.data.context;
}

export async function deleteFeatureContext(contextId: string): Promise<void> {
  await apiClient.delete(`/feature/${contextId}`);
}

export async function addImageToContext(
  contextId: string,
  file: File,
  additionalContext?: string
): Promise<ContextItem> {
  const formData = new FormData();
  formData.append('file', file);
  if (additionalContext) {
    formData.append('additional_context', additionalContext);
  }
  const response = await apiClient.post<ContextItem>(`/feature/${contextId}/image`, formData);
  return response.data;
}

export async function addDocumentToContext(
  contextId: string,
  file: File,
  additionalContext?: string
): Promise<ContextItem> {
  const formData = new FormData();
  formData.append('file', file);
  if (additionalContext) {
    formData.append('additional_context', additionalContext);
  }
  const response = await apiClient.post<ContextItem>(`/feature/${contextId}/document`, formData);
  return response.data;
}

export async function addVideoToContext(
  contextId: string,
  file: File,
  additionalContext?: string
): Promise<ContextItem> {
  const formData = new FormData();
  formData.append('file', file);
  if (additionalContext) {
    formData.append('additional_context', additionalContext);
  }
  const response = await apiClient.post<ContextItem>(`/feature/${contextId}/video`, formData);
  return response.data;
}

export async function addTextToContext(
  contextId: string,
  text: string,
  sourceName?: string
): Promise<ContextItem> {
  const response = await apiClient.post<ContextItem>(`/feature/${contextId}/text`, {
    text,
    source_name: sourceName || 'user_notes',
  });
  return response.data;
}

// =============================================================================
// Context Building Types
// =============================================================================

export interface ProcessedItemSummary {
  id: string;
  type: string;
  source_name: string;
  processed: boolean;
  extracted_summary: string;
}

export interface ContextSummary {
  screens_detected: Array<{ name: string; source: string; description: string }>;
  ui_elements: Array<{ type: string; label: string; location: string }>;
  requirements: Array<{ text: string; priority: string }>;
  user_flows: Array<{ name: string; steps: string[] }>;
  text_notes: string[];
}

export interface BuildContextResponse {
  success: boolean;
  context_id: string;
  feature_name: string;
  summary: ContextSummary;
  processed_items: ProcessedItemSummary[];
  status: string;
  message: string;
  has_feedback?: boolean;
}

export async function buildContext(
  contextId: string,
  userFeedback?: string
): Promise<BuildContextResponse> {
  const response = await apiClient.post<BuildContextResponse>(
    `/feature/${contextId}/build-context`,
    { user_feedback: userFeedback || '' }
  );
  return response.data;
}

// =============================================================================
// Test Generation Types
// =============================================================================

/** Single source of truth for test cases — mirrors cloud backend TestCase schema. */
export interface CloudTestCase {
  id?: string;                    // absent during generation, present after save
  feature_id?: string;
  test_key: string;               // e.g. TC-001
  title: string;
  goal: string;
  description?: string | null;
  expected_result?: string | null;
  priority?: string | null;       // critical / high / medium / low
  category?: string | null;
  generated_by_model?: string | null;
  created_at?: string;
  deleted_at?: string | null;
}

export interface TestPlanResponse {
  success: boolean;
  context_id: string;
  feature_name: string;
  feature_summary: string;
  test_count: number;
  test_cases: CloudTestCase[];
  coverage_notes: string;
  status: string;
  message: string;
}

export interface ExecutableStep {
  step_number: number;
  action: 'click' | 'type' | 'scroll' | 'wait' | 'verify';
  target: string;
  value?: string;
  expected_state?: string;
}

export interface ExecutableTest {
  test_id: string;
  test_name: string;
  steps: ExecutableStep[];
}

export interface ApproveTestsResponse {
  success: boolean;
  context_id: string;
  feature_name: string;
  test_count: number;
  test_cases: CloudTestCase[];
  status: string;
  message: string;
}

export async function generateTestPlan(contextId: string): Promise<TestPlanResponse> {
  const response = await apiClient.post<TestPlanResponse>(`/feature/${contextId}/generate-plan`);
  return response.data;
}

export async function getTestPlan(contextId: string): Promise<TestPlanResponse | null> {
  try {
    const response = await apiClient.get<TestPlanResponse>(`/feature/${contextId}/tests`);
    return response.data;
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      return null;
    }
    throw err;
  }
}

export async function approveAndGenerateTests(
  contextId: string,
  approvedTestIds?: string[]
): Promise<ApproveTestsResponse> {
  const response = await apiClient.post<ApproveTestsResponse>(
    `/feature/${contextId}/approve-tests`,
    { approved_test_ids: approvedTestIds }
  );
  return response.data;
}

export async function provideGuidance(
  contextId: string,
  testId: string,
  guidance: string
): Promise<{ success: boolean; message: string; guidance: string }> {
  const response = await apiClient.post(`/feature/${contextId}/execute/${testId}/guidance`, {
    guidance,
  });
  return response.data;
}

export async function pauseExecution(contextId: string): Promise<{ success: boolean; message: string }> {
  const response = await apiClient.post(`/feature/${contextId}/execute/pause`);
  return response.data;
}

export async function resumeExecution(
  contextId: string,
  guidance?: string
): Promise<{ success: boolean; message: string }> {
  const response = await apiClient.post(`/feature/${contextId}/execute/resume`, { guidance: guidance ?? null });
  return response.data;
}

export async function updateTestCase(
  contextId: string,
  testId: string,
  updates: Partial<CloudTestCase>
): Promise<void> {
  await apiClient.patch(`/feature/${contextId}/tests/${testId}`, updates);
}

// =============================================================================
// Test Execution Types & SSE (fetch required - Axios doesn't support SSE)
// =============================================================================

export interface ExecuteTestsRequest {
  window_title: string;
  execution_id: string;
  test_ids?: string[];
  provider?: CUProvider;
  cloud_feature_id?: string;
  cloud_user_id?: string;
  cloud_token?: string;
  recording_bridge?: import('../types/recordings').RecordingBridge;
}

export interface TestSuiteStartEvent {
  event: 'suite_start';
  context_id: string;
  execution_id: string;
  window: string;
  total_tests: number;
  run_id: string;
  native_preview?: { id: string; token: string };
}

export interface TestStartEvent {
  event: 'test_start';
  test_id: string;
  title: string;
  test_number: number;
  total_tests: number;
  goal: string;
}

// Unified step shape — used for both SSE events (live) and DB records (replay)
export interface StepRecord {
  step_number: number;
  action: string;
  type: string;
  description: string;
  target?: string | null;
  value?: string | null;
  reasoning?: string | null;
  success: boolean;
  coordinates?: [number, number] | null;
  confidence?: 'high' | 'medium' | 'low' | null;
  error?: string | null;
  timestamp?: string | null;
}

export interface StepEvent extends StepRecord {
  event: 'step';
  test_id: string;
  // legacy fields kept for compatibility
  current_state?: string;
}

export interface NeedHelpEvent {
  event: 'need_help';
  test_id: string;
  step_number: number;
  current_state: string;
  reasoning: string;
  question: string;
  confidence?: 'high' | 'medium' | 'low';
}

export interface InputRequiredEvent {
  event: 'input_required';
  execution_id: string | null;
  request_id: string;
  test_id: string;
  message: string;
}

export interface PausedEvent {
  event: 'paused';
  test_id: string;
  step_number: number;
}

export interface TestCompleteEvent {
  event: 'test_complete';
  test_id: string;
  status: 'passed' | 'failed';
  steps_executed: number;
  conclusion?: string;
  test_number?: number;
  opportunistic?: boolean;
  verified_during_test_id?: string;
}

export interface SuiteCompleteEvent {
  event: 'suite_complete';
  passed: number;
  failed: number;
  skipped: number;
  total: number;
}

export interface TestSkipEvent {
  event: 'test_skip';
  test_id: string;
  reason: string;
}

export interface ContextLearningEvent {
  event: 'context_learning';
}

export interface ContextLearnedEvent {
  event: 'context_learned';
  updated: boolean;
  feature_updated?: boolean;
  project_updated?: boolean;
  change_summary?: string;
  feature_change_summary?: string;
  project_change_summary?: string;
}

export interface ContextLearningWarningEvent {
  event: 'context_learning_warning';
  message: string;
}

export interface AbortedEvent {
  event: 'aborted';
  test_id: string;
}

export type TestExecutionEvent =
  | TestSuiteStartEvent
  | TestStartEvent
  | StepEvent
  | NeedHelpEvent
  | InputRequiredEvent
  | PausedEvent
  | AbortedEvent
  | TestCompleteEvent
  | SuiteCompleteEvent
  | TestSkipEvent
  | ContextLearningEvent
  | ContextLearnedEvent
  | ContextLearningWarningEvent;

export interface ExecutionCallbacks {
  onSuiteStart?: (data: TestSuiteStartEvent) => void;
  onTestStart?: (data: TestStartEvent) => void;
  onStep?: (data: StepEvent) => void;
  onNeedHelp?: (data: NeedHelpEvent) => void;
  onInputRequired?: (data: InputRequiredEvent) => void;
  onPaused?: (data: PausedEvent) => void;
  onAborted?: (data: AbortedEvent) => void;
  onTestComplete?: (data: TestCompleteEvent) => void;
  onSuiteComplete?: (data: SuiteCompleteEvent) => void;
  onTestSkip?: (data: TestSkipEvent) => void;
  onContextLearning?: (data: ContextLearningEvent) => void;
  onContextLearned?: (data: ContextLearnedEvent) => void;
  onContextLearningWarning?: (data: ContextLearningWarningEvent) => void;
  onError?: (message: string) => void;
}

async function streamFetch(
  url: string,
  init?: RequestInit
): Promise<Response> {
  const baseUrl = await getBaseUrl();
  return fetch(`${baseUrl}${url}`, init);
}

export async function abortExecution(
  contextId: string,
  executionId: string
): Promise<{ success: boolean; message: string }> {
  const response = await apiClient.post(`/feature/${contextId}/execute/abort`, {
    execution_id: executionId,
  });
  return response.data;
}

export async function provideUserInput(
  contextId: string,
  requestId: string,
  executionId: string | null,
  value: string
): Promise<{ success: boolean; message: string }> {
  const response = await apiClient.post(
    `/feature/${contextId}/execute/input/${requestId}`,
    { execution_id: executionId, value }
  );
  return response.data;
}

export async function executeTestsStream(
  contextId: string,
  request: ExecuteTestsRequest,
  callbacks: ExecutionCallbacks,
  signal?: AbortSignal
): Promise<void> {
  const nativeBridge = window.electronAPI?.platform === 'darwin'
    ? await window.electronAPI.getComputerUseBridge() : undefined;
  const response = await streamFetch(`/feature/${contextId}/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...request, native_bridge: nativeBridge }),
    signal,
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((error as { detail?: string }).detail || 'Execution failed');
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error('No response body');

  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const jsonStr = line.slice(6).trim();
          if (jsonStr) {
            try {
              const event = JSON.parse(jsonStr) as TestExecutionEvent;
              switch (event.event) {
                case 'suite_start':
                  if (event.native_preview) {
                    const preview = event.native_preview;
                    void getBaseUrl().then(baseUrl => window.electronAPI?.showComputerUsePreview({
                      baseUrl, sessionId: preview.id, controlToken: preview.token,
                    })).catch(() => { /* Preview availability does not change a test verdict. */ });
                  }
                  callbacks.onSuiteStart?.(event);
                  break;
                case 'test_start':
                  callbacks.onTestStart?.(event);
                  break;
                case 'step':
                  callbacks.onStep?.(event);
                  break;
                case 'need_help':
                  callbacks.onNeedHelp?.(event);
                  break;
                case 'input_required':
                  callbacks.onInputRequired?.(event);
                  break;
                case 'paused':
                  callbacks.onPaused?.(event);
                  break;
                case 'aborted':
                  callbacks.onAborted?.(event);
                  break;
                case 'test_complete':
                  callbacks.onTestComplete?.(event);
                  break;
                case 'suite_complete':
                  callbacks.onSuiteComplete?.(event);
                  break;
                case 'test_skip':
                  callbacks.onTestSkip?.(event);
                  break;
                case 'context_learning':
                  callbacks.onContextLearning?.(event);
                  break;
                case 'context_learned':
                  callbacks.onContextLearned?.(event);
                  break;
                case 'context_learning_warning':
                  callbacks.onContextLearningWarning?.(event);
                  break;
              }
            } catch (e) {
              console.error('Failed to parse execution event:', jsonStr, e);
            }
          }
        }
      }
    }
  } catch (e) {
    // AbortError is expected when the user aborts — don't treat it as a real error
    if (e instanceof Error && e.name === 'AbortError') return;
    throw e;
  } finally {
    reader.releaseLock();
  }
}

export async function executeAutoStream(
  request: ExecutionRequest,
  callbacks: StreamCallbacks
): Promise<void> {
  const response = await streamFetch('/auto/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      instruction: request.instruction,
      window_title: request.window_title,
      max_steps: request.max_steps || 15,
    }),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((error as { detail?: string }).detail || 'Execution failed');
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error('No response body');

  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const jsonStr = line.slice(6).trim();
          if (jsonStr) {
            try {
              const event = JSON.parse(jsonStr) as SSEEvent;
              switch (event.event) {
                case 'start':
                  callbacks.onStart?.(event);
                  break;
                case 'status':
                  callbacks.onStatus?.(event.message);
                  break;
                case 'step':
                  callbacks.onStep?.(event.step);
                  break;
                case 'complete':
                  callbacks.onComplete?.(event);
                  break;
                case 'error':
                  callbacks.onError?.(event.message);
                  break;
              }
            } catch (e) {
              console.error('Failed to parse SSE event:', jsonStr, e);
            }
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// =============================================================================
// Computer Use SSE
// =============================================================================

export interface CUActionStep {
  step_number: number;
  action: string;
  args: Record<string, unknown>;
  success: boolean;
  result?: { coordinates?: [number, number] };
  error?: string;
  safety_warning?: string;
  reasoning?: string;
}

export interface CUStartEvent {
  event: 'start';
  goal: string;
  window: string;
  max_steps: number;
  model: string;
}

export interface CUActionEvent {
  event: 'action';
  step: CUActionStep;
}

export interface CUThinkingEvent {
  event: 'thinking';
  text: string;
}

export interface CUCompleteEvent {
  event: 'complete';
  status: string;
  success: boolean;
  steps_taken: number;
  final_message: string;
}

export interface CUSafetyEvent {
  event: 'safety';
  explanation: string;
  action: string;
}

export type CUEvent =
  | CUStartEvent
  | SSEStatusEvent
  | CUActionEvent
  | CUThinkingEvent
  | CUCompleteEvent
  | CUSafetyEvent
  | SSEErrorEvent;

export interface CUStreamCallbacks {
  onStart?: (data: CUStartEvent) => void;
  onStatus?: (message: string) => void;
  onThinking?: (text: string) => void;
  onAction?: (step: CUActionStep) => void;
  onSafety?: (data: CUSafetyEvent) => void;
  onComplete?: (data: CUCompleteEvent) => void;
  onError?: (message: string) => void;
}

export type CUProvider = 'claude';

export interface AICredit {
  free_credit_microusd: number;
  spent_microusd: number;
  remaining_microusd: number;
  ai_access_status: string;
}

export async function getAICredit(): Promise<AICredit> {
  const response = await cloudApiClient.get<AICredit>('/api/v1/ai/credit');
  return response.data;
}

// =============================================================================
// Cloud-backed Project + Feature Context SSE
// =============================================================================

export interface CloudSSEProgressEvent {
  event: 'progress';
  message: string;
}
export interface CloudSSEDoneProjectEvent {
  event: 'done';
  project: Project;
}
export interface CloudSSEDoneContextEvent {
  event: 'done';
  summary: ContextSummary;
  context_summary: string;
}
export interface CloudSSEDoneTestsEvent {
  event: 'done';
  feature_summary: string;
  test_cases: CloudTestCase[];
  coverage_notes: string;
}
export interface CloudSSEErrorEvent {
  event: 'error';
  message: string;
}

export interface CloudProjectCallbacks {
  onProgress?: (message: string) => void;
  onDone?: (project: Project) => void;
  onError?: (message: string) => void;
}

export interface CloudContextCallbacks {
  onProgress?: (message: string) => void;
  onDone?: (summary: ContextSummary, contextSummary: string) => void;
  onError?: (message: string) => void;
}

export interface CloudTestsCallbacks {
  onProgress?: (message: string) => void;
  onDone?: (featureSummary: string, testCases: CloudTestCase[], coverageNotes: string) => void;
  onError?: (message: string) => void;
}

async function streamLocalFetch(url: string, body: unknown): Promise<Response> {
  const baseUrl = await getBaseUrl();
  const token = useAuthStore.getState().token;
  return fetch(`${baseUrl}${url}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
}

async function readSSEStream<T>(
  response: Response,
  onEvent: (event: T) => void
): Promise<void> {
  const reader = response.body?.getReader();
  if (!reader) throw new Error('No response body');
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const jsonStr = line.slice(6).trim();
          if (jsonStr) {
            try { onEvent(JSON.parse(jsonStr) as T); } catch { /* skip */ }
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

/** Convert a File to base64 string (without data URL prefix). */
async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result as string;
      resolve(result.split(',')[1]);
    };
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

export async function createProjectWithContext(
  name: string,
  description: string | undefined,
  images: File[],
  texts: string[],
  sourceMemory: string | undefined,
  callbacks: CloudProjectCallbacks
): Promise<void> {
  const token = useAuthStore.getState().token;
  const imagePayloads = await Promise.all(
    images.map(async (f) => ({
      filename: f.name,
      content_b64: await fileToBase64(f),
      file_size: f.size,
    }))
  );
  const response = await streamLocalFetch('/cloud/project/create', {
    name,
    description,
    images: imagePayloads,
    texts,
    source_memory: sourceMemory,
    token,
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((err as { detail?: string }).detail || 'Request failed');
  }
  await readSSEStream<CloudSSEProgressEvent | CloudSSEDoneProjectEvent | CloudSSEErrorEvent>(
    response,
    (ev) => {
      if (ev.event === 'progress') callbacks.onProgress?.(ev.message);
      else if (ev.event === 'done') callbacks.onDone?.((ev as CloudSSEDoneProjectEvent).project);
      else if (ev.event === 'error') callbacks.onError?.(ev.message);
    }
  );
}

export async function buildFeatureContext(
  featureId: string,
  projectId: string,
  userFeedback: string | undefined,
  callbacks: CloudContextCallbacks,
  images?: File[],
  texts?: string[]
): Promise<void> {
  const token = useAuthStore.getState().token;
  const imagePayloads = images && images.length > 0
    ? await Promise.all(images.map(async (f) => ({
        filename: f.name,
        content_b64: await fileToBase64(f),
        file_size: f.size,
      })))
    : [];
  const response = await streamLocalFetch(`/cloud/feature/${featureId}/build-context`, {
    feature_id: featureId,
    project_id: projectId,
    token,
    user_feedback: userFeedback,
    images: imagePayloads,
    texts: texts ?? [],
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((err as { detail?: string }).detail || 'Request failed');
  }
  await readSSEStream<CloudSSEProgressEvent | CloudSSEDoneContextEvent | CloudSSEErrorEvent>(
    response,
    (ev) => {
      if (ev.event === 'progress') callbacks.onProgress?.(ev.message);
      else if (ev.event === 'done') callbacks.onDone?.((ev as CloudSSEDoneContextEvent).summary, (ev as CloudSSEDoneContextEvent).context_summary);
      else if (ev.event === 'error') callbacks.onError?.(ev.message);
    }
  );
}

export async function generateFeatureTests(
  featureId: string,
  projectId: string,
  callbacks: CloudTestsCallbacks,
  provider: string = 'claude',
  userFeedback?: string
): Promise<void> {
  const token = useAuthStore.getState().token;
  const response = await streamLocalFetch(`/cloud/feature/${featureId}/generate-tests`, {
    feature_id: featureId,
    project_id: projectId,
    token,
    provider,
    user_feedback: userFeedback || null,
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((err as { detail?: string }).detail || 'Request failed');
  }
  await readSSEStream<CloudSSEProgressEvent | CloudSSEDoneTestsEvent | CloudSSEErrorEvent>(
    response,
    (ev) => {
      if (ev.event === 'progress') callbacks.onProgress?.(ev.message);
      else if (ev.event === 'done') {
        const d = ev as CloudSSEDoneTestsEvent;
        callbacks.onDone?.(d.feature_summary, d.test_cases, d.coverage_notes);
      }
      else if (ev.event === 'error') callbacks.onError?.(ev.message);
    }
  );
}

export async function listTestCasesByFeature(
  featureId: string,
  includeDeleted: boolean = false
): Promise<CloudTestCase[]> {
  const response = await cloudApiClient.get<CloudTestCase[]>(
    `/api/v1/test-cases/by-feature/${featureId}`,
    { params: includeDeleted ? { include_deleted: true } : undefined }
  );
  return response.data;
}

export async function bulkDeleteTestCases(
  featureId: string,
  testCaseIds: string[]
): Promise<{ deleted: number; test_case_ids: string[] }> {
  const response = await cloudApiClient.post<{ deleted: number; test_case_ids: string[] }>(
    '/api/v1/test-cases/bulk-delete',
    { feature_id: featureId, test_case_ids: testCaseIds }
  );
  return response.data;
}

export async function saveFeatureTests(
  featureId: string,
  testCases: CloudTestCase[]
): Promise<void> {
  const token = useAuthStore.getState().token;
  const baseUrl = await getBaseUrl();
  const response = await fetch(`${baseUrl}/cloud/feature/${featureId}/save-tests`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ feature_id: featureId, token, test_cases: testCases }),
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((err as { detail?: string }).detail || 'Failed to save tests');
  }
}

export async function executeCUStream(
  request: ExecutionRequest,
  callbacks: CUStreamCallbacks,
  provider: CUProvider = 'claude'
): Promise<void> {
  const endpoint = '/claude-cu/stream';
  const cloudToken = useAuthStore.getState().token;
  const response = await streamFetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      native_bridge: window.electronAPI?.platform === 'darwin'
        ? await window.electronAPI.getComputerUseBridge() : undefined,
      instruction: request.instruction,
      window_title: request.window_title,
      max_steps: request.max_steps || 25,
      cloud_token: cloudToken,
    }),
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error((error as { detail?: string }).detail || 'Execution failed');
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error('No response body');

  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const jsonStr = line.slice(6).trim();
          if (!jsonStr) continue;
          try {
            const event = JSON.parse(jsonStr) as CUEvent;
            switch (event.event) {
              case 'start':
                callbacks.onStart?.(event);
                break;
              case 'status':
                callbacks.onStatus?.(event.message);
                break;
              case 'thinking':
                callbacks.onThinking?.(event.text);
                break;
              case 'action':
                callbacks.onAction?.(event.step);
                break;
              case 'safety':
                callbacks.onSafety?.(event);
                break;
              case 'complete':
                callbacks.onComplete?.(event);
                break;
              case 'error':
                callbacks.onError?.(event.message);
                break;
            }
          } catch (e) {
            console.error('Failed to parse CU event:', jsonStr, e);
          }
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// =============================================================================
// Test Runs + Results (for Past Runs feature)
// =============================================================================

export interface CloudTestRun {
  id: string;
  feature_id: string;
  user_id: string;
  provider: string;
  model: string;
  target_window?: string | null;
  status: string;
  total_tests: number;
  passed: number;
  failed: number;
  skipped: number;
  started_at: string;
  completed_at?: string | null;
  created_at: string;
}

export interface CloudTestResult {
  id: string;
  run_id: string;
  test_case_id: string;
  status: 'passed' | 'failed' | 'running' | 'skipped';
  conclusion?: string | null;
  steps: StepRecord[];
  steps_executed: number;
  error?: string | null;
  created_at: string;
}

export interface CloudTestRunDetail extends CloudTestRun {
  results: CloudTestResult[];
}

export async function listTestRunsByFeature(
  featureId: string,
  skip: number = 0,
  limit: number = 25
): Promise<CloudTestRun[]> {
  const response = await cloudApiClient.get<CloudTestRun[]>(
    `/api/v1/test-runs/by-feature/${featureId}`,
    { params: { skip, limit } }
  );
  return response.data;
}

export async function countTestRunsByFeature(featureId: string): Promise<number> {
  const response = await cloudApiClient.get<{ total: number }>(
    `/api/v1/test-runs/by-feature/${featureId}/count`
  );
  return response.data.total;
}

export async function getTestRunDetail(runId: string): Promise<CloudTestRunDetail> {
  const response = await cloudApiClient.get<CloudTestRunDetail>(
    `/api/v1/test-runs/${runId}/detail`
  );
  return response.data;
}
