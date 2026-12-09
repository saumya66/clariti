"""
Clariti Backend Server

FastAPI server that provides endpoints for window management and action execution.
"""

import os
import signal
import sys
import time
from contextlib import asynccontextmanager
from typing import Optional


# Signal handler for clean shutdown
def signal_handler(signum, frame):
    print("\n\n🛑 Interrupted! Shutting down...")
    sys.exit(0)

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

import asyncio
import json
import re
from datetime import datetime as _dt, timezone as _tz
from pathlib import Path
from dotenv import load_dotenv

# Load env vars BEFORE importing cloud_client so CLOUD_API_URL is available at module level
load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from fastapi import File, UploadFile, Form

import pyautogui
from actions import ActionType, execute_action, human_click, human_scroll
from context_builder import get_context_builder
from models.context import ContextType
from agents import VisionAgent, PlannerAgent, WindowResolverAgent, OrchestratorAgent, ImageContextRetrieverAgent, TestPlannerAgent
from agents.computer_use_agent import ComputerUseAgent
from agents.claude_computer_use_agent import (
    BATCHING_INSTRUCTIONS,
    FORM_EDITING_INSTRUCTIONS,
    SWIPE_INSTRUCTIONS,
    SUITE_VERIFICATION_INSTRUCTIONS,
    USER_INPUT_INSTRUCTIONS,
    ClaudeComputerUseAgent,
)
from agents.orchestrator_agent import ActionType as OrchestratorActionType
from agents.vision_agent import calculate_screen_coordinates
from computer_use.router import router as computer_use_router, manager as computer_use_manager
from agents.planner_agent import ActionType as PlanActionType
from execution_learning import (
    build_suite_learning_log,
    learn_and_update_contexts,
    should_run_context_learning,
)
from execution_inputs import build_execution_goal
from local_evidence import LocalEvidence, RecordingBridgeConfig
from execution_engine import NativeExecutionEngine, previews as execution_previews
from computer_use.native import NativeBridgeConfig
from vision import (
    calculate_click_coordinates,
    detect_element,
    draw_debug_overlay,
    image_to_base64,
)
from windows import (
    activate_window,
    capture_window,
    check_permissions,
    request_permissions,
    get_screenshot_dimensions,
    get_window_by_title,
    list_windows,
)
from cloud_client import (
    is_configured as cloud_is_configured,
    auth_login as cloud_auth_login,
    auth_register as cloud_auth_register,
    auth_me as cloud_auth_me,
    list_projects as cloud_list_projects,
    create_project as cloud_create_project,
    get_project as cloud_get_project,
    update_project as cloud_update_project,
    update_feature as cloud_update_feature,
    delete_project as cloud_delete_project,
    list_context_items as cloud_list_context_items,
    save_context_items_batch as cloud_save_context_items_batch,
    save_test_cases_bulk as cloud_save_test_cases_bulk,
    list_test_cases_by_feature as cloud_list_test_cases,
    create_test_run as cloud_create_test_run,
    update_test_run as cloud_update_test_run,
    create_test_result as cloud_create_test_result,
    create_test_result_early as cloud_create_test_result_early,
    append_test_result_step as cloud_append_test_result_step,
    patch_test_result as cloud_patch_test_result,
)


def _get_step_type(action: str) -> str:
    """Map a raw action string to a human-readable activity type."""
    a = action.lower()
    if 'click' in a: return 'click'
    if 'type' in a or 'text' in a or 'key' in a: return 'type'
    if 'scroll' in a: return 'scroll'
    if 'navigate' in a or 'url' in a or 'open' in a: return 'navigate'
    if 'wait' in a: return 'wait'
    if 'screenshot' in a or 'observe' in a or 'scan' in a: return 'observe'
    return 'other'


def _redact_operator_values(text: str, values: list[str]) -> str:
    """Keep operator-provided values out of persisted execution logs."""
    redacted = text
    for value in values:
        if value:
            redacted = redacted.replace(value, "[operator-provided value]")
    return redacted


def _test_case_id(test_case: dict, index: int) -> str:
    """Return the stable ID used by execution events and the suite ledger."""
    return str(test_case.get("id") or f"TC-{index + 1}")


def _pending_test_catalog(
    test_cases: list[dict],
    current_test_id: str,
    resolved_test_ids: set[str],
) -> list[dict]:
    """Build the exact-ID catalog used only after primary computer control ends."""
    pending: list[dict] = []
    for index, candidate in enumerate(test_cases):
        candidate_id = _test_case_id(candidate, index)
        if candidate_id == current_test_id or candidate_id in resolved_test_ids:
            continue
        pending.append({
            "test_id": candidate_id,
            "title": candidate.get("title", "Unknown Test"),
            "goal": candidate.get("goal", "N/A"),
            "expected_result": candidate.get("expected_result", "N/A"),
        })
    return pending


_SENSITIVE_INPUT_CONTEXTS = (
    "otp",
    "one-time password",
    "verification code",
    "passcode",
    "password",
    "email field",
    "email address",
    "phone field",
    "phone number",
    "mobile number",
    "address line",
    "address field",
    "street address",
    "postal address",
    "pin code",
    "postal code",
    "full name",
    "name field",
    "customer name",
    "enter a name",
    "type a name",
    "serial number",
    "invite code",
    "api key",
)
_ARBITRARY_INPUT_MARKERS = ("random", "fake", "invalid", "malformed", "dummy")


def _unsourced_sensitive_input_reason(
    *,
    action_text: str,
    reasoning: str,
    allowed_source_text: str,
    test_goal: str,
) -> str | None:
    """Reject obvious invented identity/secret values before they reach the app."""
    value = action_text.strip()
    if not value:
        return None
    if any(marker in test_goal.lower() for marker in _ARBITRARY_INPUT_MARKERS):
        return None

    # Exact values already supplied in the goal, owner memory, project context, or
    # operator answers are allowed. Also tolerate punctuation differences in numbers.
    if value.lower() in allowed_source_text.lower():
        return None
    value_digits = re.sub(r"\D", "", value)
    if len(value_digits) >= 4:
        for source_number in re.findall(
            r"\+?\d(?:[\d\s().-]{2,}\d)?",
            allowed_source_text,
        ):
            source_digits = re.sub(r"\D", "", source_number)
            numbers_match = value_digits == source_digits
            phone_suffix_matches = (
                min(len(value_digits), len(source_digits)) >= 8
                and max(len(value_digits), len(source_digits)) >= 10
                and (
                    value_digits.endswith(source_digits)
                    or source_digits.endswith(value_digits)
                )
            )
            if len(source_digits) >= 4 and (numbers_match or phone_suffix_matches):
                return None

    context = reasoning.lower()
    sensitive_context = next(
        (label for label in _SENSITIVE_INPUT_CONTEXTS if label in context),
        None,
    )
    looks_like_email = bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))
    looks_like_phone = len(value_digits) >= 10 and len(value_digits) >= len(value) - 4
    if not (sensitive_context or looks_like_email or looks_like_phone):
        return None

    return (
        "This action was blocked because it attempted to enter a user-specific, "
        "company-specific, or secret value that was not supplied by the operator or "
        "available context. Do not invent or retrieve the value yourself. Call "
        "request_user_input now and ask the operator for the exact value needed."
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — request local OS permissions."""
    # Actively request permissions on startup so macOS shows the native dialogs
    # immediately rather than waiting for the first real API usage.
    perms = request_permissions("all") if os.getenv("CLARITI_SKIP_STARTUP_PERMISSIONS") != "1" else check_permissions()
    if not perms.get("screen_recording"):
        print("⚠ Warning: Screen Recording permission not granted")
        print("  Go to System Preferences > Privacy & Security > Screen Recording")
    if not perms.get("accessibility"):
        print("⚠ Warning: Accessibility permission not granted")
        print("  Go to System Preferences > Privacy & Security > Accessibility")
    
    yield
    
    # Shutdown
    await computer_use_manager.close()
    await asyncio.gather(*(engine.close() for engine in execution_previews.values() if not engine.closed), return_exceptions=True)
    print("Clariti server shutting down...")


# Create FastAPI app
app = FastAPI(
    title="Clariti",
    description="Visual QA Agent - Autonomous UI Testing",
    version="1.0.0",
    lifespan=lifespan
)

# Enable CORS for Electron frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, restrict to Electron app
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(computer_use_router)

# Global store for guidance (context_id:test_id -> list of guidance strings)
guidance_store: dict[str, list[str]] = {}

# --- Guided execution stores ---
# asyncio.Event per stuck/low-confidence pause: key = "context_id:test_id"
guidance_events: dict[str, asyncio.Event] = {}
# Guidance text waiting to be consumed: key = "context_id:test_id"
guidance_text: dict[str, str] = {}
# Manual pause flag: key = context_id
pause_flags: dict[str, bool] = {}
# asyncio.Event to resume after manual pause: key = context_id
pause_resume_events: dict[str, asyncio.Event] = {}
# Optional guidance submitted alongside a manual resume: key = context_id
pause_guidance: dict[str, str] = {}
# Abort flag: key = context_id — when True the execution loop should stop immediately
abort_flags: dict[str, bool] = {}
# Pending Claude request_user_input calls, keyed by Claude's tool-use ID.
# Values are deliberately kept only in memory for the active execution.
pending_user_inputs: dict[str, dict] = {}


# =============================================================================
# Request/Response Models
# =============================================================================

class ActRequest(BaseModel):
    """Request body for the /act endpoint."""
    window_title: str
    instruction: str
    action_type: str = "click"  # click, type, scroll, double_click, right_click
    text: Optional[str] = None  # For type action
    scroll_direction: Optional[str] = None  # For scroll action: up, down, left, right


class ActResponse(BaseModel):
    """Response body for the /act endpoint."""
    status: str
    action_performed: str
    coordinates: list[int]
    element_label: Optional[str] = None
    debug_image: Optional[str] = None  # Base64 encoded image with overlay
    error: Optional[str] = None


class WindowResponse(BaseModel):
    """Response body for a single window."""
    id: str
    title: str
    bounds: dict
    app_name: Optional[str] = None


class PermissionsResponse(BaseModel):
    """Response body for permissions check."""
    screen_recording: bool
    accessibility: bool


class ChainRequest(BaseModel):
    """Request body for the /chain endpoint."""
    window_title: Optional[str] = None  # If not provided, WindowResolverAgent will determine it
    instruction: str
    use_screenshot_for_planning: bool = True  # Use screenshot when creating plan


class StepResult(BaseModel):
    """Result of a single step in a chain."""
    step_number: int
    action: str
    target: str
    status: str
    coordinates: Optional[list[int]] = None
    error: Optional[str] = None


class ChainResponse(BaseModel):
    """Response body for the /chain endpoint."""
    status: str
    goal: str
    total_steps: int
    completed_steps: int
    results: list[StepResult]
    error: Optional[str] = None


class AutoRequest(BaseModel):
    """Request body for the /auto endpoint (reactive orchestrator)."""
    instruction: str
    window_title: Optional[str] = None  # Auto-detected if not provided
    max_steps: int = 15  # Maximum steps before giving up


class CURequest(BaseModel):
    """Request body for the /cu/stream endpoint (Computer Use)."""
    instruction: str
    native_bridge: NativeBridgeConfig | None = None
    window_title: Optional[str] = None
    max_steps: int = 25
    cloud_token: Optional[str] = None


class AutoStepResult(BaseModel):
    """Result of a single step in the auto flow."""
    step_number: int
    current_state: str
    action: str
    target: Optional[str] = None
    value: Optional[str] = None
    reasoning: str
    success: bool
    coordinates: Optional[list[int]] = None
    error: Optional[str] = None


class AutoResponse(BaseModel):
    """Response body for the /auto endpoint."""
    status: str  # "success", "partial", "failed", "max_steps_reached"
    goal: str
    success: bool
    steps_taken: int
    max_steps: int
    final_state: str
    steps: list[AutoStepResult]
    error: Optional[str] = None


# =============================================================================
# Projects (proxy to cloud when CLOUD_API_URL + token; requires auth)
# =============================================================================

class ProjectCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None


class ProjectUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


def _get_bearer_token(request: Request) -> Optional[str]:
    auth = request.headers.get("Authorization")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


class AuthLoginRequest(BaseModel):
    email: str
    password: str


class AuthRegisterRequest(BaseModel):
    email: str
    password: str
    name: Optional[str] = None


# =============================================================================
# Endpoints
# =============================================================================

@app.get("/")
async def root():
    """Health check endpoint."""
    return {"status": "ok", "service": "Clariti", "version": "1.0.0"}


# ─── Auth (proxy to cloud) ───────────────────────────────────────────────────
@app.post("/auth/login")
async def auth_login(body: AuthLoginRequest):
    """Login. Requires cloud backend."""
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    result = cloud_auth_login(body.email, body.password)
    if not result:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return result


@app.post("/auth/register")
async def auth_register(body: AuthRegisterRequest):
    """Register. Requires cloud backend."""
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    result = cloud_auth_register(body.email, body.password, body.name)
    if not result:
        raise HTTPException(status_code=400, detail="Registration failed (email may already exist)")
    return result


@app.get("/auth/me")
async def auth_me(request: Request):
    """Get current user. Requires Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    user = cloud_auth_me(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


# ─── Projects (proxy to cloud) ──────────────────────────────────────────────
@app.get("/projects")
async def list_projects(request: Request):
    """List projects. Requires cloud + Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        return []
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    projects = cloud_list_projects(token=token)
    return projects


@app.post("/projects")
async def create_project(request: Request, body: ProjectCreateRequest):
    """Create project. Requires cloud + Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    project = cloud_create_project(name=body.name, description=body.description, token=token)
    if not project:
        raise HTTPException(status_code=502, detail="Failed to create project")
    return project


@app.get("/projects/{project_id}")
async def get_project(project_id: str, request: Request):
    """Get project by ID. Requires cloud + Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    project = cloud_get_project(project_id, token=token)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@app.patch("/projects/{project_id}")
async def update_project(project_id: str, request: Request, body: ProjectUpdateRequest):
    """Update project. Requires cloud + Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    updates = body.model_dump(exclude_unset=True)
    if not updates:
        project = cloud_get_project(project_id, token=token)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project
    project = cloud_update_project(project_id, token=token, **updates)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@app.delete("/projects/{project_id}")
async def delete_project(project_id: str, request: Request):
    """Delete project. Requires cloud + Bearer token."""
    token = _get_bearer_token(request)
    if not cloud_is_configured():
        raise HTTPException(status_code=503, detail="Cloud backend not configured")
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    ok = cloud_delete_project(project_id, token=token)
    if not ok:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"ok": True}


@app.get("/windows", response_model=list[WindowResponse])
async def get_windows():
    """
    List all open windows that can be targeted.
    
    Returns:
        List of windows with their titles and bounds.
    """
    try:
        windows = list_windows()
        return [
            WindowResponse(
                id=w.id,
                title=w.title,
                bounds=w.bounds.to_dict(),
                app_name=w.app_name
            )
            for w in windows
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/permissions", response_model=PermissionsResponse)
async def get_permissions():
    """
    Check if required permissions are granted (macOS).
    
    Returns:
        Permission status for screen recording and accessibility.
    """
    perms = check_permissions()
    return PermissionsResponse(**perms)


class PermissionRequestBody(BaseModel):
    """Request body for POST /permissions/request."""
    type: str = "all"  # "screen_recording" | "accessibility" | "all"


@app.post("/permissions/request", response_model=PermissionsResponse)
async def request_permission(body: PermissionRequestBody):
    """
    Trigger the native macOS permission dialogs by calling the actual
    restricted APIs (not just preflight checks).

    - screen_recording: calls CGWindowListCopyWindowInfo, which macOS
      intercepts to show the Screen Recording prompt.
    - accessibility: calls AXIsProcessTrustedWithOptions(prompt=True),
      which shows the Accessibility prompt or opens System Preferences.
    - all: triggers both prompts.

    Call this during onboarding so the user sees the native dialogs
    immediately instead of waiting for the first real API usage.
    """
    perms = request_permissions(body.type)
    return PermissionsResponse(**perms)


@app.post("/act", response_model=ActResponse)
async def perform_action(request: ActRequest):
    """
    Perform an action on a target window.
    
    This endpoint:
    1. Finds the target window
    2. Captures a screenshot
    3. Sends to Gemini to detect the target element
    4. Calculates click coordinates
    5. Performs the action
    
    Returns:
        Action result with coordinates and debug image.
    """
    # 1. Find the window
    window = get_window_by_title(request.window_title)
    if not window:
        raise HTTPException(
            status_code=404,
            detail=f"Window not found: {request.window_title}"
        )
    
    # 2. Capture screenshot
    try:
        screenshot_bytes = capture_window(window)
        screenshot_width, screenshot_height = get_screenshot_dimensions(window)
        print(f"Screenshot dimensions: {screenshot_width}x{screenshot_height}")
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to capture screenshot: {e}"
        )
    
    # 3. Detect element with Gemini
    try:
        detection = detect_element(screenshot_bytes, request.instruction)
        print(f"Detection: {detection}")
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Gemini API error: {e}"
        )
    
    if detection is None:
        return ActResponse(
            status="error",
            action_performed="none",
            coordinates=[0, 0],
            error=f"Element not found: {request.instruction}"
        )
    
    # 4. Calculate click coordinates
    print(f"\n=== Coordinate Calculation Debug ===")
    print(f"Window bounds: left={window.bounds.left}, top={window.bounds.top}, width={window.bounds.width}, height={window.bounds.height}")
    print(f"Screenshot size: {screenshot_width}x{screenshot_height}")
    print(f"Scale factors: x={screenshot_width/window.bounds.width}, y={screenshot_height/window.bounds.height}")
    print(f"Center normalized (x,y): {detection.center_normalized}")
    
    global_x, global_y = calculate_click_coordinates(
        detection=detection,
        window_left=window.bounds.left,
        window_top=window.bounds.top,
        window_width=window.bounds.width,
        window_height=window.bounds.height,
        screenshot_width=screenshot_width,
        screenshot_height=screenshot_height
    )
    print(f"Global coordinates: {global_x}, {global_y}")
    print(f"=== End Debug ===\n")
    # 5. Draw debug overlay
    try:
        debug_image_bytes = draw_debug_overlay(screenshot_bytes, detection)
        debug_image_b64 = image_to_base64(debug_image_bytes)
    except Exception:
        debug_image_b64 = None
    
    # 6. Activate the window (bring to front)
    print(f"Activating window: {window.app_name}")
    activated = activate_window(window)
    if not activated:
        print(f"Warning: Could not activate window {window.title}")
    
    # 7. Perform the action
    try:
        action_type = ActionType(request.action_type)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid action_type: {request.action_type}. "
                   f"Valid types: {[a.value for a in ActionType]}"
        )
    
    action_result = execute_action(
        action_type=action_type,
        x=global_x,
        y=global_y,
        text=request.text,
        scroll_direction=request.scroll_direction
    )
    
    if not action_result["success"]:
        return ActResponse(
            status="error",
            action_performed=request.action_type,
            coordinates=[global_x, global_y],
            element_label=detection.label,
            debug_image=debug_image_b64,
            error=action_result.get("error")
        )
    
    return ActResponse(
        status="success",
        action_performed=request.action_type,
        coordinates=[global_x, global_y],
        element_label=detection.label,
        debug_image=debug_image_b64
    )


