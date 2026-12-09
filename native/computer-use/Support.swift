import AppKit
import ApplicationServices
import CoreGraphics
import ScreenCaptureKit
import Darwin

struct ControlError: Error {
    let code: String
    let message: String
    init(_ code: String, _ message: String) { self.code = code; self.message = message }
}

func number(_ value: Any?) -> Double? {
    guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
    return n.doubleValue
}

func axValue(_ element: AXUIElement, _ attribute: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, attribute as CFString, &value) == .success ? value : nil
}

func axWindowID(_ element: AXUIElement) -> UInt32? {
    typealias GetWindow = @convention(c) (AXUIElement, UnsafeMutablePointer<UInt32>) -> Int32
    guard let library = dlopen("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices", RTLD_LAZY),
          let symbol = dlsym(library, "_AXUIElementGetWindow") else { return nil }
    var id: UInt32 = 0
    return unsafeBitCast(symbol, to: GetWindow.self)(element, &id) == 0 ? id : nil
}

struct TargetWindow {
    let window: SCWindow
    var id: UInt32 { window.windowID }
    var pid: pid_t { window.owningApplication!.processID }
    var frame: CGRect { window.frame }
    var json: [String: Any] {
        ["id": String(id), "pid": Int(pid), "title": window.title ?? "Untitled",
         "app_name": window.owningApplication?.applicationName ?? "App",
         "bundle_id": window.owningApplication?.bundleIdentifier ?? "",
         "bounds": ["left": frame.minX, "top": frame.minY, "width": frame.width, "height": frame.height]]
    }
    func point(_ value: Any?) throws -> CGPoint {
        guard let values = value as? [Any], values.count == 2,
              let x = number(values[0]), let y = number(values[1]), x.isFinite, y.isFinite,
              x >= 0, y >= 0, x < frame.width, y < frame.height else {
            throw ControlError("invalid_coordinate", "Coordinates must be inside the current window.")
        }
        return CGPoint(x: x, y: y)
    }
}

@MainActor
final class WindowController {
    private(set) var session: String?
    private var pid: pid_t?
    private var rootID: UInt32?
    private var currentID: UInt32?
    private var initialIDs = Set<UInt32>()
    var cursor: (windowID: UInt32, point: CGPoint)?