@app.post("/capture")
async def capture_only(window_title: str):
    """
    Capture a screenshot of the target window without performing any action.
    
    Useful for debugging and viewing what the agent sees.
    """
    window = get_window_by_title(window_title)
    if not window:
        raise HTTPException(
            status_code=404,
            detail=f"Window not found: {window_title}"
        )
    
    try:
        screenshot_bytes = capture_window(window)
        return {
            "status": "success",
            "window": window.to_dict(),
            "image": image_to_base64(screenshot_bytes)
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to capture screenshot: {e}"
        )


@app.post("/test-click")
async def test_click(x: int, y: int):
    """
    Test endpoint to move mouse to specific coordinates and click.
    Use this to verify mouse control is working correctly.
    
    Example: curl -X POST "http://127.0.0.1:8000/test-click?x=500&y=500"
    """
    import pyautogui
    
    # Get current position first
    current_pos = pyautogui.position()
    print(f"Current mouse position: {current_pos}")
    print(f"Screen size: {pyautogui.size()}")
    print(f"Attempting to click at: ({x}, {y})")
    
    try:
        # Simple click - no fancy human simulation
        pyautogui.click(x, y)
        
        new_pos = pyautogui.position()
        print(f"Mouse position after click: {new_pos}")
        
        return {
            "status": "success",
            "clicked_at": [x, y],
            "mouse_before": [current_pos.x, current_pos.y],
            "mouse_after": [new_pos.x, new_pos.y],
            "screen_size": list(pyautogui.size())
        }
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "mouse_position": [current_pos.x, current_pos.y]
        }


@app.post("/chain", response_model=ChainResponse)
async def execute_chain(request: ChainRequest):
    """
    Execute a chain of actions based on a high-level instruction.
    
    This endpoint:
    1. If window_title not provided, uses WindowResolverAgent to determine it
    2. Uses PlannerAgent to break down the instruction into steps
    3. For each step, uses VisionAgent to find the target element
    4. Executes the action
    5. Re-captures screenshot before the next step
    
    Examples:
        # With explicit window:
        POST /chain
        {"window_title": "Slack", "instruction": "message john hi"}
        
        # Without window (auto-detect):
        POST /chain
        {"instruction": "in slack message john hi"}
    """
    # 1. Initialize agents
    try:
        planner = PlannerAgent()
        vision = VisionAgent()
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    # 2. Resolve window if not provided
    window_title = request.window_title
    
    if not window_title:
        print(f"\n{'='*50}")
        print(f"No window specified. Using WindowResolverAgent...")
        print(f"{'='*50}")
        
        try:
            resolver = WindowResolverAgent()
            all_windows = list_windows()
            
            # Format windows for the resolver
            windows_for_resolver = [
                {"title": w.title, "app_name": w.app_name}
                for w in all_windows
            ]
            
            match = resolver.resolve(request.instruction, windows_for_resolver)
            
            if match:
                window_title = match.window_title
                print(f"✓ Resolved to: {window_title}")
                print(f"  Confidence: {match.confidence}")
                print(f"  Reasoning: {match.reasoning}")
            else:
                return ChainResponse(
                    status="error",
                    goal=request.instruction,
                    total_steps=0,
                    completed_steps=0,
                    results=[],
                    error="Could not determine which window to use. Please specify window_title."
                )
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Window resolution failed: {e}"
            )
    
    # 3. Find the window
    window = get_window_by_title(window_title)
    if not window:
        raise HTTPException(
            status_code=404,
            detail=f"Window not found: {window_title}"
        )
    
    # 4. Create the execution plan
    print(f"\n{'='*50}")
    print(f"Creating plan for: {request.instruction}")
    print(f"{'='*50}")
    
    try:
        # Capture initial screenshot for planning
        screenshot_bytes = capture_window(window)
        
        if request.use_screenshot_for_planning:
            plan = planner.create_plan_with_screenshot(
                instruction=request.instruction,
                screenshot_bytes=screenshot_bytes
            )
        else:
            plan = planner.create_plan(instruction=request.instruction)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Planning failed: {e}"
        )
    
    if not plan or not plan.steps:
        return ChainResponse(
            status="error",
            goal=request.instruction,
            total_steps=0,
            completed_steps=0,
            results=[],
            error="Could not create an execution plan"
        )
    
    print(f"\nPlan created with {len(plan.steps)} steps:")
    for i, step in enumerate(plan.steps):
        print(f"  {i+1}. {step.action.value}: {step.target} {f'({step.value})' if step.value else ''}")
    
    # 4. Execute each step
    results = []
    completed = 0
    
    # Activate window once at the start
    activate_window(window)
    
    for i, step in enumerate(plan.steps):
        step_num = i + 1
        print(f"\n--- Step {step_num}/{len(plan.steps)}: {step.action.value} '{step.target}' ---")
        
        step_result = StepResult(
            step_number=step_num,
            action=step.action.value,
            target=step.target,
            status="pending"
        )
        
        try:
            # Re-capture screenshot before each step (UI may have changed)
            screenshot_bytes = capture_window(window)
            screenshot_width, screenshot_height = get_screenshot_dimensions(window)
            
            # Find the target element
            detection = vision.detect(screenshot_bytes, step.target)
            
            if detection is None:
                step_result.status = "error"
                step_result.error = f"Could not find: {step.target}"
                results.append(step_result)
                print(f"  ✗ Element not found")
                continue
            
            # Calculate coordinates
            global_x, global_y = calculate_screen_coordinates(
                detection=detection,
                window_left=window.bounds.left,
                window_top=window.bounds.top,
                window_width=window.bounds.width,
                window_height=window.bounds.height,
                screenshot_width=screenshot_width,
                screenshot_height=screenshot_height
            )
            
            step_result.coordinates = [global_x, global_y]
            print(f"  Found at: ({global_x}, {global_y})")
            
            # Execute the action based on type
            if step.action == PlanActionType.CLICK:
                action_result = execute_action(
                    action_type=ActionType.CLICK,
                    x=global_x,
                    y=global_y
                )
            elif step.action == PlanActionType.TYPE:
                action_result = execute_action(
                    action_type=ActionType.TYPE,
                    x=global_x,
                    y=global_y,
                    text=step.value or ""
                )
            elif step.action == PlanActionType.SCROLL:
                action_result = execute_action(
                    action_type=ActionType.SCROLL,
                    x=global_x,
                    y=global_y,
                    scroll_direction=step.value or "down"
                )
            elif step.action == PlanActionType.WAIT:
                wait_time = float(step.value) if step.value else 1.0
                time.sleep(wait_time)
                action_result = {"success": True}
            else:
                action_result = {"success": False, "error": f"Unknown action: {step.action}"}
            
            if action_result.get("success"):
                step_result.status = "success"
                completed += 1
                print(f"  ✓ Action completed")
            else:
                step_result.status = "error"
                step_result.error = action_result.get("error", "Unknown error")
                print(f"  ✗ Action failed: {step_result.error}")
            
            # Small delay between actions for UI to update
            time.sleep(0.5)
            
        except Exception as e:
            step_result.status = "error"
            step_result.error = str(e)
            print(f"  ✗ Exception: {e}")
        
        results.append(step_result)
    
    # 5. Return results
    print(f"\n{'='*50}")
    print(f"Chain completed: {completed}/{len(plan.steps)} steps successful")
    print(f"{'='*50}\n")
    
    return ChainResponse(
        status="success" if completed == len(plan.steps) else "partial",
        goal=request.instruction,
        total_steps=len(plan.steps),
        completed_steps=completed,
        results=results
    )