    func permissions() -> [String: Any] {
        ["supported": true, "screen_recording": CGPreflightScreenCaptureAccess(), "accessibility": AXIsProcessTrusted()]
    }
    func requestPermissions(_ kind: String) -> [String: Any] {
        if kind == "screen_recording" { _ = CGRequestScreenCaptureAccess() }
        if kind == "accessibility" {
            _ = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
        }
        return permissions()
    }
    private func windows() async throws -> [TargetWindow] {
        guard CGPreflightScreenCaptureAccess() else {
            throw ControlError("screen_permission", "Enable Clariti in macOS Screen Recording settings, then reopen Clariti.")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        let hostPID = Int32(ProcessInfo.processInfo.environment["CLARITI_HOST_PID"] ?? "")
        return content.windows.compactMap { window in
            guard let owner = window.owningApplication, owner.processID != getpid(), owner.processID != hostPID,
                  window.frame.width > 30, window.frame.height > 20 else { return nil }
            return TargetWindow(window: window)
        }
    }
    func list() async throws -> [[String: Any]] {
        try await windows().filter { $0.window.windowLayer == 0 && $0.frame.width > 80 && $0.frame.height > 60 }.sorted { ($0.window.owningApplication?.applicationName ?? "") < ($1.window.owningApplication?.applicationName ?? "") }.map(\.json)
    }
    func select(_ parameters: [String: Any]) async throws -> [String: Any] {
        guard session == nil || session == parameters["session_id"] as? String else {
            throw ControlError("busy", "Another run owns input. Stop it before starting another.")
        }
        let available = try await windows()
        guard let session = parameters["session_id"] as? String, !session.isEmpty,
              let id = UInt32(parameters["window_id"] as? String ?? ""),
              let pid = number(parameters["pid"]),
              let target = available.first(where: { $0.id == id && Double($0.pid) == pid }) else {
            throw ControlError("window_missing", "The selected app window is no longer available. Refresh the window list.")
        }
        self.session = session; self.pid = target.pid; rootID = target.id; currentID = target.id; cursor = nil
        initialIDs = Set(available.filter { $0.pid == target.pid }.map(\.id))
        return target.json
    }
    func requireSession(_ value: Any?) throws {
        guard let expected = value as? String, expected == session else {
            throw ControlError("stale_session", "This session no longer owns the native controller.")
        }
    }
    func releaseSession() { session = nil }
    func resolve(_ parameters: [String: Any], checkExpected: Bool = false) async throws -> TargetWindow {
        try requireSession(parameters["session_id"])
        let available = try await windows().filter { $0.pid == pid }
        // ScreenCaptureKit yields the actor. Ownership can change while waiting.
        try requireSession(parameters["session_id"])
        try Task.checkCancellation()
        // Follow the selected app's key window, including its new dialogs. Never
        // cross into another PID or select a window by a fuzzy title match.
        let app = AXUIElementCreateApplication(pid!)
        if let focused = axValue(app, kAXFocusedWindowAttribute) {
            let element = unsafeBitCast(focused, to: AXUIElement.self)
            let modal = (axValue(element, kAXModalAttribute) as? Bool) == true
            if let id = axWindowID(element), available.contains(where: { $0.id == id }),
               id == rootID || id == currentID || !initialIDs.contains(id) || modal { currentID = id }
        }
        if let popup = available.first(where: { $0.window.isOnScreen && (!initialIDs.contains($0.id) || (100...105).contains($0.window.windowLayer)) }) { currentID = popup.id }
        guard let target = available.first(where: { $0.id == currentID }) ?? available.first(where: { $0.id == rootID }) else {
            throw ControlError("window_closed", "The selected window closed. Select another window to continue.")
        }
        currentID = target.id
        if checkExpected, let bounds = parameters["window_bounds"] as? [String: Any] {
            let actual = ["left": target.frame.minX, "top": target.frame.minY, "width": target.frame.width, "height": target.frame.height]
            guard actual.allSatisfy({ key, value in number(bounds[key]).map { abs($0 - value) < 1 } ?? false }) else {
                throw ControlError("window_changed", "Window geometry changed. Observe again before sending input.")
            }
        }
        if checkExpected, let expected = parameters["window_id"] as? String, expected != String(target.id) {
            throw ControlError("window_changed", "The app changed windows. Observe the new window before acting.")
        }
        return target
    }
    func assertKeyboardTarget(_ target: TargetWindow) throws {
        let app = AXUIElementCreateApplication(target.pid)
        guard let focused = axValue(app, kAXFocusedWindowAttribute), axWindowID(unsafeBitCast(focused, to: AXUIElement.self)) == target.id else {
            throw ControlError("keyboard_window_unconfirmed", "Click the intended field first. The app's keyboard window could not be confirmed, so no keys were sent.")
        }
    }
    func observe(_ parameters: [String: Any]) async throws -> [String: Any] {
        let target = try await resolve(parameters)
        return try await capture(target, sessionID: parameters["session_id"] as? String)
    }
    func preview(_ parameters: [String: Any]) async throws -> [String: Any] {
        guard let id = UInt32(parameters["window_id"] as? String ?? ""), let pid = number(parameters["pid"]),
              let target = try await windows().first(where: { $0.id == id && Double($0.pid) == pid }) else {
            throw ControlError("window_missing", "The selected window is no longer available.")
        }
        return try await capture(target)
    }
    private func capture(_ target: TargetWindow, sessionID: String? = nil) async throws -> [String: Any] {
        let config = SCStreamConfiguration()
        config.ignoreShadowsSingleWindow = true
        let scale = min(2, 1280 / max(target.frame.width, target.frame.height))
        config.width = max(2, Int(target.frame.width * scale)); config.height = max(2, Int(target.frame.height * scale)); config.showsCursor = false
        let image = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: target.window), configuration: config)
        if let sessionID { try requireSession(sessionID) }
        let bitmap = NSBitmapImageRep(cgImage: image)
        guard let data = bitmap.representation(using: .png, properties: [:]) else { throw ControlError("capture_failed", "Could not encode the window capture.") }
        var result: [String: Any] = ["window": target.json, "image": data.base64EncodedString(), "width": image.width, "height": image.height]
        if sessionID != nil, let cursor, cursor.windowID == target.id { result["cursor"] = ["x": cursor.point.x, "y": cursor.point.y] }
        return result
    }
    func editableElement(target: TargetWindow, point: CGPoint) -> AXUIElement? {
        let app = AXUIElementCreateApplication(target.pid)
        guard let windows = axValue(app, kAXWindowsAttribute) as? [AXUIElement],
              let root = windows.first(where: { axWindowID($0) == target.id }) else { return nil }
        let global = CGPoint(x: target.frame.minX + point.x, y: target.frame.minY + point.y)
        var budget = 1500
        func find(_ element: AXUIElement, depth: Int) -> AXUIElement? {
            budget -= 1; if budget < 0 || depth > 20 { return nil }
            if let children = axValue(element, kAXChildrenAttribute) as? [AXUIElement] {
                for child in children { if let result = find(child, depth: depth + 1) { return result } }
            }
            guard let position = axValue(element, kAXPositionAttribute), let size = axValue(element, kAXSizeAttribute),
                  CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
            var origin = CGPoint.zero; var extent = CGSize.zero
            guard AXValueGetValue(unsafeBitCast(position, to: AXValue.self), .cgPoint, &origin),
                  AXValueGetValue(unsafeBitCast(size, to: AXValue.self), .cgSize, &extent),
                  CGRect(origin: origin, size: extent).contains(global) else { return nil }
            // Containers and scrollbars can also expose writable AXValue.
            // Only text controls are valid destinations for whole-field writes.
            guard let role = axValue(element, kAXRoleAttribute) as? String,
                  [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) else { return nil }
            var writable: DarwinBoolean = false
            return AXUIElementIsAttributeSettable(element, kAXValueAttribute as CFString, &writable) == .success && writable.boolValue ? element : nil
        }
        return find(root, depth: 0)
    }
}