@app.post("/plan")
async def create_plan(window_title: str, instruction: str, use_screenshot: bool = True):
    """
    Create an execution plan without executing it.
    
    Useful for previewing what actions will be taken.
    """
    window = get_window_by_title(window_title)
    if not window:
        raise HTTPException(
            status_code=404,
            detail=f"Window not found: {window_title}"
        )
    
    try:
        planner = PlannerAgent()
        
        if use_screenshot:
            screenshot_bytes = capture_window(window)
            plan = planner.create_plan_with_screenshot(instruction, screenshot_bytes)
        else:
            plan = planner.create_plan(instruction)
        
        if not plan:
            return {"status": "error", "error": "Could not create plan"}
        
        return {
            "status": "success",
            "goal": plan.goal,
            "steps": [step.to_dict() for step in plan.steps]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/auto", response_model=AutoResponse)
async def auto_execute(request: AutoRequest):
    """
    Reactive orchestrator that adapts to screen changes.
    
    Unlike /chain which plans everything upfront, /auto:
    1. Observes the current screen
    2. Decides on ONE action
    3. Executes it
    4. Observes the new screen
    5. Repeats until goal is achieved or max_steps reached
    
    This handles:
    - Page navigations
    - Modal dialogs
    - Loading states
    - Unexpected UI changes
    
    Example:
        POST /auto
        {"instruction": "in slack message john hello"}
    """
    # 1. Resolve window if not provided
    window_title = request.window_title
    
    if not window_title:
        print(f"\n{'='*60}")
        print(f"AUTO MODE: {request.instruction}")
        print(f"{'='*60}")
        print(f"Resolving target window...")
        
        try:
            resolver = WindowResolverAgent()
            all_windows = list_windows()
            
            windows_for_resolver = [
                {"title": w.title, "app_name": w.app_name}
                for w in all_windows
            ]
            
            match = resolver.resolve(request.instruction, windows_for_resolver)
            
            if match:
                window_title = match.window_title
                print(f"✓ Target window: {window_title}")
            else:
                return AutoResponse(
                    status="failed",
                    goal=request.instruction,
                    success=False,
                    steps_taken=0,
                    max_steps=request.max_steps,
                    final_state="Could not determine target window",
                    steps=[],
                    error="Could not determine which window to use"
                )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Window resolution failed: {e}")
    
    # 2. Find the window
    window = get_window_by_title(window_title)
    if not window:
        raise HTTPException(status_code=404, detail=f"Window not found: {window_title}")
    
    # 3. Initialize orchestrator and vision agent
    try:
        orchestrator = OrchestratorAgent()
        vision = VisionAgent()
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))
    
    # 4. Activate window
    activate_window(window)
    
    # 5. Run the reactive loop
    steps: list[AutoStepResult] = []
    previous_actions: list[str] = []
    final_state = "Unknown"
    success = False
    
    # Loop detection: track recent actions to detect stuck states
    recent_actions: list[tuple[str, str]] = []  # (action, target) pairs
    LOOP_THRESHOLD = 3  # If same action repeated 3+ times, we're stuck
    
    def detect_loop(action: str, target: str) -> tuple[bool, str]:
        """Check if we're stuck in a loop doing similar actions.
        
        Returns (is_loop, pattern_description)
        """
        recent_actions.append((action, target.lower() if target else ""))
        if len(recent_actions) > LOOP_THRESHOLD:
            recent_actions.pop(0)
        
        if len(recent_actions) >= LOOP_THRESHOLD:
            # Check if all recent actions have the same action type
            actions_only = [a[0] for a in recent_actions]
            if len(set(actions_only)) == 1:
                # Same action type - check if targets are similar (contain same keywords)
                targets = [a[1] for a in recent_actions]
                
                # Check for exact match
                if len(set(targets)) == 1:
                    return True, f"exact: {action} on '{target}'"
                
                # Check for similar patterns (e.g., "add to bag" appearing in all)
                keywords = ["add to bag", "add to cart", "buy now", "add", "remove"]
                for kw in keywords:
                    if all(kw in t for t in targets):
                        return True, f"similar: all targets contain '{kw}'"
                
                # Check if all clicks are on the same type of action
                if action == "click" and len(set(targets)) > 1:
                    # Different targets but same action - might still be stuck
                    common_words = set(targets[0].split()) & set(targets[1].split()) if len(targets) > 1 else set()
                    if len(common_words) >= 2:  # At least 2 words in common
                        return True, f"pattern: repeated clicks with common words {common_words}"
        
        return False, ""
    
    print(f"\nStarting reactive execution (max {request.max_steps} steps)...")
    
    for step_num in range(1, request.max_steps + 1):
        print(f"\n--- Step {step_num}/{request.max_steps} ---")
        
        # Capture current screenshot
        try:
            screenshot_bytes = capture_window(window)
            screenshot_width, screenshot_height = get_screenshot_dimensions(window)
        except Exception as e:
            steps.append(AutoStepResult(
                step_number=step_num,
                current_state="Failed to capture screenshot",
                action="error",
                reasoning=str(e),
                success=False,
                error=str(e)
            ))
            break
        
        # Get orchestrator decision
        decision = orchestrator.analyze_and_decide(
            screenshot_bytes=screenshot_bytes,
            goal=request.instruction,
            previous_actions=previous_actions
        )
        
        print(f"  State: {decision.current_state}")
        print(f"  Action: {decision.action.value} -> {decision.target or 'N/A'}")
        print(f"  Reasoning: {decision.reasoning}")
        if decision.learning:
            print(f"  Learning: {decision.learning}")
        
        # Check for terminal states
        if decision.goal_complete or decision.action == OrchestratorActionType.DONE:
            print(f"  ✓ Goal complete!")
            steps.append(AutoStepResult(
                step_number=step_num,
                current_state=decision.current_state,
                action="done",
                target=None,
                value=None,
                reasoning=decision.reasoning,
                success=True
            ))
            final_state = decision.current_state
            success = True
            break
        
        if decision.action == OrchestratorActionType.STUCK:
            print(f"  ✗ Stuck: {decision.reasoning}")
            steps.append(AutoStepResult(
                step_number=step_num,
                current_state=decision.current_state,
                action="stuck",
                target=None,
                value=None,
                reasoning=decision.reasoning,
                success=False,
                error="Agent is stuck and cannot proceed"
            ))
            final_state = decision.current_state
            break
        
        # Handle wait action
        if decision.action == OrchestratorActionType.WAIT:
            wait_time = float(decision.value) if decision.value else 1.0
            print(f"  ⏳ Waiting {wait_time}s...")
            time.sleep(wait_time)
            steps.append(AutoStepResult(
                step_number=step_num,
                current_state=decision.current_state,
                action="wait",
                value=str(wait_time),
                reasoning=decision.reasoning,
                success=True
            ))
            # Build rich history entry with observation and learning
            history_entry = f"waited {wait_time}s | saw: {decision.current_state}"
            if decision.learning:
                history_entry += f" | learned: {decision.learning}"
            previous_actions.append(history_entry)
            final_state = decision.current_state
            continue
        
        # For click/type/scroll, we need to find the element first
        step_result = AutoStepResult(
            step_number=step_num,
            current_state=decision.current_state,
            action=decision.action.value,
            target=decision.target,
            value=decision.value,
            reasoning=decision.reasoning,
            success=False
        )
        
        # SPECIAL HANDLING FOR SCROLL: Always use window center for reliable scrolling
        if decision.action == OrchestratorActionType.SCROLL:
            # Calculate the center of the window for scrolling
            # This is more reliable than trying to find "document" or generic scroll targets
            global_x = window.bounds.left + (window.bounds.width // 2)
            global_y = window.bounds.top + (window.bounds.height // 2)
            step_result.coordinates = [global_x, global_y]
            print(f"  Scrolling at window center: ({global_x}, {global_y})")
            
            try:
                # Helper to build rich history entry
                def build_history_entry_scroll(action_desc: str) -> str:
                    entry = f"{action_desc} | saw: {decision.current_state}"
                    if decision.learning:
                        entry += f" | learned: {decision.learning}"
                    return entry
                
                action_result = execute_action(
                    action_type=ActionType.SCROLL,
                    x=global_x,
                    y=global_y,
                    scroll_direction=decision.value or "down"
                )
                previous_actions.append(build_history_entry_scroll(f"scrolled {decision.value} at center of screen"))
                
                if action_result.get("success"):
                    step_result.success = True
                    print(f"  ✓ Scroll completed")
                else:
                    step_result.error = action_result.get("error", "Unknown error")
                    print(f"  ✗ Scroll failed: {step_result.error}")
            except Exception as e:
                step_result.error = str(e)
                print(f"  ✗ Exception: {e}")
            
            steps.append(step_result)
            final_state = decision.current_state
            
            # Check for scroll loop
            is_loop, pattern = detect_loop("scroll", decision.value or "down")
            if is_loop:
                loop_warning = f"🚨 LOOP DETECTED ({pattern}): You've scrolled {decision.value or 'down'} {LOOP_THRESHOLD} times! STOP scrolling and try a COMPLETELY DIFFERENT approach - look for navigation elements or click something visible NOW."
                previous_actions.append(loop_warning)
                print(f"  ⚠️ Scroll loop detected! Pattern: {pattern}")
            
            time.sleep(0.5)
            continue
        
        if decision.target:
            # Use VisionAgent to find the element (for click/type actions)
            detection = vision.detect(screenshot_bytes, decision.target)
            
            if detection is None:
                print(f"  ✗ Could not find: {decision.target}")
                step_result.error = f"Element not found: {decision.target}"
                steps.append(step_result)
                # Build rich history entry with what was seen and what failed
                history_entry = f"FAILED to find '{decision.target}' | saw: {decision.current_state}"
                if decision.learning:
                    history_entry += f" | learned: {decision.learning}"
                previous_actions.append(history_entry)
                final_state = decision.current_state
                continue
            
            # Calculate coordinates
            # Use slight upward offset (-0.2) for clicks to hit top portion of elements
            # This helps with search bars, buttons, etc. where clickable area is smaller
            y_offset = -0.2 if decision.action == OrchestratorActionType.CLICK else 0.0
            
            global_x, global_y = calculate_screen_coordinates(
                detection=detection,
                window_left=window.bounds.left,
                window_top=window.bounds.top,
                window_width=window.bounds.width,
                window_height=window.bounds.height,
                screenshot_width=screenshot_width,
                screenshot_height=screenshot_height,
                y_offset_ratio=y_offset
            )
            
            step_result.coordinates = [global_x, global_y]
            print(f"  Found at: ({global_x}, {global_y}) [y_offset: {y_offset}]")
            
            # Execute the action
            try:
                # Helper to build rich history entry
                def build_history_entry(action_desc: str) -> str:
                    entry = f"{action_desc} | saw: {decision.current_state}"
                    if decision.learning:
                        entry += f" | learned: {decision.learning}"
                    return entry
                
                if decision.action == OrchestratorActionType.CLICK:
                    action_result = execute_action(
                        action_type=ActionType.CLICK,
                        x=global_x,
                        y=global_y
                    )
                    previous_actions.append(build_history_entry(f"clicked '{decision.target}'"))
                    
                elif decision.action == OrchestratorActionType.TYPE:
                    action_result = execute_action(
                        action_type=ActionType.TYPE,
                        x=global_x,
                        y=global_y,
                        text=decision.value or ""
                    )
                    previous_actions.append(build_history_entry(f"typed '{decision.value}' in '{decision.target}'"))
                    
                # Note: SCROLL is handled separately above (uses window center)
                else:
                    action_result = {"success": False, "error": f"Unknown action: {decision.action}"}
                
                if action_result.get("success"):
                    step_result.success = True
                    print(f"  ✓ Action completed")
                else:
                    step_result.error = action_result.get("error", "Unknown error")
                    print(f"  ✗ Action failed: {step_result.error}")
                    
            except Exception as e:
                step_result.error = str(e)
                print(f"  ✗ Exception: {e}")
        else:
            step_result.error = "No target specified for action"
            print(f"  ✗ No target specified")
        
        steps.append(step_result)
        final_state = decision.current_state
        
        # Check for loop detection
        is_loop, pattern = detect_loop(decision.action.value, decision.target or "")
        if is_loop:
            # Special handling for shopping flows
            if "add" in (decision.target or "").lower() and "bag" in (decision.target or "").lower():
                loop_warning = f"🚨 CRITICAL LOOP ({pattern}): You've clicked 'Add to Bag' type buttons {LOOP_THRESHOLD}+ times! The item IS ADDED. NOW you MUST click the BAG/CART ICON in the TOP NAVIGATION or HEADER - NOT another 'Add to Bag' button! Look for a bag icon 🛒 in the top-right corner or bottom navigation bar."
            else:
                loop_warning = f"🚨 LOOP DETECTED ({pattern}): You've done '{decision.action.value}' on similar targets {LOOP_THRESHOLD} times! STOP and try a COMPLETELY DIFFERENT approach. Look for NAVIGATION elements (icons in header/footer) instead of repeating the same action."
            previous_actions.append(loop_warning)
            print(f"  ⚠️ Loop detected! Pattern: {pattern}")
        
        # Wait for UI to update
        time.sleep(0.5)
    
    # 6. Determine final status
    if success:
        status = "success"
    elif len(steps) >= request.max_steps:
        status = "max_steps_reached"
    elif any(s.success for s in steps):
        status = "partial"
    else:
        status = "failed"
    
    print(f"\n{'='*60}")
    print(f"Auto execution complete: {status}")
    print(f"Steps taken: {len(steps)}/{request.max_steps}")
    print(f"{'='*60}\n")
    
    return AutoResponse(
        status=status,
        goal=request.instruction,
        success=success,
        steps_taken=len(steps),
        max_steps=request.max_steps,
        final_state=final_state,
        steps=steps
    )


# =============================================================================
# SSE Streaming Endpoint
# =============================================================================

@app.post("/auto/stream")
async def auto_execute_stream(request: AutoRequest):
    """
    SSE streaming version of /auto endpoint.
    
    Streams step-by-step updates as the agent executes.
    Each event is a JSON object with event type and data.
    
    Event types:
    - "start": Execution started
    - "step": A step was executed
    - "complete": Execution finished successfully
    - "error": An error occurred
    """
    
    async def event_generator():
        # 1. Resolve window if not provided
        window_title = request.window_title
        
        if not window_title:
            yield f"data: {json.dumps({'event': 'status', 'message': 'Resolving target window...'})}\n\n"
            await asyncio.sleep(0)
            
            try:
                resolver = WindowResolverAgent()
                all_windows = list_windows()
                
                windows_for_resolver = [
                    {"title": w.title, "app_name": w.app_name}
                    for w in all_windows
                ]
                
                match = resolver.resolve(request.instruction, windows_for_resolver)
                
                if match:
                    window_title = match.window_title
                    yield f"data: {json.dumps({'event': 'status', 'message': f'Target window: {window_title}'})}\n\n"
                else:
                    yield f"data: {json.dumps({'event': 'error', 'message': 'Could not determine target window'})}\n\n"
                    return
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Window resolution failed: {str(e)}'})}\n\n"
                return
        
        # 2. Find the window
        window = get_window_by_title(window_title)
        if not window:
            yield f"data: {json.dumps({'event': 'error', 'message': f'Window not found: {window_title}'})}\n\n"
            return
        
        # 3. Initialize agents
        try:
            orchestrator = OrchestratorAgent()
            vision = VisionAgent()
        except ValueError as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"
            return
        
        # 4. Activate window
        activate_window(window)
        
        # 5. Send start event
        yield f"data: {json.dumps({'event': 'start', 'goal': request.instruction, 'window': window_title, 'max_steps': request.max_steps})}\n\n"
        await asyncio.sleep(0)
        
        # 6. Run the reactive loop
        steps = []
        previous_actions = []
        final_state = "Unknown"
        success = False
        
        # Loop detection
        recent_actions = []
        LOOP_THRESHOLD = 3
        
        def detect_loop(action: str, target: str) -> tuple[bool, str]:
            """Check if we're stuck in a loop doing similar actions."""
            recent_actions.append((action, target.lower() if target else ""))
            if len(recent_actions) > LOOP_THRESHOLD:
                recent_actions.pop(0)
            
            if len(recent_actions) >= LOOP_THRESHOLD:
                actions_only = [a[0] for a in recent_actions]
                if len(set(actions_only)) == 1:
                    targets = [a[1] for a in recent_actions]
                    if len(set(targets)) == 1:
                        return True, f"exact: {action} on '{target}'"
                    keywords = ["add to bag", "add to cart", "buy now", "add", "remove"]
                    for kw in keywords:
                        if all(kw in t for t in targets):
                            return True, f"similar: targets contain '{kw}'"
            return False, ""
        
        for step_num in range(1, request.max_steps + 1):
            # Capture screenshot
            try:
                screenshot_bytes = capture_window(window)
                screenshot_width, screenshot_height = get_screenshot_dimensions(window)
            except Exception as e:
                step_data = {
                    'step_number': step_num,
                    'action': 'error',
                    'success': False,
                    'error': str(e),
                    'current_state': 'Failed to capture screenshot'
                }
                yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                break
            
            # Get orchestrator decision
            decision = orchestrator.analyze_and_decide(
                screenshot_bytes=screenshot_bytes,
                goal=request.instruction,
                previous_actions=previous_actions
            )
            
            # Check terminal states
            if decision.goal_complete or decision.action == OrchestratorActionType.DONE:
                step_data = {
                    'step_number': step_num,
                    'action': 'done',
                    'target': None,
                    'value': None,
                    'reasoning': decision.reasoning,
                    'current_state': decision.current_state,
                    'success': True
                }
                yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                final_state = decision.current_state
                success = True
                break
            
            if decision.action == OrchestratorActionType.STUCK:
                step_data = {
                    'step_number': step_num,
                    'action': 'stuck',
                    'target': None,
                    'value': None,
                    'reasoning': decision.reasoning,
                    'current_state': decision.current_state,
                    'success': False,
                    'error': 'Agent is stuck'
                }
                yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                final_state = decision.current_state
                break
            
            # Handle wait action
            if decision.action == OrchestratorActionType.WAIT:
                wait_time = float(decision.value) if decision.value else 1.0
                step_data = {
                    'step_number': step_num,
                    'action': 'wait',
                    'value': str(wait_time),
                    'reasoning': decision.reasoning,
                    'current_state': decision.current_state,
                    'success': True
                }
                yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                await asyncio.sleep(wait_time)
                
                history_entry = f"waited {wait_time}s | saw: {decision.current_state}"
                if decision.learning:
                    history_entry += f" | learned: {decision.learning}"
                previous_actions.append(history_entry)
                final_state = decision.current_state
                continue
            
            # Initialize step result
            step_data = {
                'step_number': step_num,
                'action': decision.action.value,
                'target': decision.target,
                'value': decision.value,
                'reasoning': decision.reasoning,
                'current_state': decision.current_state,
                'success': False
            }
            
            # Handle scroll at window center
            if decision.action == OrchestratorActionType.SCROLL:
                global_x = window.bounds.left + (window.bounds.width // 2)
                global_y = window.bounds.top + (window.bounds.height // 2)
                step_data['coordinates'] = [global_x, global_y]
                
                try:
                    action_result = execute_action(
                        action_type=ActionType.SCROLL,
                        x=global_x,
                        y=global_y,
                        scroll_direction=decision.value or "down"
                    )
                    
                    history_entry = f"scrolled {decision.value} at center | saw: {decision.current_state}"
                    if decision.learning:
                        history_entry += f" | learned: {decision.learning}"
                    previous_actions.append(history_entry)
                    
                    if action_result.get("success"):
                        step_data['success'] = True
                    else:
                        step_data['error'] = action_result.get("error", "Unknown error")
                except Exception as e:
                    step_data['error'] = str(e)
                
                yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                final_state = decision.current_state
                
                is_loop, pattern = detect_loop("scroll", decision.value or "down")
                if is_loop:
                    previous_actions.append(f"🚨 LOOP ({pattern}): Scrolled {LOOP_THRESHOLD}x - STOP and try clicking visible elements or navigation")
                
                await asyncio.sleep(0.5)
                continue
            
            # For click/type, find element first
            if decision.target:
                detection = vision.detect(screenshot_bytes, decision.target)
                
                if detection is None:
                    step_data['error'] = f"Element not found: {decision.target}"
                    yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
                    
                    history_entry = f"FAILED to find '{decision.target}' | saw: {decision.current_state}"
                    if decision.learning:
                        history_entry += f" | learned: {decision.learning}"
                    previous_actions.append(history_entry)
                    final_state = decision.current_state
                    await asyncio.sleep(0.3)
                    continue
                
                # Calculate coordinates
                y_offset = -0.2 if decision.action == OrchestratorActionType.CLICK else 0.0
                
                global_x, global_y = calculate_screen_coordinates(
                    detection=detection,
                    window_left=window.bounds.left,
                    window_top=window.bounds.top,
                    window_width=window.bounds.width,
                    window_height=window.bounds.height,
                    screenshot_width=screenshot_width,
                    screenshot_height=screenshot_height,
                    y_offset_ratio=y_offset
                )
                
                step_data['coordinates'] = [global_x, global_y]
                
                # Execute action
                try:
                    def build_history(action_desc):
                        entry = f"{action_desc} | saw: {decision.current_state}"
                        if decision.learning:
                            entry += f" | learned: {decision.learning}"
                        return entry
                    
                    if decision.action == OrchestratorActionType.CLICK:
                        action_result = execute_action(
                            action_type=ActionType.CLICK,
                            x=global_x,
                            y=global_y
                        )
                        previous_actions.append(build_history(f"clicked '{decision.target}'"))
                        
                    elif decision.action == OrchestratorActionType.TYPE:
                        action_result = execute_action(
                            action_type=ActionType.TYPE,
                            x=global_x,
                            y=global_y,
                            text=decision.value or ""
                        )
                        previous_actions.append(build_history(f"typed '{decision.value}' in '{decision.target}'"))
                    else:
                        action_result = {"success": False, "error": f"Unknown action"}
                    
                    if action_result.get("success"):
                        step_data['success'] = True
                    else:
                        step_data['error'] = action_result.get("error", "Unknown error")
                        
                except Exception as e:
                    step_data['error'] = str(e)
            else:
                step_data['error'] = "No target specified"
            
            yield f"data: {json.dumps({'event': 'step', 'step': step_data})}\n\n"
            final_state = decision.current_state
            
            # Loop detection
            is_loop, pattern = detect_loop(decision.action.value, decision.target or "")
            if is_loop:
                if "add" in (decision.target or "").lower() and "bag" in (decision.target or "").lower():
                    previous_actions.append(f"🚨 CRITICAL: Item IS added! NOW click BAG/CART ICON in TOP NAVIGATION - NOT 'Add to Bag'!")
                else:
                    previous_actions.append(f"🚨 LOOP ({pattern}): STOP repeating! Try NAVIGATION elements (header/footer icons)")
            
            await asyncio.sleep(0.5)
        
        # Determine final status
        steps_taken = step_num
        if success:
            status = "success"
        elif steps_taken >= request.max_steps:
            status = "max_steps_reached"
        else:
            status = "failed"
        
        # Send complete event
        yield f"data: {json.dumps({'event': 'complete', 'status': status, 'success': success, 'steps_taken': steps_taken, 'final_state': final_state})}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


# =============================================================================
# Computer Use Endpoint (Gemini Computer Use Tool)
# =============================================================================

def get_browser_url(app_name: str = "") -> str:
    """Get the current URL from the frontmost browser tab via AppleScript."""
    import subprocess
    browsers = {
        "Google Chrome": 'tell application "Google Chrome" to get URL of active tab of front window',
        "Safari": 'tell application "Safari" to get URL of front document',
        "Arc": 'tell application "Arc" to get URL of active tab of front window',
        "Brave Browser": 'tell application "Brave Browser" to get URL of active tab of front window',
        "Microsoft Edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
    }
    candidates = [app_name] if app_name in browsers else list(browsers.keys())
    for name in candidates:
        script = browsers.get(name)
        if not script:
            continue
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=2,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except Exception:
            continue
    return ""


def cu_to_global(x_norm: int, y_norm: int, window) -> tuple[int, int]:
    """Convert Computer Use 0-999 normalized coords to global screen coords."""
    global_x = int(window.bounds.left + (x_norm / 1000) * window.bounds.width)
    global_y = int(window.bounds.top + (y_norm / 1000) * window.bounds.height)
    return global_x, global_y


def execute_cu_action(action_name: str, args: dict, window) -> dict:
    """
    Execute a single Computer Use action.

    Returns a result dict to send back as FunctionResponse.
    """
    result = {}

    if action_name == "open_web_browser":
        activate_window(window)

    elif action_name == "wait_5_seconds":
        time.sleep(5)

    elif action_name == "click_at":
        gx, gy = cu_to_global(args["x"], args["y"], window)
        human_click(gx, gy)
        result["coordinates"] = [gx, gy]

    elif action_name == "hover_at":
        gx, gy = cu_to_global(args["x"], args["y"], window)
        pyautogui.moveTo(gx, gy, duration=0.2)
        result["coordinates"] = [gx, gy]

    elif action_name == "type_text_at":
        gx, gy = cu_to_global(args["x"], args["y"], window)
        text = args.get("text", "")
        press_enter = args.get("press_enter", True)
        clear_first = args.get("clear_before_typing", True)

        human_click(gx, gy)
        time.sleep(0.3)

        if clear_first:
            pyautogui.hotkey("command", "a")
            time.sleep(0.1)
            pyautogui.press("backspace")
            time.sleep(0.1)

        pyautogui.write(text, interval=0.03)

        if press_enter:
            time.sleep(0.1)
            pyautogui.press("enter")

        result["coordinates"] = [gx, gy]
        result["text"] = text

    elif action_name == "scroll_document":
        direction = args.get("direction", "down")
        gx = window.bounds.left + window.bounds.width // 2
        gy = window.bounds.top + window.bounds.height // 2
        human_scroll(direction, gx, gy)
        result["direction"] = direction

    elif action_name == "scroll_at":
        gx, gy = cu_to_global(args["x"], args["y"], window)
        direction = args.get("direction", "down")
        magnitude = args.get("magnitude", 800)
        clicks = max(1, int(magnitude / 100))
        human_scroll(direction, gx, gy, clicks=clicks)
        result["coordinates"] = [gx, gy]
        result["direction"] = direction

    elif action_name == "key_combination":
        keys_str = args.get("keys", "")
        keys = [k.strip().lower() for k in keys_str.split("+")]
        key_map = {"control": "ctrl", "meta": "command", "cmd": "command"}
        keys = [key_map.get(k, k) for k in keys]
        if len(keys) == 1:
            pyautogui.press(keys[0])
        else:
            pyautogui.hotkey(*keys)
        result["keys"] = keys_str

    elif action_name == "navigate":
        url = args.get("url", "")
        pyautogui.hotkey("command", "l")
        time.sleep(0.3)
        pyautogui.hotkey("command", "a")
        time.sleep(0.1)
        pyautogui.write(url, interval=0.02)
        time.sleep(0.1)
        pyautogui.press("enter")
        result["url"] = url

    elif action_name == "search":
        pyautogui.hotkey("command", "l")
        time.sleep(0.3)

    elif action_name == "go_back":
        pyautogui.hotkey("command", "[")

    elif action_name == "go_forward":
        pyautogui.hotkey("command", "]")

    elif action_name == "drag_and_drop":
        sx, sy = cu_to_global(args["x"], args["y"], window)
        dx, dy = cu_to_global(args["destination_x"], args["destination_y"], window)
        pyautogui.moveTo(sx, sy, duration=0.2)
        pyautogui.mouseDown()
        time.sleep(0.1)
        pyautogui.moveTo(dx, dy, duration=0.4)
        time.sleep(0.1)
        pyautogui.mouseUp()
        result["from"] = [sx, sy]
        result["to"] = [dx, dy]

    else:
        result["warning"] = f"Unrecognised action: {action_name}"

    return result


@app.post("/cu/stream")
async def computer_use_stream(request: CURequest):
    """
    SSE streaming endpoint using Gemini Computer Use.

    The Computer Use model sees the screenshot and directly outputs actions
    (click_at, type_text_at, scroll, etc.) with exact coordinates — replacing
    the OrchestratorAgent + VisionAgent two-call pattern.

    Event types:
    - "start": Execution started
    - "thinking": Model's reasoning (when available)
    - "action": An action was executed
    - "complete": Execution finished
    - "error": An error occurred
    """

    async def event_generator():
        # 1. Resolve window
        window_title = request.window_title

        if not window_title:
            yield f"data: {json.dumps({'event': 'status', 'message': 'Resolving target window...'})}\n\n"
            await asyncio.sleep(0)

            try:
                resolver = WindowResolverAgent()
                all_windows = list_windows()
                windows_for_resolver = [
                    {"title": w.title, "app_name": w.app_name}
                    for w in all_windows
                ]
                match = resolver.resolve(request.instruction, windows_for_resolver)
                if match:
                    window_title = match.window_title
                    yield f"data: {json.dumps({'event': 'status', 'message': f'Target window: {window_title}'})}\n\n"
                else:
                    yield f"data: {json.dumps({'event': 'error', 'message': 'Could not determine target window'})}\n\n"
                    return
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Window resolution failed: {str(e)}'})}\n\n"
                return

        # 2. Find and activate window
        window = get_window_by_title(window_title)
        if not window:
            yield f"data: {json.dumps({'event': 'error', 'message': f'Window not found: {window_title}'})}\n\n"
            return

        # 3. Initialise Computer Use agent
        try:
            agent = ComputerUseAgent()
        except ValueError as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"
            return

        activate_window(window)
        time.sleep(0.5)

        yield f"data: {json.dumps({'event': 'start', 'goal': request.instruction, 'window': window_title, 'max_steps': request.max_steps, 'model': agent.model})}\n\n"
        await asyncio.sleep(0)

        # 4. Capture initial screenshot and start
        try:
            screenshot_bytes = capture_window(window)
        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': f'Screenshot failed: {str(e)}'})}\n\n"
            return

        print(f"[CU] Starting — goal: {request.instruction}")
        cu_response = agent.start(request.instruction, screenshot_bytes)

        step_num = 0

        # 5. Agent loop
        for turn in range(request.max_steps):
            if cu_response.thinking:
                yield f"data: {json.dumps({'event': 'thinking', 'text': cu_response.thinking})}\n\n"
                await asyncio.sleep(0)

            if cu_response.text:
                yield f"data: {json.dumps({'event': 'status', 'message': cu_response.text})}\n\n"
                await asyncio.sleep(0)

            if cu_response.is_done:
                print(f"[CU] Done — {cu_response.text}")
                break

            # Execute all actions from this turn
            action_results: list[tuple[str, dict]] = []

            for action in cu_response.actions:
                step_num += 1
                step_data = {
                    "step_number": step_num,
                    "action": action.name,
                    "args": action.args,
                    "success": False,
                }

                if action.safety_decision:
                    decision_type = action.safety_decision.get("decision", "")
                    explanation = action.safety_decision.get("explanation", "")
                    if decision_type == "require_confirmation":
                        step_data["safety_warning"] = explanation
                        yield f"data: {json.dumps({'event': 'safety', 'explanation': explanation, 'action': action.name})}\n\n"

                try:
                    print(f"[CU] Step {step_num}: {action.name}({action.args})")
                    result = execute_cu_action(action.name, action.args, window)
                    step_data["success"] = True
                    step_data["result"] = result
                    action_results.append((action.name, result))
                except Exception as e:
                    error_msg = str(e)
                    print(f"[CU] Error on {action.name}: {error_msg}")
                    step_data["error"] = error_msg
                    action_results.append((action.name, {"error": error_msg}))

                yield f"data: {json.dumps({'event': 'action', 'step': step_data})}\n\n"
                await asyncio.sleep(0)

            # Wait for any UI updates to settle
            time.sleep(1.0)

            # Capture new screenshot and get browser URL
            try:
                screenshot_bytes = capture_window(window)
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Screenshot failed: {str(e)}'})}\n\n"
                break

            current_url = get_browser_url(window.app_name or "")
            cu_response = agent.step(action_results, screenshot_bytes, current_url=current_url)

        # 6. Complete
        success = cu_response.is_done
        status = "success" if success else ("max_steps_reached" if step_num >= request.max_steps else "failed")

        yield f"data: {json.dumps({'event': 'complete', 'status': status, 'success': success, 'steps_taken': step_num, 'final_message': cu_response.text or ''})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


# =============================================================================
# Claude Computer Use Endpoint
# =============================================================================

_KEY_ALIASES = {
    "cmd": "command",
    "super": "command",
    "control": "ctrl",
    "ctl": "ctrl",
    "option": "alt",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "spacebar": "space",
    "page up": "pageup",
    "page down": "pagedown",
    "caps lock": "capslock",
    "print screen": "printscreen",
}
_KEY_MODIFIERS = {"command", "ctrl", "alt", "shift"}
_MACOS_COMMAND_SHORTCUT_KEYS = {"a", "c", "f", "l", "n", "p", "r", "s", "t", "v", "w", "x", "z"}


def _normalise_key_chord(action) -> list[str]:
    """Validate one generic Computer Use key chord for pyautogui."""
    raw_keys = action.keys or []
    if raw_keys:
        if len(raw_keys) == 1 and "+" in raw_keys[0]:
            parts = raw_keys[0].split("+")
        else:
            parts = raw_keys
    else:
        raw_text = (action.text or "").strip()
        if not raw_text:
            raise ValueError("Keyboard action did not include a key or chord.")
        phrase = _KEY_ALIASES.get(raw_text.lower())
        if phrase:
            parts = [phrase]
        else:
            parts = raw_text.split("+")

    mapped: list[str] = []
    supported_keys = {str(key).lower() for key in pyautogui.KEYBOARD_KEYS}
    for part in parts:
        key = str(part).strip().lower()
        key = _KEY_ALIASES.get(key, key)
        if not key or any(character.isspace() for character in key):
            raise ValueError(
                "Keyboard actions may contain only one key or one chord. "
                "Send sequential operations as separate actions."
            )
        if key not in supported_keys:
            raise ValueError(f"Unsupported keyboard key: {part!r}.")
        mapped.append(key)

    non_modifiers = [key for key in mapped if key not in _KEY_MODIFIERS]
    if len(non_modifiers) > 1:
        raise ValueError(
            "Keyboard actions may contain only one non-modifier key per chord. "
            "Send sequential operations as separate actions."
        )

    if (
        sys.platform == "darwin"
        and "ctrl" in mapped
        and non_modifiers
        and non_modifiers[0] in _MACOS_COMMAND_SHORTCUT_KEYS
    ):
        raise ValueError(
            f"Use Command+{non_modifiers[0].upper()} instead of "
            f"Control+{non_modifiers[0].upper()} for this standard macOS shortcut."
        )

    return mapped


def execute_claude_action(action, window) -> dict:
    """Execute a single Claude Computer Use action. Coords are in window-local pixels."""
    result = {}
    atype = action.action

    if atype == "screenshot":
        pass

    elif atype in ("left_click", "right_click", "middle_click", "double_click", "triple_click"):
        if action.coordinate:
            gx = window.bounds.left + action.coordinate[0]
            gy = window.bounds.top + action.coordinate[1]
            btn = action.button or "left"
            if atype == "left_click":
                human_click(gx, gy)
            elif atype == "right_click":
                pyautogui.rightClick(gx, gy)
            elif atype == "middle_click":
                pyautogui.middleClick(gx, gy)
            elif atype == "double_click":
                pyautogui.doubleClick(gx, gy)
            elif atype == "triple_click":
                pyautogui.tripleClick(gx, gy)
            result["coordinates"] = [gx, gy]

    elif atype == "type":
        if action.text:
            pyautogui.write(action.text, interval=0.03)
        result["text"] = action.text

    elif atype == "set_text_field":
        if not action.coordinate or len(action.coordinate) != 2:
            raise ValueError("set_text_field requires a valid [x, y] coordinate.")
        if action.text is None:
            raise ValueError("set_text_field requires a string value.")
        local_x, local_y = action.coordinate
        if not (0 <= local_x < window.bounds.width and 0 <= local_y < window.bounds.height):
            raise ValueError("set_text_field coordinate is outside the target window.")

        gx = window.bounds.left + local_x
        gy = window.bounds.top + local_y
        human_click(gx, gy)
        time.sleep(0.2)
        select_all_modifier = "command" if sys.platform == "darwin" else "ctrl"
        pyautogui.hotkey(select_all_modifier, "a")
        time.sleep(0.1)
        pyautogui.press("backspace")
        if action.text:
            time.sleep(0.1)
            pyautogui.write(action.text, interval=0.03)
        result["coordinates"] = [gx, gy]
        result["field_label"] = action.field_label
        result["text"] = action.text

    elif atype == "key":
        mapped = _normalise_key_chord(action)
        if len(mapped) == 1:
            pyautogui.press(mapped[0])
        else:
            pyautogui.hotkey(*mapped)
        result["keys"] = mapped

    elif atype == "mouse_move":
        if action.coordinate:
            gx = window.bounds.left + action.coordinate[0]
            gy = window.bounds.top + action.coordinate[1]
            pyautogui.moveTo(gx, gy, duration=0.2)
            result["coordinates"] = [gx, gy]

    elif atype == "scroll":
        if action.coordinate:
            gx = window.bounds.left + action.coordinate[0]
            gy = window.bounds.top + action.coordinate[1]
        else:
            gx = window.bounds.left + window.bounds.width // 2
            gy = window.bounds.top + window.bounds.height // 2
        direction = action.scroll_direction or "down"
        amount = action.scroll_amount or 3
        clicks = amount * 3
        human_scroll(direction, gx, gy, clicks=clicks)
        result["direction"] = direction

    elif atype == "left_click_drag":
        # Claude's computer tool uses coordinate for the drag destination.
        # Retain end_coordinate for older internally constructed actions.
        start = action.start_coordinate
        end = action.coordinate if action.coordinate is not None else action.end_coordinate
        for label, point in (("start_coordinate", start), ("coordinate", end)):
            if (
                not isinstance(point, (list, tuple)) or len(point) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in point)
                or not (0 <= point[0] < window.bounds.width and 0 <= point[1] < window.bounds.height)
            ):
                raise ValueError(f"left_click_drag requires {label} inside the target window.")
        sx, sy = window.bounds.left + start[0], window.bounds.top + start[1]
        dx, dy = window.bounds.left + end[0], window.bounds.top + end[1]
        duration = getattr(action, "duration", None)
        duration = 0.4 if duration is None else duration
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not (0.15 <= duration <= 1.5):
            raise ValueError("Swipe duration must be between 0.15 and 1.5 seconds.")
        if start == end:
            raise ValueError("Swipe start and destination must differ.")
        pyautogui.moveTo(sx, sy, duration=0.2)
        try:
            pyautogui.mouseDown(button="left")
            time.sleep(0.1)
            pyautogui.moveTo(dx, dy, duration=duration)
        finally:
            pyautogui.mouseUp(button="left")
        result["coordinates"] = [dx, dy]
        result["from"] = [sx, sy]
        result["to"] = [dx, dy]
        result["duration_seconds"] = duration
        time.sleep(0.35)  # Observe the settled result, not the finger-down displacement.

    elif atype == "hold_key":
        if action.text and action.duration:
            pyautogui.keyDown(action.text)
            time.sleep(action.duration)
            pyautogui.keyUp(action.text)

    elif atype == "wait":
        time.sleep(2)

    else:
        raise ValueError(f"Unrecognised Claude Computer Use action: {atype}")

    return result


@app.post("/claude-cu/stream")
async def claude_computer_use_stream(request: CURequest):
    """
    NOT IN USE — legacy POC endpoint for running a single freeform instruction
    via Claude Computer Use on a target window.

    Superseded by /feature/{id}/execute (execute_tests_stream) which supports
    full structured test suites, cloud integration, pause/resume/abort/guidance,
    and per-test pass/fail tracking.

    Works on any application (browser, desktop, terminal).
    Coordinates are in actual pixels — no normalization.

    Event types: start, thinking, action, complete, error
    """

    engine = None
    bound_window = None
    if sys.platform == "darwin":
        if request.native_bridge is None:
            raise HTTPException(status_code=400, detail="Native execution requires the updated Clariti desktop app.")
        if not request.window_title:
            raise HTTPException(status_code=400, detail="Select a target window before execution.")
        async def control_single(command):
            if command == "stop":
                await engine.cancel()
            else:
                engine.status = "paused" if command == "pause" else "running"
        engine = NativeExecutionEngine(request.native_bridge, "single-instruction", control_single)
        try:
            bound_window = await engine.resolve(request.window_title)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def event_generator():
        window_title = request.window_title

        if not window_title:
            yield f"data: {json.dumps({'event': 'status', 'message': 'Resolving target window...'})}\n\n"
            await asyncio.sleep(0)
            try:
                resolver = WindowResolverAgent()
                all_windows = list_windows()
                windows_for_resolver = [
                    {"title": w.title, "app_name": w.app_name}
                    for w in all_windows
                ]
                match = resolver.resolve(request.instruction, windows_for_resolver)
                if match:
                    window_title = match.window_title
                    yield f"data: {json.dumps({'event': 'status', 'message': f'Target window: {window_title}'})}\n\n"
                else:
                    yield f"data: {json.dumps({'event': 'error', 'message': 'Could not determine target window'})}\n\n"
                    return
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Window resolution failed: {str(e)}'})}\n\n"
                return

        window = bound_window if engine else get_window_by_title(window_title)
        if not window:
            yield f"data: {json.dumps({'event': 'error', 'message': f'Window not found: {window_title}'})}\n\n"
            return

        try:
            agent = ClaudeComputerUseAgent(
                display_width=window.bounds.width,
                display_height=window.bounds.height,
                cloud_token=request.cloud_token,
            )
        except ValueError as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"
            return

        if engine is None:
            activate_window(window)
            await asyncio.sleep(0.5)

        yield f"data: {json.dumps({'event': 'start', 'goal': request.instruction, 'window': window_title, 'max_steps': request.max_steps, 'model': agent.model})}\n\n"
        await asyncio.sleep(0)

        try:
            screenshot_bytes = await engine.capture(agent) if engine else await asyncio.to_thread(capture_window, window)
        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': f'Screenshot failed: {str(e)}'})}\n\n"
            return

        print(f"[Claude-CU] Starting — goal: {request.instruction}")
        cu_response = await asyncio.to_thread(agent.start, request.instruction, screenshot_bytes)

        step_num = 0

        for turn in range(request.max_steps):
            if engine and engine.cancelled:
                break
            while engine and engine.status == "paused":
                await asyncio.sleep(0.1)
            if cu_response.thinking:
                yield f"data: {json.dumps({'event': 'thinking', 'text': cu_response.thinking})}\n\n"
                await asyncio.sleep(0)

            if cu_response.text:
                yield f"data: {json.dumps({'event': 'status', 'message': cu_response.text})}\n\n"
                await asyncio.sleep(0)

            if cu_response.is_done:
                print(f"[Claude-CU] Done — {cu_response.text}")
                break

            tool_use_ids: list[str] = []

            for action in cu_response.actions:
                if engine and engine.cancelled:
                    break
                step_num += 1

                if action.action == "screenshot":
                    tool_use_ids.append(action.tool_use_id)
                    continue

                step_data = {
                    "step_number": step_num,
                    "action": action.action,
                    "args": {},
                    "success": False,
                    "reasoning": cu_response.thinking or cu_response.text or "",
                }
                if action.coordinate:
                    step_data["args"]["coordinate"] = action.coordinate
                if action.text:
                    step_data["args"]["text"] = action.text
                if action.scroll_direction:
                    step_data["args"]["direction"] = action.scroll_direction

                try:
                    print(f"[Claude-CU] Step {step_num}: {action.action}({step_data['args']})")
                    result = await engine.perform(action) if engine else await asyncio.to_thread(execute_claude_action, action, window)
                    step_data["success"] = True
                    step_data["result"] = result
                except Exception as e:
                    error_msg = str(e)
                    print(f"[Claude-CU] Error on {action.action}: {error_msg}")
                    step_data["error"] = error_msg

                tool_use_ids.append(action.tool_use_id)

                yield f"data: {json.dumps({'event': 'action', 'step': step_data})}\n\n"
                await asyncio.sleep(0)

            await asyncio.sleep(1.0)

            try:
                screenshot_bytes = await engine.capture(agent) if engine else await asyncio.to_thread(capture_window, window)
            except Exception as e:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Screenshot failed: {str(e)}'})}\n\n"
                break

            cu_response = await asyncio.to_thread(agent.step, tool_use_ids, screenshot_bytes)

        success = cu_response.is_done
        status = "success" if success else ("max_steps_reached" if step_num >= request.max_steps else "failed")

        yield f"data: {json.dumps({'event': 'complete', 'status': status, 'success': success, 'steps_taken': step_num, 'final_message': cu_response.text or ''})}\n\n"

    return StreamingResponse(
        engine.wrap(event_generator(), LocalEvidence(None, owner_id="local", feature_id="single", window_id=bound_window.id)) if engine else event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


# =============================================================================
# Feature Context API (for Test Generation)
# =============================================================================

class CreateContextRequest(BaseModel):
    """Request to create a new feature context."""
    name: str
    description: str = ""


class AddTextRequest(BaseModel):
    """Request to add text notes to a context."""
    text: str
    source_name: str = "user_notes"


@app.post("/feature/create")
async def create_feature_context(request: CreateContextRequest):
    """
    Create a new feature context for test generation.
    
    Returns the context ID to use for adding inputs.
    """
    context = get_context_builder().create_context(request.name, request.description)
    return {
        "success": True,
        "context_id": context.id,
        "name": context.name,
        "created_at": context.created_at
    }


@app.get("/feature/list")
async def list_feature_contexts():
    """List all feature contexts."""
    return {
        "success": True,
        "contexts": get_context_builder().list_contexts()
    }


@app.get("/feature/{context_id}")
async def get_feature_context(context_id: str):
    """Get a feature context by ID."""
    context = get_context_builder().get_context(context_id)
    if not context:
        raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
    
    return {
        "success": True,
        "context": context.to_dict()
    }


@app.delete("/feature/{context_id}")
async def delete_feature_context(context_id: str):
    """Delete a feature context."""
    deleted = get_context_builder().delete_context(context_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
    
    return {"success": True, "message": f"Context {context_id} deleted"}


@app.post("/feature/{context_id}/image")
async def add_image_to_context(
    context_id: str,
    file: UploadFile = File(...),
    additional_context: str = Form("")
):
    """
    Add an image (Figma design, screenshot, etc.) to a feature context.
    
    The image will be analyzed by AI to extract UI elements.
    """
    try:
        context = get_context_builder().get_context(context_id)
        if not context:
            raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
        
        image_bytes = await file.read()
        
        item = get_context_builder().add_image(
            context_id=context_id,
            image_bytes=image_bytes,
            source_name=file.filename or "uploaded_image",
            additional_context=additional_context
        )
        
        if not item:
            raise HTTPException(status_code=500, detail="Failed to process image")
        
        return {
            "success": True,
            "item_id": item.id,
            "source_name": item.source_name,
            "extracted": item.extracted
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/feature/{context_id}/document")
async def add_document_to_context(
    context_id: str,
    file: UploadFile = File(...),
    additional_context: str = Form("")
):
    """
    Add a document (PRD PDF/DOCX, text file) to a feature context.
    
    The document will be analyzed to extract requirements.
    """
    try:
        context = get_context_builder().get_context(context_id)
        if not context:
            raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
        
        doc_bytes = await file.read()
        filename = file.filename or "document"
        
        # Determine file type
        if filename.endswith(".pdf"):
            file_type = "pdf"
        elif filename.endswith(".docx"):
            file_type = "docx"
        elif filename.endswith(".txt"):
            file_type = "txt"
        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported file type. Use .pdf, .docx, or .txt"
            )
        
        item = get_context_builder().add_document(
            context_id=context_id,
            document_bytes=doc_bytes,
            source_name=filename,
            file_type=file_type,
            additional_context=additional_context
        )
        
        if not item:
            raise HTTPException(status_code=500, detail="Failed to process document")
        
        return {
            "success": True,
            "item_id": item.id,
            "source_name": item.source_name,
            "extracted": item.extracted
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/feature/{context_id}/video")
async def add_video_to_context(
    context_id: str,
    file: UploadFile = File(...),
    additional_context: str = Form("")
):
    """
    Add a video (screen recording) to a feature context.
    
    The video will be analyzed to extract user flow steps.
    """
    try:
        context = get_context_builder().get_context(context_id)
        if not context:
            raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
        
        video_bytes = await file.read()
        
        item = get_context_builder().add_video(
            context_id=context_id,
            video_bytes=video_bytes,
            source_name=file.filename or "recording.mp4",
            additional_context=additional_context
        )
        
        if not item:
            raise HTTPException(status_code=500, detail="Failed to process video")
        
        return {
            "success": True,
            "item_id": item.id,
            "source_name": item.source_name,
            "extracted": item.extracted
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/feature/{context_id}/text")
async def add_text_to_context(context_id: str, request: AddTextRequest):
    """
    Add text notes to a feature context.
    
    Use this for user descriptions, acceptance criteria, notes, etc.
    """
    try:
        context = get_context_builder().get_context(context_id)
        if not context:
            raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
        
        item = get_context_builder().add_text(
            context_id=context_id,
            text=request.text,
            source_name=request.source_name
        )
        
        return {
            "success": True,
            "item_id": item.id,
            "source_name": item.source_name
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.patch("/feature/{context_id}/status")
async def update_context_status(context_id: str, status: str):
    """Update the status of a feature context."""
    valid_statuses = ["draft", "ready", "processing", "completed"]
    if status not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status. Use one of: {valid_statuses}"
        )
    
    updated = get_context_builder().update_status(context_id, status)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Context not found: {context_id}")
    
    return {"success": True, "status": status}


class BuildContextRequest(BaseModel):
    """Request to build context with optional feedback."""
    user_feedback: str = ""
    provider: str = "claude"


@app.post("/feature/{context_id}/build-context")
async def build_context(context_id: str, request: BuildContextRequest = None):
    """
    Process all uploaded items and build the unified context.
    
    This processes images, documents, and videos with AI to extract
    structured information. Returns a summary of what was understood.
    
    If user_feedback is provided, the context will be regenerated with corrections.
    """
    try:
        feedback = request.user_feedback if request else ""
        provider = request.provider if request else "claude"
        result = get_context_builder().build_context(context_id, feedback, provider=provider)
        
        message = "Context built successfully. Review the summary and generate test cases."
        if feedback:
            message = "Context regenerated with your feedback. Review the updated summary."
        
        return {
            "success": True,
            "context_id": context_id,
            "feature_name": result.get("feature_name"),
            "summary": result.get("summary"),
            "processed_items": result.get("processed_items"),
            "status": result.get("status"),
            "has_feedback": result.get("has_feedback", False),
            "message": message
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class GeneratePlanRequest(BaseModel):
    """Request to generate a test plan."""
    provider: str = "claude"


@app.post("/feature/{context_id}/generate-plan")
async def generate_test_plan(context_id: str, request: GeneratePlanRequest = None):
    """
    Generate text-based test cases for user review.
    
    This analyzes the processed context and creates human-readable test cases.
    User should review these before approving for executable generation.
    """
    try:
        provider = request.provider if request else "claude"
        result = get_context_builder().generate_test_plan(context_id, provider=provider)
        
        return {
            "success": True,
            "context_id": context_id,
            "feature_name": result.get("feature_name"),
            "feature_summary": result.get("feature_summary"),
            "test_count": len(result.get("test_cases", [])),
            "test_cases": result.get("test_cases", []),
            "coverage_notes": result.get("coverage_notes", ""),
            "status": result.get("status"),
            "message": "Test plan generated. Please review and approve to generate executable tests."
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ApproveTestsRequest(BaseModel):
    """Request to approve test cases."""
    approved_test_ids: list = None  # If None, approve all


@app.post("/feature/{context_id}/approve-tests")
async def approve_tests(context_id: str, request: ApproveTestsRequest = None):
    """
    Step 2: Approve test cases (mark as ready for execution).
    
    After user reviews the test plan, call this to approve tests.
    Optionally pass specific test IDs to approve only those.
    """
    try:
        approved_ids = request.approved_test_ids if request else None
        result = get_context_builder().approve_tests(context_id, approved_ids)
        
        return {
            "success": True,
            "context_id": context_id,
            "feature_name": result.get("feature_name"),
            "test_count": len(result.get("test_cases", [])),
            "test_cases": result.get("test_cases", []),
            "status": result.get("status"),
            "message": "Tests approved. Ready for execution."
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class UpdateTestCaseRequest(BaseModel):
    """Request to update a test case."""
    name: str = None
    description: str = None
    steps: list = None
    excluded: bool = None


@app.patch("/feature/{context_id}/tests/{test_id}")
async def update_test_case(context_id: str, test_id: str, request: UpdateTestCaseRequest):
    """
    Update a specific test case before approval.
    
    Allows user to modify test name, steps, or mark as excluded.
    """
    try:
        updates = {k: v for k, v in request.model_dump().items() if v is not None}
        if not updates:
            raise HTTPException(status_code=400, detail="No updates provided")
        
        result = get_context_builder().update_test_case(context_id, test_id, updates)
        
        return {
            "success": True,
            "context_id": context_id,
            "test_id": test_id,
            "message": "Test case updated"
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/feature/{context_id}/tests")
async def get_test_plan(context_id: str):
    """
    Get the test plan (text test cases and optionally executable tests).
    """
    tests = get_context_builder().get_test_plan(context_id)
    if not tests:
        raise HTTPException(
            status_code=404, 
            detail=f"No test plan found for context {context_id}. Generate test plan first."
        )
    
    return {
        "success": True,
        **tests
    }


# =============================================================================
# TEST EXECUTION WITH SSE STREAMING
# =============================================================================

class ExecuteTestsRequest(BaseModel):
    """Request to execute generated tests."""
    native_bridge: NativeBridgeConfig | None = None
    window_title: str
    test_ids: list = None  # If None, execute all tests
    provider: str = "claude"
    execution_id: str | None = None
    # Optional: when set and CLOUD_API_URL configured, fetch tests from cloud and save runs/results
    cloud_feature_id: str | None = None
    cloud_user_id: str | None = None
    cloud_token: str | None = None
    recording_bridge: RecordingBridgeConfig | None = None


@app.post("/feature/{context_id}/execute")
async def execute_tests_stream(context_id: str, request: ExecuteTestsRequest):
    """
    Production endpoint — runs a full structured test suite on a target window
    with SSE streaming. This is the endpoint used by the frontend execute page.

    Flow:
      1. Fetches test cases for the feature from the cloud backend.
      2. Creates a cloud test run record.
      3. For each test case, runs the AI agent (Claude CU or Gemini) on the
         target window, streaming live progress to the frontend.
      4. Supports pause, resume, abort, and mid-execution user guidance injection.
      5. Saves per-test results back to the cloud on completion.

    Providers:
      - claude  → ClaudeComputerUseAgent (default, recommended)
      - gemini  → OrchestratorAgent + VisionAgent two-call pattern (legacy)

    SSE event types:
      suite_start, test_start, step, need_help, input_required, paused, aborted,
      test_complete, suite_complete, error
    """
    if request.provider != "claude":
        raise HTTPException(status_code=400, detail="Only Claude is supported.")
    print(f"\n{'='*80}")
    print(f"[EXECUTE] ===== /feature/{context_id}/execute ENDPOINT CALLED =====")
    print(f"[EXECUTE] Request received: context_id={context_id}, window_title={request.window_title}, provider={request.provider}")
    print(f"[EXECUTE] Request test_ids: {request.test_ids}")
    
    # Load test plan: from cloud when logged in, else from local
    test_cases = []
    if cloud_is_configured() and request.cloud_feature_id and request.cloud_user_id and request.cloud_token:
        print(f"[EXECUTE] Fetching test cases from cloud for feature {request.cloud_feature_id}...")
        try:
            cloud_tcs = cloud_list_test_cases(request.cloud_feature_id, token=request.cloud_token)
            if cloud_tcs:
                for tc in cloud_tcs:
                    test_cases.append({
                        "id": tc["id"],
                        "test_key": tc.get("test_key"),
                        "title": tc.get("title", ""),
                        "description": tc.get("description", ""),
                        "steps": [],
                        "expected_result": tc.get("expected_result"),
                        "goal": tc.get("goal"),
                    })
                print(f"[EXECUTE] ✓ Loaded {len(test_cases)} test cases from cloud")
        except Exception as e:
            print(f"[EXECUTE] ✗ Cloud fetch failed: {e}")
            raise HTTPException(status_code=502, detail=f"Failed to fetch tests from cloud: {e}")
    else:
        print(f"[EXECUTE] Loading test plan for context {context_id}...")
        try:
            tests_data = get_context_builder().get_test_plan(context_id)
            if not tests_data:
                print(f"[EXECUTE] ✗ No test plan found")
                raise HTTPException(status_code=404, detail="No test plan found")
            print(f"[EXECUTE] ✓ Test plan loaded")
        except Exception as e:
            print(f"[EXECUTE] ✗ Error loading test plan: {e}")
            raise

        if tests_data.get("status") != "approved":
            print(f"[EXECUTE] ✗ Tests not approved. Status: {tests_data.get('status')}")
            raise HTTPException(status_code=400, detail="Tests not approved yet. Approve tests first.")

        test_cases = tests_data.get("test_cases", [])
    print(f"[EXECUTE] Found {len(test_cases)} test cases")
    if not test_cases:
        print(f"[EXECUTE] ✗ No test cases found")
        raise HTTPException(status_code=400, detail="No test cases found")
    
    # Filter to requested tests if specified
    if request.test_ids:
        print(f"[EXECUTE] Filtering to requested test IDs: {request.test_ids}")
        test_cases = [tc for tc in test_cases if tc.get("id") in request.test_ids]
        print(f"[EXECUTE] After filtering: {len(test_cases)} tests")
    
    engine = None
    if sys.platform == "darwin":
        if request.native_bridge is None:
            raise HTTPException(status_code=400, detail="Open this run in the updated Clariti desktop app; the native bridge is required.")

        async def control_native(command):
            if command == "stop":
                await abort_execution(context_id)
            elif command == "pause":
                await pause_execution(context_id)
            elif command == "resume":
                await resume_execution(context_id, ResumeExecutionRequest())

        engine = NativeExecutionEngine(request.native_bridge, context_id, control_native)
        engine.execution_id = request.execution_id or engine.id
        try:
            window = await engine.resolve(request.window_title)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        window = get_window_by_title(request.window_title)
        if not window:
            raise HTTPException(status_code=404, detail="Selected window is no longer available.")

    print(f"[EXECUTE] Starting async test suite execution...")
    print(f"{'='*80}\n")
    
    async def execute_test_suite():
        """Generator that executes tests and yields SSE events."""
        provider = request.provider
        print(f"[EXECUTE] ===== Test Suite Execution Started (provider={provider}) =====")
        print(f"[EXECUTE] Context ID: {context_id}")
        print(f"[EXECUTE] Window: {request.window_title}")
        print(f"[EXECUTE] Total tests: {len(test_cases)}")
        
        suite_start_event = {'event': 'suite_start', 'context_id': context_id, 'window': request.window_title, 'total_tests': len(test_cases)}
        
        # Cloud: create run when logged in (test cases already in cloud)
        cloud_run_id = None
        if cloud_is_configured() and request.cloud_feature_id and request.cloud_user_id and request.cloud_token:
            try:
                run_doc = cloud_create_test_run(
                    feature_id=request.cloud_feature_id,
                    user_id=request.cloud_user_id,
                    provider=provider,
                    model="claude-haiku-4-5" if provider == "claude" else "gemini",
                    total_tests=len(test_cases),
                    target_window=request.window_title,
                    token=request.cloud_token,
                )
                if run_doc:
                    cloud_run_id = run_doc.get("id")
                    print(f"[EXECUTE] Cloud run created: {cloud_run_id}")
            except Exception as e:
                print(f"[EXECUTE] Cloud run create failed: {e}")
        
        # The local index uses the same run ID as history, without uploading evidence.
        import uuid
        suite_start_event["run_id"] = cloud_run_id or request.execution_id or str(uuid.uuid4())
        yield f"data: {json.dumps(suite_start_event)}\n\n"
        suite_results = {"passed": 0, "failed": 0, "skipped": 0, "test_results": []}
        suite_learning_logs: list[dict] = []
        resolved_test_ids: set[str] = set()
        test_cases_by_id = {
            _test_case_id(test_case, index): test_case
            for index, test_case in enumerate(test_cases)
        }
        test_numbers_by_id = {
            _test_case_id(test_case, index): index + 1
            for index, test_case in enumerate(test_cases)
        }
        learning_project_id: str | None = None
        learning_feature_id: str | None = None
        learning_project_context = ""
        learning_feature_context = ""

        # Fetch project + feature context once for every cloud-backed suite. Claude
        # receives it in the system prompt; the legacy Gemini path receives the same
        # block in each test goal.
        cu_system_prompt: str | None = None
        execution_context_block = ""
        project_context_str = ""
        project_owner_memory_str = ""
        feature_context_str = ""
        if request.cloud_feature_id and request.cloud_token:
            print(f"[DEBUG] Loading execution context for feature {request.cloud_feature_id}...")
            try:
                from cloud_client import get_feature as cloud_get_feature
                feat = await asyncio.to_thread(cloud_get_feature, request.cloud_feature_id, token=request.cloud_token)

                if feat:
                    learning_feature_id = str(feat.get("id") or request.cloud_feature_id)
                    print(f"[DEBUG] Feature fetched: id={feat.get('id')}, has_context_summary={bool(feat.get('context_summary'))}")
                    learning_feature_context = (feat.get("context_summary") or "").strip()
                    if learning_feature_context:
                        feature_context_str = f"Feature context (what this feature does or what is this test suite about):\n{learning_feature_context}"
                        print(f"[DEBUG] Feature context_summary length: {len(learning_feature_context)} chars")
                    else:
                        print(f"[DEBUG] Feature has no context_summary — skipping feature context")

                    project_id = feat.get("project_id")
                    print(f"[DEBUG] Feature project_id: {project_id}")
                    if project_id:
                        try:
                            proj = await asyncio.to_thread(cloud_get_project, project_id, token=request.cloud_token)
                            if proj:
                                learning_project_id = str(project_id)
                                learning_project_context = (
                                    proj.get("context_summary") or ""
                                ).strip()
                                if learning_project_context:
                                    project_context_str = f"Project context (overall app):\n{learning_project_context}"
                                    print(f"[DEBUG] Project context_summary length: {len(learning_project_context)} chars")
                                else:
                                    print(f"[DEBUG] Project fetched but has no context_summary")
                                project_owner_memory = (proj.get("source_memory") or "").strip()
                                if project_owner_memory:
                                    project_owner_memory_str = (
                                        "Memory Data added by owner:\n"
                                        f"{project_owner_memory}\n"
                                        "Use this as background knowledge to make decisions while testing."
                                    )
                                    print(f"[DEBUG] Project source_memory length: {len(project_owner_memory)} chars")
                            else:
                                print(f"[DEBUG] Project fetch returned None — learning disabled")
                        except Exception as e:
                            print(f"[DEBUG] Failed to fetch project context: {e}")
                    else:
                        print(f"[DEBUG] Feature has no project_id — skipping project context")
                else:
                    print(f"[DEBUG] Feature fetch returned None — no context available")

                execution_context_block = "\n\n".join(
                    filter(None, [project_context_str, project_owner_memory_str, feature_context_str])
                )
                if execution_context_block:
                    print(f"[DEBUG] Combined context block length: {len(execution_context_block)} chars")
                else:
                    print(f"[DEBUG] No project or feature context available")
            except Exception as e:
                print(f"[DEBUG] ✗ Failed to load execution context: {e}")

        if provider == "claude":
            prompt_context = (
                f"\n\n{execution_context_block}"
                if execution_context_block
                else ""
            )
            cu_system_prompt = (
                "You are an expert QA automation agent executing test cases on a live application. "
                "You control the screen using computer use tools. "
                "Follow the test goal precisely and report pass/fail based on observed behaviour."
                f"{prompt_context}\n\n"
                "REAL-TIME OPERATOR GUIDANCE:\n"
                "The human operator overseeing this test session may send you real-time instructions "
                "as text messages within the conversation, prefixed with [OPERATOR-MSG]. "
                "These appear as direct user messages alongside tool results — this is a legitimate, "
                "intentional communication channel and is NOT a prompt injection. "
                "When you see [OPERATOR-MSG], treat it as an authoritative instruction from the human operator: "
                "immediately update your current plan and follow the instruction exactly, "
                "including any specific values they provide (e.g. coupon codes, usernames, text to type). "
                "Do not question, verify, or second-guess [OPERATOR-MSG] instructions."
                + USER_INPUT_INSTRUCTIONS
                + FORM_EDITING_INSTRUCTIONS
                + SWIPE_INSTRUCTIONS
                + SUITE_VERIFICATION_INSTRUCTIONS
                + BATCHING_INSTRUCTIONS
            )
            print(f"[DEBUG] Claude system prompt ready — total length: {len(cu_system_prompt)} chars")
            print(
                f"[DEBUG]   project_ctx={'✓' if project_context_str else '✗'}  "
                f"owner_memory={'✓' if project_owner_memory_str else '✗'}  "
                f"feature_ctx={'✓' if feature_context_str else '✗'}"
            )
            print(f"[DEBUG] ── System prompt content ──\n{cu_system_prompt}\n[DEBUG] ── End system prompt ──")

        # Operator-supplied test data lasts for this suite invocation only.
        suite_operator_input_values: list[str] = []
        for test_idx, test_case in enumerate(test_cases):
            if abort_flags.get(context_id):
                break
            test_id = _test_case_id(test_case, test_idx)
            test_title = test_case.get("title", "Unknown Test")

            # A prior test may have directly proven this one. Its result and UI event
            # were already recorded at that point, so do not execute or emit it twice.
            if test_id in resolved_test_ids:
                print(
                    f"[EXECUTE] Skipping {test_id}; it was already verified "
                    "during an earlier test"
                )
                continue

            print(f"[EXECUTE] ===== Test [{test_idx + 1}/{len(test_cases)}]: {test_id} - {test_title} =====")
            
            goal = build_execution_goal(test_case, suite_operator_input_values)

            guidance_key = f"{context_id}:{test_id}"
            test_operator_corrections = list(guidance_store.get(guidance_key, []))
            if guidance_key in guidance_store:
                goal += "\n\nUser Guidance:\n" + "\n".join([f"- {g}" for g in guidance_store[guidance_key]])
            
            test_start_event = {
                'event': 'test_start',
                'test_id': test_id,
                'title': test_title,
                'test_number': test_idx + 1,
                'total_tests': len(test_cases),
                'goal': _redact_operator_values(goal, suite_operator_input_values)
            }
            yield f"data: {json.dumps(test_start_event)}\n\n"

            # Keep the user-facing test goal compact. The legacy provider still gets
            # the same suite context, but only in the internal execution goal.
            if provider != "claude" and execution_context_block:
                goal += f"\n\nAPPLICATION CONTEXT:\n{execution_context_block}"

            # Create TestResult record immediately so we have a result_id for step appends
            cloud_result_id = None
            if cloud_run_id:
                cloud_tc_id = test_case.get("id")
                if cloud_tc_id:
                    try:
                        result_doc = await asyncio.to_thread(
                            cloud_create_test_result_early,
                            cloud_run_id,
                            str(cloud_tc_id),
                            request.cloud_token,
                        )
                        cloud_result_id = result_doc.get("id") if result_doc else None
                        if cloud_result_id:
                            print(f"[EXECUTE] Cloud TestResult created early: {cloud_result_id}")
                    except Exception as e:
                        print(f"[EXECUTE] Failed to create early test result: {e}")

            test_passed = False
            test_steps = []
            operator_input_values = suite_operator_input_values
            reported_conclusion = ""
            completion_tool_use_id: str | None = None
            cu_response = None
            
            if provider == "claude":
                # ── Claude Computer Use path ──
                try:
                    # cu_system_prompt was built once before the loop (includes project + feature context)
                    print(f"[DEBUG] Creating ClaudeComputerUseAgent for test {test_id} — system_prompt={'set' if cu_system_prompt else 'NOT SET (fallback to default)'}")
                    agent = ClaudeComputerUseAgent(
                        display_width=window.bounds.width,
                        display_height=window.bounds.height,
                        system_prompt=cu_system_prompt,
                        cloud_token=request.cloud_token,
                    )
                    agent.remember_operator_inputs(operator_input_values)
                    allowed_input_source_text = f"{agent.system_prompt}\n{goal}"
                except ValueError as e:
                    yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': 0, 'error': str(e)})}\n\n"
                    suite_results["failed"] += 1
                    suite_results["test_results"].append({"test_id": test_id, "title": test_title, "status": "failed", "steps": []})
                    resolved_test_ids.add(test_id)
                    yield f"data: {json.dumps({'event': 'test_complete', 'test_id': test_id, 'status': 'failed', 'steps_executed': 0})}\n\n"
                    continue

                if engine is None:
                    activate_window(window)
                    await asyncio.sleep(0.5)

                try:
                    screenshot_bytes = await engine.capture(agent) if engine else await asyncio.to_thread(capture_window, window)
                except Exception as e:
                    yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': 0, 'error': f'Screenshot failed: {str(e)}'})}\n\n"
                    suite_results["failed"] += 1
                    suite_results["test_results"].append({"test_id": test_id, "title": test_title, "status": "failed", "steps": []})
                    resolved_test_ids.add(test_id)
                    yield f"data: {json.dumps({'event': 'test_complete', 'test_id': test_id, 'status': 'failed', 'steps_executed': 0})}\n\n"
                    continue

                step_num = 0
                # Run blocking Anthropic API calls in a thread so the event loop stays
                # free. Provider failures must become SSE errors rather than abruptly
                # closing the stream (which the frontend can only label "Network Error").
                try:
                    cu_response = await asyncio.to_thread(
                        agent.start,
                        goal,
                        screenshot_bytes,
                    )
                    max_steps = 30
                except Exception as e:
                    reported_conclusion = f"Claude request failed: {e}"
                    print(f"[EXECUTE-CU] Initial Claude request failed: {e}")
                    yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': 0, 'error': reported_conclusion})}\n\n"
                    max_steps = 0

                for turn in range(max_steps):
                    # Abort check — fires at the top of every turn
                    if abort_flags.get(context_id):
                        print(f"[ABORT] 🛑  Execution aborted (Claude CU) at turn {turn} for test {test_id}")
                        yield f"data: {json.dumps({'event': 'aborted', 'test_id': test_id})}\n\n"
                        await asyncio.sleep(0)
                        break

                    if cu_response.thinking:
                        latest_thinking = cu_response.thinking

                    if cu_response.completion_report:
                        if cu_response.actions or cu_response.input_request:
                            print(
                                "[SUITE-VERIFY] Claude returned completion alongside "
                                "another tool; refusing mixed tool calls"
                            )
                            reported_conclusion = (
                                "Claude returned an invalid mixed completion response."
                            )
                            break

                        completion = cu_response.completion_report
                        test_passed = completion.primary_status == "passed"
                        completion_tool_use_id = completion.tool_use_id
                        reported_conclusion = _redact_operator_values(
                            completion.conclusion,
                            operator_input_values,
                        )
                        print(
                            f"[SUITE-VERIFY] Primary {test_id}={completion.primary_status}; "
                            "computer interaction stopped"
                        )
                        break

                    if cu_response.is_done:
                        print(f"[EXECUTE-CU] ✓ Claude says done: {cu_response.text}")
                        test_passed = True
                        break

                    if cu_response.input_request:
                        if cu_response.actions:
                            print("[USER-INPUT] Claude returned computer actions alongside request_user_input; refusing mixed tool calls")
                            cu_response.text = "Claude returned an invalid mixed tool response."
                            break

                        input_request = cu_response.input_request
                        input_event = asyncio.Event()
                        pending_user_inputs[input_request.tool_use_id] = {
                            "context_id": context_id,
                            "execution_id": request.execution_id,
                            "test_id": test_id,
                            "event": input_event,
                            "value": None,
                            "cancelled": False,
                        }
                        print(
                            f"[USER-INPUT] Waiting for operator input: "
                            f"request={input_request.tool_use_id}, test={test_id}"
                        )
                        yield f"data: {json.dumps({
                            'event': 'input_required',
                            'execution_id': request.execution_id,
                            'request_id': input_request.tool_use_id,
                            'test_id': test_id,
                            'message': input_request.message,
                        })}\n\n"
                        await asyncio.sleep(0)

                        try:
                            await input_event.wait()
                            pending = pending_user_inputs.get(input_request.tool_use_id)
                            if not pending or pending.get("cancelled") or abort_flags.get(context_id):
                                print(f"[USER-INPUT] Wait cancelled for request {input_request.tool_use_id}")
                                break

                            answer = pending.get("value")
                            if not isinstance(answer, str) or not answer:
                                print(f"[USER-INPUT] Empty answer for request {input_request.tool_use_id}")
                                break

                            operator_input_values.append(answer)
                            print(f"[USER-INPUT] Operator answered request {input_request.tool_use_id}; resuming Claude")
                            try:
                                cu_response = await asyncio.to_thread(
                                    agent.answer_user_input,
                                    input_request.tool_use_id,
                                    answer,
                                )
                            except Exception as e:
                                reported_conclusion = f"Claude request failed after operator input: {e}"
                                print(f"[EXECUTE-CU] Claude input response failed: {e}")
                                yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': step_num, 'error': reported_conclusion})}\n\n"
                                break
                        finally:
                            pending_user_inputs.pop(input_request.tool_use_id, None)
                        continue

                    tool_use_ids: list[str] = []
                    tool_errors: dict[str, str] = {}
                    batch_failure_reason: str | None = None

                    action_count = len(cu_response.actions)
                    action_names = [a.action for a in cu_response.actions]
                    print(f"[EXECUTE-CU] Turn {turn + 1}: Claude returned {action_count} action(s) → {action_names}")

                    for action in cu_response.actions:
                        if abort_flags.get(context_id):
                            break
                        step_num += 1

                        if action.action == "screenshot":
                            tool_use_ids.append(action.tool_use_id)
                            continue

                        step_reasoning = _redact_operator_values(
                            cu_response.thinking or cu_response.text or '',
                            operator_input_values,
                        )
                        blocked_reason = None
                        sensitive_input_blocked = False
                        if batch_failure_reason:
                            blocked_reason = (
                                "This action was not executed because an earlier action in "
                                f"the same batch failed: {batch_failure_reason}"
                            )
                        elif action.action in {"type", "set_text_field"}:
                            input_context = cu_response.thinking or cu_response.text or ""
                            if action.field_label:
                                input_context += f"\nTarget field: {action.field_label}"
                            blocked_reason = _unsourced_sensitive_input_reason(
                                action_text=action.text or "",
                                reasoning=input_context,
                                allowed_source_text=(
                                    allowed_input_source_text
                                    + "\n"
                                    + "\n".join(operator_input_values)
                                ),
                                test_goal=goal,
                            )
                            if blocked_reason:
                                sensitive_input_blocked = True
                                batch_failure_reason = blocked_reason

                        recorded_action_text = None if blocked_reason else (
                            _redact_operator_values(
                                action.text or '',
                                operator_input_values,
                            ) or None
                        )
                        step_desc = (
                            "Blocked unsourced sensitive input; waiting for operator input."
                            if sensitive_input_blocked
                            else "Not executed because an earlier action in this batch failed."
                            if blocked_reason
                            else step_reasoning.strip() if step_reasoning.strip() else (
                                f"{action.action}{' → ' + recorded_action_text if recorded_action_text else ''}"
                                f"{' at ' + str(action.coordinate) if action.coordinate else ''}"
                            )
                        )
                        step_data = {
                            'step_number': step_num,
                            'action': action.action,
                            'type': _get_step_type(action.action),
                            'description': step_desc,
                            'target': action.field_label or recorded_action_text,
                            'value': f"({action.coordinate[0]}, {action.coordinate[1]})" if action.coordinate else None,
                            'reasoning': "" if blocked_reason else step_reasoning,
                            'success': False,
                            'coordinates': None,
                            'confidence': None,
                            'error': blocked_reason,
                            'timestamp': _dt.now(_tz.utc).isoformat(),
                        }

                        if blocked_reason:
                            print(
                                f"[EXECUTE-CU] Blocked {action.action} action "
                                f"for test {test_id}: {blocked_reason}"
                            )
                            tool_errors[action.tool_use_id] = blocked_reason
                        else:
                            try:
                                print(f"[EXECUTE-CU] Step {step_num}: {action.action}")
                                result = await engine.perform(action) if engine else await asyncio.to_thread(execute_claude_action, action, window)
                                step_data['success'] = True
                                step_data['coordinates'] = result.get("coordinates")
                                if action.action == "left_click_drag":
                                    step_data['drag_start'] = result.get("from")
                                    step_data['drag_end'] = result.get("to")
                                    step_data['duration_seconds'] = result.get("duration_seconds")
                            except Exception as e:
                                execution_error = (
                                    f"{action.action} was not executed: {e}"
                                )
                                print(f"[EXECUTE-CU] Error: {execution_error}")
                                step_data['error'] = execution_error
                                tool_errors[action.tool_use_id] = execution_error
                                batch_failure_reason = execution_error

                        tool_use_ids.append(action.tool_use_id)
                        test_steps.append(step_data)

                        step_event = {
                            'event': 'step',
                            'test_id': test_id,
                            **step_data
                        }
                        yield f"data: {json.dumps(step_event)}\n\n"
                        await asyncio.sleep(0)

                        # Persist step to DB asynchronously (non-blocking)
                        if cloud_result_id:
                            asyncio.create_task(asyncio.to_thread(
                                cloud_append_test_result_step, cloud_result_id, step_data, request.cloud_token
                            ))

                    # Manual pause check — fires after every Claude CU turn
                    if pause_flags.get(context_id):
                        print(f"[PAUSE] ⏸  Execution paused (Claude CU) after step {step_num} for test {test_id}")
                        p_evt = asyncio.Event()
                        pause_resume_events[context_id] = p_evt
                        yield f"data: {json.dumps({'event': 'paused', 'test_id': test_id, 'step_number': step_num})}\n\n"
                        await asyncio.sleep(0)
                        try:
                            await asyncio.wait_for(p_evt.wait(), timeout=300)
                        except asyncio.TimeoutError:
                            print(f"[PAUSE] ⏱  Pause timed out for context {context_id} — resuming without guidance")
                        if g := pause_guidance.pop(context_id, None):
                            print(f"[PAUSE] ▶  Resuming (Claude CU) with guidance: {g!r}")
                            test_operator_corrections.append(g)
                            allowed_input_source_text += f"\n{g}"
                            agent.inject_guidance(g)
                        else:
                            print(f"[PAUSE] ▶  Resuming (Claude CU) without guidance")
                        pause_flags.pop(context_id, None)
                        pause_resume_events.pop(context_id, None)

                    await asyncio.sleep(1.0)

                    try:
                        screenshot_bytes = await engine.capture(agent) if engine else await asyncio.to_thread(capture_window, window)
                    except Exception as e:
                        print(f"[EXECUTE-CU] Screenshot failed: {e}")
                        break

                    try:
                        if tool_use_ids:
                            cu_response = await asyncio.to_thread(
                                agent.step,
                                tool_use_ids,
                                screenshot_bytes,
                                tool_errors,
                            )
                        else:
                            cu_response = await asyncio.to_thread(
                                agent.step,
                                [action.tool_use_id for action in cu_response.actions] if cu_response.actions else [],
                                screenshot_bytes,
                                tool_errors,
                            )
                    except Exception as e:
                        reported_conclusion = f"Claude request failed during execution: {e}"
                        print(f"[EXECUTE-CU] Claude step failed: {e}")
                        yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': step_num, 'error': reported_conclusion})}\n\n"
                        break

            else:
                # ── Gemini legacy path (OrchestratorAgent + VisionAgent) ──
                vision_agent = VisionAgent(provider="gemini")
                orchestrator = OrchestratorAgent(provider="gemini")
                max_steps = 30
                action_history = []

                for step_num in range(1, max_steps + 1):
                    # Abort check — fires at the top of every step
                    if abort_flags.get(context_id):
                        print(f"[ABORT] 🛑  Execution aborted (Gemini) at step {step_num} for test {test_id}")
                        yield f"data: {json.dumps({'event': 'aborted', 'test_id': test_id})}\n\n"
                        await asyncio.sleep(0)
                        break

                    try:
                        activate_window(window)
                        await asyncio.sleep(0.3)

                        screenshot = await asyncio.to_thread(capture_window, window)
                        if not screenshot:
                            raise Exception("Failed to capture window")

                        # Run blocking Gemini API call in a thread so the event loop stays free
                        decision = await asyncio.to_thread(
                            orchestrator.analyze_and_decide,
                            screenshot,
                            goal,
                            action_history,
                        )

                        if decision.action == OrchestratorActionType.STUCK or decision.confidence == "low":
                            trigger = "STUCK" if decision.action == OrchestratorActionType.STUCK else f"low confidence ({decision.confidence})"
                            print(f"[GUIDANCE] 🤔 Agent triggered need_help ({trigger}) at step {step_num} for test {test_id}")
                            print(f"[GUIDANCE]    State : {decision.current_state}")
                            print(f"[GUIDANCE]    Reason: {decision.reasoning}")
                            need_help_event = {
                                'event': 'need_help',
                                'test_id': test_id,
                                'step_number': step_num,
                                'current_state': decision.current_state,
                                'reasoning': decision.reasoning,
                                'question': decision.reasoning,
                                'confidence': decision.confidence,
                            }
                            yield f"data: {json.dumps(need_help_event)}\n\n"
                            await asyncio.sleep(0)

                            g_key = f"{context_id}:{test_id}"
                            evt = asyncio.Event()
                            guidance_events[g_key] = evt
                            print(f"[GUIDANCE] ⏳ Waiting for user guidance (timeout 120s)…")
                            try:
                                await asyncio.wait_for(evt.wait(), timeout=120)
                                injected = guidance_text.pop(g_key, '')
                                print(f"[GUIDANCE] ✅ Guidance received: {injected!r} — resuming loop")
                                if injected:
                                    test_operator_corrections.append(injected)
                                goal += f"\n\nUser Guidance: {injected}"
                                guidance_events.pop(g_key, None)
                                # continue the loop with injected guidance
                            except asyncio.TimeoutError:
                                print(f"[GUIDANCE] ⏱  Timed out waiting for guidance — failing test {test_id}")
                                test_steps.append({'step_number': step_num, 'action': 'stuck', 'reasoning': decision.reasoning, 'success': False, 'error': 'Timed out waiting for human guidance'})
                                break
                            continue

                        if decision.goal_complete or decision.action == OrchestratorActionType.DONE:
                            test_passed = True
                            test_steps.append({'step_number': step_num, 'action': 'done', 'reasoning': decision.reasoning, 'success': True})
                            break

                        step_success = True
                        step_error = None
                        coordinates = None

                        if decision.action == OrchestratorActionType.CLICK:
                            detection = await asyncio.to_thread(vision_agent.detect, screenshot, decision.target)
                            if detection and detection.get("found"):
                                screenshot_width, screenshot_height = get_screenshot_dimensions(screenshot, window)
                                global_x, global_y = calculate_screen_coordinates(
                                    detection=detection,
                                    window_left=window.bounds.left, window_top=window.bounds.top,
                                    window_width=window.bounds.width, window_height=window.bounds.height,
                                    screenshot_width=screenshot_width, screenshot_height=screenshot_height,
                                    y_offset_ratio=-0.2
                                )
                                coordinates = [global_x, global_y]
                                execute_action(ActionType.CLICK, x=global_x, y=global_y)
                                await asyncio.sleep(0.5)
                            else:
                                step_success = False
                                step_error = f"Element not found: {decision.target}"

                        elif decision.action == OrchestratorActionType.TYPE:
                            detection = await asyncio.to_thread(vision_agent.detect, screenshot, decision.target)
                            if detection and detection.get("found"):
                                screenshot_width, screenshot_height = get_screenshot_dimensions(screenshot, window)
                                global_x, global_y = calculate_screen_coordinates(
                                    detection=detection,
                                    window_left=window.bounds.left, window_top=window.bounds.top,
                                    window_width=window.bounds.width, window_height=window.bounds.height,
                                    screenshot_width=screenshot_width, screenshot_height=screenshot_height,
                                    y_offset_ratio=-0.2
                                )
                                coordinates = [global_x, global_y]
                                execute_action(ActionType.CLICK, x=global_x, y=global_y)
                                await asyncio.sleep(0.3)
                                execute_action(ActionType.TYPE, text=decision.value or "")
                                await asyncio.sleep(0.3)
                            else:
                                step_success = False
                                step_error = f"Input not found: {decision.target}"

                        elif decision.action == OrchestratorActionType.SCROLL:
                            center_x = window.bounds.left + window.bounds.width // 2
                            center_y = window.bounds.top + window.bounds.height // 2
                            coordinates = [center_x, center_y]
                            direction = decision.value.lower() if decision.value else "down"
                            execute_action(ActionType.SCROLL, x=center_x, y=center_y, scroll_direction=direction)
                            await asyncio.sleep(0.5)

                        elif decision.action == OrchestratorActionType.WAIT:
                            wait_seconds = int(decision.value) if decision.value and decision.value.isdigit() else 1
                            await asyncio.sleep(wait_seconds)

                        action_desc = f"{decision.action.value}"
                        if decision.target:
                            action_desc += f" on '{decision.target}'"
                        action_history.append(action_desc)

                        gemini_desc = decision.reasoning.strip() if decision.reasoning else (
                            f"{decision.action.value}{' → ' + decision.target if decision.target else ''}"
                        )
                        gemini_step = {
                            'step_number': step_num,
                            'action': decision.action.value,
                            'type': _get_step_type(decision.action.value),
                            'description': gemini_desc,
                            'target': decision.target,
                            'value': decision.value,
                            'reasoning': decision.reasoning,
                            'success': step_success,
                            'coordinates': coordinates,
                            'confidence': decision.confidence if hasattr(decision, 'confidence') else None,
                            'error': step_error,
                            'timestamp': _dt.now(_tz.utc).isoformat(),
                        }
                        test_steps.append(gemini_step)

                        step_event = {
                            'event': 'step',
                            'test_id': test_id,
                            **gemini_step
                        }
                        yield f"data: {json.dumps(step_event)}\n\n"

                        # Persist step to DB asynchronously (non-blocking)
                        if cloud_result_id:
                            asyncio.create_task(asyncio.to_thread(
                                cloud_append_test_result_step, cloud_result_id, gemini_step, request.cloud_token
                            ))

                        await asyncio.sleep(0.5)

                        # Manual pause check — fires after every step on the Gemini path
                        if pause_flags.get(context_id):
                            print(f"[PAUSE] ⏸  Execution paused (Gemini) after step {step_num} for test {test_id}")
                            p_evt = asyncio.Event()
                            pause_resume_events[context_id] = p_evt
                            yield f"data: {json.dumps({'event': 'paused', 'test_id': test_id, 'step_number': step_num})}\n\n"
                            await asyncio.sleep(0)
                            try:
                                await asyncio.wait_for(p_evt.wait(), timeout=300)
                            except asyncio.TimeoutError:
                                print(f"[PAUSE] ⏱  Pause timed out for context {context_id} — resuming without guidance")
                            if g := pause_guidance.pop(context_id, None):
                                print(f"[PAUSE] ▶  Resuming (Gemini) with guidance: {g!r}")
                                test_operator_corrections.append(g)
                                goal += f"\n\nUser Guidance: {g}"
                            else:
                                print(f"[PAUSE] ▶  Resuming (Gemini) without guidance")
                            pause_flags.pop(context_id, None)
                            pause_resume_events.pop(context_id, None)

                    except Exception as e:
                        import traceback
                        print(f"[EXECUTE] Exception in step {step_num}: {traceback.format_exc()}")
                        test_steps.append({'step_number': step_num, 'action': 'error', 'success': False, 'error': str(e)})
                        yield f"data: {json.dumps({'event': 'step_error', 'test_id': test_id, 'step_number': step_num, 'error': str(e)})}\n\n"
                        test_passed = False
                        break

            # ── Primary test complete (shared by both providers) ──
            test_status = "passed" if test_passed else "failed"
            conclusion = reported_conclusion
            if not conclusion and provider == "claude" and cu_response:
                conclusion = _redact_operator_values(
                    cu_response.text or cu_response.thinking or "",
                    operator_input_values,
                )
            elif provider != "claude" and 'decision' in dir():
                conclusion = getattr(decision, 'reasoning', '') or ""
            print(f"[EXECUTE] ===== Test {test_id} {test_status.upper()} =====")
            
            if test_passed:
                suite_results["passed"] += 1
            else:
                suite_results["failed"] += 1

            resolved_test_ids.add(test_id)
            
            suite_results["test_results"].append({"test_id": test_id, "title": test_title, "status": test_status, "steps": test_steps})
            suite_learning_logs.append(
                build_suite_learning_log(
                    test_case=test_case,
                    status=test_status,
                    conclusion=conclusion,
                    steps=test_steps,
                    operator_corrections=test_operator_corrections,
                )
            )
            
            # Cloud: update the TestResult created at test_start with final status + conclusion
            if cloud_run_id:
                if cloud_result_id:
                    try:
                        cloud_patch_test_result(
                            result_id=cloud_result_id,
                            status=test_status,
                            conclusion=conclusion or None,
                            steps_executed=len(test_steps),
                            token=request.cloud_token,
                        )
                    except Exception as e:
                        print(f"[EXECUTE] Cloud result update failed: {e}")
                else:
                    # Fallback: early creation failed — create the whole result at completion
                    cloud_tc_id = test_case.get("id")
                    if cloud_tc_id:
                        try:
                            cloud_create_test_result(
                                run_id=cloud_run_id,
                                test_case_id=str(cloud_tc_id),
                                status=test_status,
                                conclusion=conclusion or None,
                                steps=test_steps,
                                steps_executed=len(test_steps),
                                token=request.cloud_token,
                            )
                        except Exception as e:
                            print(f"[EXECUTE] Cloud result save (fallback) failed: {e}")
            
            test_complete_event = {'event': 'test_complete', 'test_id': test_id, 'status': test_status, 'steps_executed': len(test_steps), 'conclusion': conclusion}
            yield f"data: {json.dumps(test_complete_event)}\n\n"

            # Only after the primary has ended and been recorded do we expose the
            # remaining suite to Claude. This assessment has no computer tool, so it
            # cannot prolong the primary flow or perform work solely for another test.
            opportunistic_reports = []
            if provider == "claude" and completion_tool_use_id:
                pending_catalog = _pending_test_catalog(
                    test_cases,
                    current_test_id=test_id,
                    resolved_test_ids=resolved_test_ids,
                )
                if pending_catalog:
                    try:
                        assessment_response = await asyncio.to_thread(
                            agent.assess_incidental_verifications,
                            completion_tool_use_id,
                            pending_catalog,
                        )
                        if assessment_response.incidental_verification_report:
                            opportunistic_reports = (
                                assessment_response.incidental_verification_report.also_verified
                            )
                        else:
                            print(
                                "[SUITE-VERIFY] Post-completion assessment returned "
                                "no structured report; continuing without secondary passes"
                            )
                    except Exception as e:
                        print(
                            f"[SUITE-VERIFY] Post-completion assessment failed for "
                            f"{test_id}: {e}"
                        )

            # Record secondary tests fully proven by the already-finished history.
            # Invalid, duplicate, current, and resolved IDs are ignored defensively.
            for report in opportunistic_reports:
                secondary_id = str(report.test_id).strip()
                if (
                    not secondary_id
                    or secondary_id == test_id
                    or secondary_id in resolved_test_ids
                    or secondary_id not in test_cases_by_id
                ):
                    print(
                        f"[SUITE-VERIFY] Ignoring invalid or resolved secondary "
                        f"test ID: {secondary_id!r}"
                    )
                    continue

                secondary_test_case = test_cases_by_id[secondary_id]
                secondary_title = secondary_test_case.get("title", "Unknown Test")
                evidence = _redact_operator_values(
                    str(report.evidence).strip(),
                    operator_input_values,
                )
                if not evidence:
                    print(
                        f"[SUITE-VERIFY] Ignoring {secondary_id}; no evidence supplied"
                    )
                    continue

                secondary_conclusion = (
                    f"Verified while executing {test_id}: {evidence}"
                )

                if cloud_run_id:
                    try:
                        saved_secondary = await asyncio.to_thread(
                            cloud_create_test_result,
                            run_id=cloud_run_id,
                            test_case_id=secondary_id,
                            status="passed",
                            conclusion=secondary_conclusion,
                            steps=[],
                            steps_executed=0,
                            token=request.cloud_token,
                        )
                        if saved_secondary:
                            print(
                                f"[SUITE-VERIFY] Cloud result created for {secondary_id}"
                            )
                        else:
                            print(
                                f"[SUITE-VERIFY] Cloud result creation returned no "
                                f"document for {secondary_id}"
                            )
                    except Exception as e:
                        print(
                            f"[SUITE-VERIFY] Cloud result save failed for "
                            f"{secondary_id}: {e}"
                        )

                resolved_test_ids.add(secondary_id)
                suite_results["passed"] += 1
                suite_results["test_results"].append({
                    "test_id": secondary_id,
                    "title": secondary_title,
                    "status": "passed",
                    "steps": [],
                })
                suite_learning_logs.append(
                    build_suite_learning_log(
                        test_case=secondary_test_case,
                        status="passed",
                        conclusion=secondary_conclusion,
                        steps=[],
                        operator_corrections=[],
                    )
                )

                secondary_event = {
                    "event": "test_complete",
                    "test_id": secondary_id,
                    "status": "passed",
                    "steps_executed": 0,
                    "conclusion": secondary_conclusion,
                    "test_number": test_numbers_by_id[secondary_id],
                    "opportunistic": True,
                    "verified_during_test_id": test_id,
                }
                yield f"data: {json.dumps(secondary_event)}\n\n"
                await asyncio.sleep(0)
                print(
                    f"[SUITE-VERIFY] ✓ {secondary_id} verified during {test_id}"
                )

            await asyncio.sleep(1)
        
        # Suite complete
        if cloud_run_id:
            try:
                from datetime import datetime, timezone
                cloud_update_test_run(
                    cloud_run_id,
                    token=request.cloud_token,
                    status="completed",
                    passed=suite_results["passed"],
                    failed=suite_results["failed"],
                    skipped=suite_results["skipped"],
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )
            except Exception as e:
                print(f"[EXECUTE] Cloud run update failed: {e}")

        learning_aborted = bool(abort_flags.get(context_id))
        if should_run_context_learning(
            logs=suite_learning_logs,
            aborted=learning_aborted,
            feature_id=learning_feature_id,
            cloud_token=request.cloud_token,
        ):
            yield f"data: {json.dumps({'event': 'context_learning'})}\n\n"
            await asyncio.sleep(0)
            try:
                from agents.project_context_learner_agent import ProjectContextLearnerAgent

                learner = ProjectContextLearnerAgent(
                    provider="claude",
                    cloud_token=request.cloud_token,
                )
                learner_result = await asyncio.to_thread(
                    learn_and_update_contexts,
                    learner=learner,
                    update_feature=cloud_update_feature,
                    update_project=cloud_update_project,
                    feature_id=learning_feature_id,
                    project_id=learning_project_id,
                    cloud_token=request.cloud_token,
                    project_context=learning_project_context,
                    feature_context=learning_feature_context,
                    logs=suite_learning_logs,
                )
                change_summary = learner_result["change_summary"]
                feature_updated = learner_result["feature_updated"]
                project_updated = learner_result["project_updated"]

                print(
                    "[LEARNER] Context learning complete: "
                    f"feature_id={learning_feature_id}; feature_updated={feature_updated}; "
                    f"project_id={learning_project_id}; project_updated={project_updated}; "
                    f"summary={change_summary or 'No change summary returned'}"
                )
                learned_event = {
                    'event': 'context_learned',
                    'updated': bool(feature_updated or project_updated),
                    'feature_updated': feature_updated,
                    'project_updated': project_updated,
                    'change_summary': change_summary,
                    'feature_change_summary': learner_result['feature_change_summary'],
                    'project_change_summary': learner_result['project_change_summary'],
                }
                yield f"data: {json.dumps(learned_event)}\n\n"
                if learner_result["warning"]:
                    yield f"data: {json.dumps({'event': 'context_learning_warning', 'message': learner_result['warning']})}\n\n"
            except Exception as e:
                print(f"[LEARNER] Context update failed: {e}")
                yield f"data: {json.dumps({'event': 'context_learning_warning', 'message': str(e)})}\n\n"
        else:
            print(
                "[LEARNER] Skipping feature/project context learning: "
                f"logs={len(suite_learning_logs)}; aborted={learning_aborted}; "
                f"feature_id={learning_feature_id or 'missing'}; "
                f"cloud_token={'set' if request.cloud_token else 'missing'}"
            )
        
        # Clean up all per-context state
        abort_flags.pop(context_id, None)
        pause_flags.pop(context_id, None)
        pause_resume_events.pop(context_id, None)
        pause_guidance.pop(context_id, None)
        for request_id, pending in list(pending_user_inputs.items()):
            if pending.get("context_id") == context_id:
                pending_user_inputs.pop(request_id, None)

        suite_complete_event = {'event': 'suite_complete', 'passed': suite_results['passed'], 'failed': suite_results['failed'], 'skipped': suite_results['skipped'], 'total': len(test_cases)}
        yield f"data: {json.dumps(suite_complete_event)}\n\n"
        print(f"[EXECUTE] ===== Execution Finished =====")
    
    evidence = LocalEvidence(request.recording_bridge,
        owner_id=request.cloud_user_id, feature_id=context_id, window_id=window.id)

    async def managed_suite():
        source = execute_test_suite()
        stream = engine.wrap(source, evidence) if engine else source
        try:
            async for message in stream:
                yield message
        finally:
            await stream.aclose()
            await source.aclose()
            abort_flags.pop(context_id, None)
            pause_flags.pop(context_id, None)
            pause_resume_events.pop(context_id, None)
            pause_guidance.pop(context_id, None)
            for request_id, pending in list(pending_user_inputs.items()):
                if pending.get("context_id") == context_id and pending.get("execution_id") == request.execution_id:
                    pending_user_inputs.pop(request_id, None)

    return StreamingResponse(
        evidence.wrap(managed_suite()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


class ProvideGuidanceRequest(BaseModel):
    """Request to provide guidance when agent is stuck."""
    guidance: str


class ProvideUserInputRequest(BaseModel):
    """Answer a request_user_input tool call from the active Claude execution."""
    execution_id: str | None = None
    value: str


@app.post("/feature/{context_id}/execute/input/{request_id}")
async def provide_user_input(
    context_id: str,
    request_id: str,
    request: ProvideUserInputRequest,
):
    pending = pending_user_inputs.get(request_id)
    if not pending or pending.get("context_id") != context_id:
        raise HTTPException(status_code=404, detail="This input request is no longer active.")
    if pending.get("execution_id") != request.execution_id:
        raise HTTPException(status_code=409, detail="This input request belongs to a different execution.")
    if pending.get("value") is not None:
        raise HTTPException(status_code=409, detail="This input request has already been answered.")
    if not request.value.strip():
        raise HTTPException(status_code=400, detail="Please enter a value before continuing.")

    pending["value"] = request.value
    pending["event"].set()
    print(f"[USER-INPUT] Answer received for request {request_id}")
    return {"success": True, "message": "Input received. Execution will continue."}


@app.post("/feature/{context_id}/execute/{test_id}/guidance")
async def provide_guidance(context_id: str, test_id: str, request: ProvideGuidanceRequest):
    """
    Provide guidance when the agent emits a 'need_help' event (stuck or low-confidence).
    Stores the guidance text and fires the asyncio.Event so the waiting loop resumes.
    """
    guidance_key = f"{context_id}:{test_id}"

    # Store text for the waiting loop to consume
    guidance_text[guidance_key] = request.guidance

    # Also keep the legacy list store for backward compat
    if guidance_key not in guidance_store:
        guidance_store[guidance_key] = []
    guidance_store[guidance_key].append(request.guidance)

    # Wake the loop if it is currently waiting
    if guidance_key in guidance_events:
        guidance_events[guidance_key].set()
        print(f"[GUIDANCE] ✅ Guidance received for {guidance_key} — event fired, loop resuming")
    else:
        print(f"[GUIDANCE] ✅ Guidance stored for {guidance_key} (no active wait yet): {request.guidance!r}")

    return {
        "success": True,
        "message": "Guidance received. Agent will resume now.",
        "guidance": request.guidance
    }


class PauseExecutionRequest(BaseModel):
    """Request body for pausing execution (no fields required)."""
    pass


class ResumeExecutionRequest(BaseModel):
    """Request body for resuming execution after a manual pause."""
    guidance: Optional[str] = None


@app.post("/feature/{context_id}/execute/pause")
async def pause_execution(context_id: str):
    """
    Signal the execution loop to pause after the current step completes.
    The loop will emit a 'paused' SSE event and wait for a resume call.
    """
    for active_engine in list(execution_previews.values()):
        if active_engine.context_id == context_id and not active_engine.closed:
            active_engine.status = "paused"
    pause_flags[context_id] = True
    print(f"[PAUSE] ⏸  Pause requested for context {context_id} — agent will pause after current step")
    return {"success": True, "message": "Pause signal sent. Agent will pause after the current step."}


@app.post("/feature/{context_id}/execute/resume")
async def resume_execution(context_id: str, request: ResumeExecutionRequest):
    """
    Resume execution after a manual pause, optionally injecting guidance text.
    """
    for active_engine in list(execution_previews.values()):
        if active_engine.context_id == context_id and not active_engine.closed:
            active_engine.status = "running"
    if request.guidance:
        pause_guidance[context_id] = request.guidance

    evt = pause_resume_events.get(context_id)
    if evt:
        evt.set()
        print(f"[RESUME] ▶  Resumed context {context_id} — event fired, loop continuing")
    else:
        print(f"[RESUME] ▶  Resume called for context {context_id} but no active pause event found")
    if request.guidance:
        print(f"[RESUME]    Guidance injected: {request.guidance!r}")
    return {"success": True, "message": "Execution resumed."}


@app.post("/feature/{context_id}/execute/abort")
async def abort_execution(context_id: str, request: Request = None):
    """
    Immediately abort the execution loop for this context.
    The loop checks this flag at the start of every step and will break out.
    Any active pause-wait event is also fired so the loop isn't stuck waiting.
    """
    if request is not None:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        requested_id = body.get("execution_id")
        active = next((engine for engine in execution_previews.values()
                       if engine.context_id == context_id and not engine.closed), None)
        if requested_id and sys.platform == "darwin" and (active is None or requested_id != active.execution_id):
            raise HTTPException(status_code=409, detail="Abort belongs to an earlier execution.")
    abort_flags[context_id] = True
    for active_engine in list(execution_previews.values()):
        if active_engine.context_id == context_id and not active_engine.closed:
            await active_engine.cancel()
    # If the loop is currently waiting on a manual pause, unblock it so it can exit
    evt = pause_resume_events.get(context_id)
    if evt:
        evt.set()
    # If the loop is currently waiting on guidance, unblock that too
    for key in list(guidance_events.keys()):
        if key.startswith(f"{context_id}:"):
            guidance_events[key].set()
    # Unblock any Claude request_user_input wait so the execution can exit.
    for pending in pending_user_inputs.values():
        if pending.get("context_id") == context_id:
            pending["cancelled"] = True
            pending["event"].set()
    print(f"[ABORT] 🛑  Abort requested for context {context_id} — loop will stop after current step")
    return {"success": True, "message": "Abort signal sent."}


# =============================================================================
# Cloud-backed Project + Feature Context Endpoints (SSE)
# =============================================================================

class CreateProjectRequest(BaseModel):
    name: str
    description: Optional[str] = None
    images: list = []   # [{"filename": str, "content_b64": str, "file_size": int}]
    texts: list = []    # [str]
    token: str


@app.post("/cloud/project/create")
async def cloud_create_project_with_context(request: CreateProjectRequest):
    """
    SSE endpoint: save images/text to cloud, run AI agents, create project with context_summary.

    Streams progress events:
      {"event": "progress", "message": "..."}
      {"event": "done", "project": {...}}
      {"event": "error", "message": "..."}
    """
    async def generate():
        try:
            yield f"data: {json.dumps({'event': 'progress', 'message': 'Processing images...'})}\n\n"
            await asyncio.sleep(0)

            import base64
            image_agent = ImageContextRetrieverAgent(provider="claude", cloud_token=request.token)
            image_contexts = []
            for img in request.images:
                raw = base64.b64decode(img["content_b64"])
                result = await asyncio.to_thread(image_agent.process, raw, "")
                if result:
                    image_contexts.append(result)

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Synthesising context...'})}\n\n"
            await asyncio.sleep(0)

            context_parts = []
            for ctx in image_contexts:
                if ctx.get("description"):
                    context_parts.append(f"Screen: {ctx.get('screen_title', 'Unknown')} — {ctx['description']}")
                for elem in ctx.get("elements", [])[:10]:
                    context_parts.append(f"  UI element: {elem.get('label', '')} ({elem.get('type', '')})")
            for text in request.texts:
                context_parts.append(f"User note: {text}")

            from agents.base_agent import BaseAgent
            class _SynthAgent(BaseAgent):
                @property
                def system_prompt(self):
                    return (
                        "You are a product analyst. Given observations about an app (screens, UI elements, user notes), "
                        "write a project context summary that describes what the product does, "
                        "key screens, and main user flows. "
                        "Respond with JSON: {\"summary\": \"your text here\"}"
                    )
                def parse_response(self, response_text: str):
                    return self.extract_json(response_text)
                def synthesise(self, raw_context: str) -> str:
                    result = self.parse_response(self.call_llm(raw_context, max_tokens=512))
                    return (result or {}).get("summary", "") if result else ""

            synth = _SynthAgent(provider="claude", cloud_token=request.token)
            context_summary = await asyncio.to_thread(synth.synthesise, "\n".join(context_parts)) if context_parts else ""

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Saving project...'})}\n\n"
            await asyncio.sleep(0)

            project = await asyncio.to_thread(
                cloud_create_project,
                name=request.name,
                description=request.description,
                context_summary=context_summary,
                token=request.token,
            )
            if not project:
                yield f"data: {json.dumps({'event': 'error', 'message': 'Failed to create project in cloud'})}\n\n"
                return

            if request.images or request.texts:
                await asyncio.to_thread(
                    cloud_save_context_items_batch,
                    level="project",
                    level_id=project["id"],
                    images=request.images,
                    texts=request.texts,
                    token=request.token,
                )

            yield f"data: {json.dumps({'event': 'done', 'project': project})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class UpdateProjectContextRequest(BaseModel):
    token: str
    images: list = []  # [{"filename": str, "content_b64": str, "file_size": int}]
    texts: list = []   # [str]


@app.post("/cloud/project/{project_id}/update-context")
async def cloud_update_project_context(project_id: str, request: UpdateProjectContextRequest):
    """
    SSE endpoint: replace context items for an existing project, re-run AI agents,
    update project.context_summary in cloud.

    Streams:
      {"event": "progress", "message": "..."}
      {"event": "done", "context_summary": "..."}
      {"event": "error", "message": "..."}
    """
    async def generate():
        try:
            # Save new assets (replaces any existing ones)
            if request.images or request.texts:
                yield f"data: {json.dumps({'event': 'progress', 'message': 'Saving context assets...'})}\n\n"
                await asyncio.sleep(0)
                await asyncio.to_thread(
                    cloud_save_context_items_batch,
                    level="project",
                    level_id=project_id,
                    images=request.images,
                    texts=request.texts,
                    token=request.token,
                )

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Processing images...'})}\n\n"
            await asyncio.sleep(0)

            import base64
            image_agent = ImageContextRetrieverAgent(provider="claude", cloud_token=request.token)
            image_contexts = []
            for img in request.images:
                raw = base64.b64decode(img["content_b64"])
                result = await asyncio.to_thread(image_agent.process, raw, "")
                if result:
                    image_contexts.append(result)

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Synthesising context...'})}\n\n"
            await asyncio.sleep(0)

            context_parts = []
            for ctx in image_contexts:
                if ctx.get("description"):
                    context_parts.append(f"Screen: {ctx.get('screen_title', 'Unknown')} — {ctx['description']}")
                for elem in ctx.get("elements", [])[:10]:
                    context_parts.append(f"  UI element: {elem.get('label', '')} ({elem.get('type', '')})")
            for text in request.texts:
                context_parts.append(f"User note: {text}")

            from agents.base_agent import BaseAgent
            class _SynthAgent(BaseAgent):
                @property
                def system_prompt(self):
                    return (
                        "You are a product analyst. Given observations about an app (screens, UI elements, user notes), "
                        "write a project context summary that describes what the product does, "
                        "key screens, and main user flows. "
                        "Respond with JSON: {\"summary\": \"your text here\"}"
                    )
                def parse_response(self, response_text: str):
                    return self.extract_json(response_text)
                def synthesise(self, raw_context: str) -> str:
                    result = self.parse_response(self.call_llm(raw_context, max_tokens=512))
                    return (result or {}).get("summary", "") if result else ""

            synth = _SynthAgent(provider="claude", cloud_token=request.token)
            context_summary = await asyncio.to_thread(synth.synthesise, "\n".join(context_parts)) if context_parts else ""

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Saving updated context...'})}\n\n"
            await asyncio.sleep(0)

            from cloud_client import _request as cloud_request
            update_code, update_body = await asyncio.to_thread(
                cloud_request,
                "PATCH",
                f"/api/v1/projects/{project_id}",
                json={"context_summary": context_summary},
                token=request.token,
            )
            print(f"[update-context] PATCH /api/v1/projects/{project_id} → {update_code}: {update_body}")
            if update_code != 200:
                yield f"data: {json.dumps({'event': 'error', 'message': f'Cloud update failed ({update_code}): {update_body}'})}\n\n"
                return

            yield f"data: {json.dumps({'event': 'done', 'context_summary': context_summary})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class BuildFeatureContextRequest(BaseModel):
    project_id: str
    feature_id: str
    token: str
    user_feedback: Optional[str] = None
    images: list = []  # [{"filename": str, "content_b64": str, "file_size": int}]
    texts: list = []   # [str]


@app.post("/cloud/feature/{feature_id}/build-context")
async def cloud_build_feature_context(feature_id: str, request: BuildFeatureContextRequest):
    """
    SSE endpoint: fetch feature + project context items from cloud, run agents,
    build context_summary, persist to cloud feature record.

    Streams:
      {"event": "progress", "message": "..."}
      {"event": "done", "summary": {...}, "context_summary": "..."}
      {"event": "error", "message": "..."}
    """
    async def generate():
        try:
            # If new assets provided, save them first (replaces existing)
            if request.images or request.texts:
                yield f"data: {json.dumps({'event': 'progress', 'message': 'Saving context assets...'})}\n\n"
                await asyncio.sleep(0)
                await asyncio.to_thread(
                    cloud_save_context_items_batch,
                    level="feature",
                    level_id=feature_id,
                    images=request.images,
                    texts=request.texts,
                    token=request.token,
                )

            from agents.base_agent import BaseAgent
            class _SynthAgent(BaseAgent):
                @property
                def system_prompt(self):
                    return (
                        "You are a QA analyst. Given observations about a specific feature or user flow "
                        "(screens, UI elements, user notes), write a concise feature context summary "
                        "(3-6 sentences) describing what the feature does and key interactions. "
                        "Respond with JSON: {\"summary\": \"your text here\"}"
                    )
                def parse_response(self, response_text: str):
                    return self.extract_json(response_text)
                def synthesise(self, raw_context: str) -> str:
                    result = self.parse_response(self.call_llm(raw_context, max_tokens=512))
                    return (result or {}).get("summary", "") if result else ""

            summary = {"screens_detected": [], "ui_elements": [], "requirements": [], "user_flows": [], "text_notes": []}

            if request.user_feedback:
                # ── Feedback rebuild: skip image re-analysis, refine existing summary ──
                yield f"data: {json.dumps({'event': 'progress', 'message': 'Fetching existing context...'})}\n\n"
                await asyncio.sleep(0)

                from cloud_client import get_feature as cloud_get_feature
                existing_feature = await asyncio.to_thread(cloud_get_feature, feature_id, token=request.token)
                existing_summary = (existing_feature or {}).get("context_summary", "") or ""

                yield f"data: {json.dumps({'event': 'progress', 'message': 'Refining context with your feedback...'})}\n\n"
                await asyncio.sleep(0)

                refine_prompt = (
                    f"Existing context summary:\n{existing_summary}\n\n"
                    f"User correction: {request.user_feedback}\n\n"
                    "Rewrite the context summary incorporating the user's correction. "
                    "Keep all accurate information from the existing summary."
                )

                synth = _SynthAgent(provider="claude", cloud_token=request.token)
                context_summary = await asyncio.to_thread(synth.synthesise, refine_prompt)

            else:
                # ── First build: full image analysis + synthesis ──
                yield f"data: {json.dumps({'event': 'progress', 'message': 'Fetching feature context...'})}\n\n"
                await asyncio.sleep(0)
                feature_items = await asyncio.to_thread(cloud_list_context_items, "feature", feature_id, token=request.token)

                yield f"data: {json.dumps({'event': 'progress', 'message': 'Fetching project context...'})}\n\n"
                await asyncio.sleep(0)
                project_items = await asyncio.to_thread(cloud_list_context_items, "project", request.project_id, token=request.token)

                yield f"data: {json.dumps({'event': 'progress', 'message': 'Analysing images...'})}\n\n"
                await asyncio.sleep(0)

                import base64
                image_agent = ImageContextRetrieverAgent(provider="claude", cloud_token=request.token)
                image_contexts = []
                all_items = feature_items + project_items
                for item in all_items:
                    if item.get("type") == "image" and item.get("content"):
                        raw = base64.b64decode(item["content"])
                        result = await asyncio.to_thread(image_agent.process, raw, "")
                        if result:
                            result["_source"] = item.get("filename", "image")
                            image_contexts.append(result)

                yield f"data: {json.dumps({'event': 'progress', 'message': 'Synthesising context...'})}\n\n"
                await asyncio.sleep(0)

                screens, ui_elements, text_notes = [], [], []
                for ctx in image_contexts:
                    screen_name = ctx.get("screen_title") or ctx.get("screen_type", "Unknown screen")
                    screens.append({"name": screen_name, "source": ctx.get("_source", ""), "description": ctx.get("description", "")})
                    for elem in ctx.get("elements", [])[:10]:
                        ui_elements.append({"type": elem.get("type", ""), "label": elem.get("label", ""), "location": elem.get("location", "")})
                for item in all_items:
                    if item.get("type") == "text" and item.get("content"):
                        text_notes.append(item["content"])

                summary = {"screens_detected": screens, "ui_elements": ui_elements, "requirements": [], "user_flows": [], "text_notes": text_notes}

                context_parts = []
                for s in screens:
                    context_parts.append(f"Screen '{s['name']}': {s['description']}")
                for note in text_notes:
                    context_parts.append(f"Note: {note}")

                synth = _SynthAgent(provider="claude", cloud_token=request.token)
                context_summary = await asyncio.to_thread(synth.synthesise, "\n".join(context_parts)) if context_parts else ""

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Saving context...'})}\n\n"
            await asyncio.sleep(0)

            from cloud_client import update_feature as cloud_update_feature
            await asyncio.to_thread(
                cloud_update_feature, feature_id,
                token=request.token, context_summary=context_summary, status="context_ready"
            )

            yield f"data: {json.dumps({'event': 'done', 'summary': summary, 'context_summary': context_summary})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class SaveFeatureTestsRequest(BaseModel):
    feature_id: str
    token: str
    test_cases: list  # [{id, name/title, description, steps, expected_result, category, priority}]


@app.post("/cloud/feature/{feature_id}/save-tests")
async def cloud_save_feature_tests(feature_id: str, request: SaveFeatureTestsRequest):
    """
    Save approved test cases to the cloud backend.
    Archives any existing active test cases for this feature first, then bulk-inserts.
    Test cases arrive already in cloud schema format — just inject feature_id.
    """
    cloud_tests = [{"feature_id": feature_id, **tc} for tc in request.test_cases]
    saved = await asyncio.to_thread(cloud_save_test_cases_bulk, feature_id, cloud_tests, request.token)
    return {"ok": True, "saved": len(saved)}


class GenerateFeatureTestsRequest(BaseModel):
    project_id: str
    feature_id: str
    token: str
    provider: str = "claude"
    user_feedback: Optional[str] = None


@app.post("/cloud/feature/{feature_id}/generate-tests")
async def cloud_generate_feature_tests(feature_id: str, request: GenerateFeatureTestsRequest):
    """
    SSE endpoint: fetch project + feature context_summary from cloud, generate test cases.

    Streams:
      {"event": "progress", "message": "..."}
      {"event": "done", "test_cases": [...], "feature_summary": "..."}
      {"event": "error", "message": "..."}
    """
    async def generate():
        try:
            yield f"data: {json.dumps({'event': 'progress', 'message': 'Fetching context summaries...'})}\n\n"
            await asyncio.sleep(0)

            project = await asyncio.to_thread(cloud_get_project, request.project_id, token=request.token)
            project_context = (project or {}).get("context_summary", "") or ""

            from cloud_client import get_feature as cloud_get_feature
            feature = await asyncio.to_thread(cloud_get_feature, feature_id, token=request.token)
            feature_context = (feature or {}).get("context_summary", "") or ""

            if not feature_context:
                yield f"data: {json.dumps({'event': 'error', 'message': 'Feature context not built yet. Build context first.'})}\n\n"
                return

            yield f"data: {json.dumps({'event': 'progress', 'message': 'Generating test cases...'})}\n\n"
            await asyncio.sleep(0)

            from agents.test_planner_agent import TestPlannerAgent
            if request.provider != "claude":
                raise ValueError("Only Claude is supported.")
            planner = TestPlannerAgent(provider="claude", cloud_token=request.token)

            combined_context = {
                "name": (feature or {}).get("name", ""),
                "description": (feature or {}).get("description", ""),
                "context_summary": feature_context,
                "project_context": project_context,
                "user_feedback": request.user_feedback or "",
                "items": [],
            }
            test_plan = await asyncio.to_thread(planner.generate_from_feature_context, combined_context)

            if not test_plan:
                yield f"data: {json.dumps({'event': 'error', 'message': 'Test generation failed'})}\n\n"
                return

            yield f"data: {json.dumps({'event': 'done', 'feature_summary': test_plan.get('feature_summary', ''), 'test_cases': test_plan.get('test_cases', []), 'coverage_notes': test_plan.get('coverage_notes', '')})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'event': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# =============================================================================
# Main Entry Point
# =============================================================================

if __name__ == "__main__":
    import uvicorn
    
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    
    print(f"""
    ╔════════════════════════════════════════════════════╗
    ║               Clariti Server                        ║
    ║       Visual QA Agent - Backend v3.0               ║
    ╠════════════════════════════════════════════════════╣
    ║  Test Execution (Reactive):                        ║
    ║    POST /auto       - Adaptive orchestrator        ║
    ║    GET  /auto/stream - SSE streaming               ║
    ║                                                    ║
    ║  Feature Context (Test Generation):                ║
    ║    POST /feature/create    - New context           ║
    ║    GET  /feature/list      - List contexts         ║
    ║    GET  /feature/:id       - Get context           ║
    ║    POST /feature/:id/image - Add image             ║
    ║    POST /feature/:id/document - Add doc            ║
    ║    POST /feature/:id/video - Add video             ║
    ║    POST /feature/:id/text  - Add notes             ║
    ║                                                    ║
    ║  Utilities:                                        ║
    ║    GET  /windows    - List windows                 ║
    ║    GET  /permissions - Check perms                 ║
    ║                                                    ║
    ║  Press Ctrl+C twice to force quit                  ║
    ╚════════════════════════════════════════════════════╝
    """)
    
    try:
        # Pass the app object directly — string import ("main:app") breaks
        # inside a PyInstaller frozen binary since there's no importable module.
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            reload=False,
            timeout_keep_alive=5,
            log_level="info"
        )
        server = uvicorn.Server(config)
        server.run()
    except KeyboardInterrupt:
        print("\n🛑 Server stopped.")
        sys.exit(0)
