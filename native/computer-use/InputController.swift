import AppKit
import ApplicationServices
import Carbon
import Darwin

@MainActor
final class InputController {
    typealias Post = @convention(c) (pid_t, CGEvent) -> Void
    typealias SetPoint = @convention(c) (CGEvent, Double, Double) -> Void
    typealias SetField = @convention(c) (CGEvent, UInt32, Int64) -> Void
    typealias PostRecord = @convention(c) (UnsafeMutableRawPointer, UnsafeMutableRawPointer) -> Int32
    typealias FindProcess = @convention(c) (pid_t, UnsafeMutableRawPointer) -> Int32
    let windows: WindowController
    private let sky = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY)
    private let core = dlopen("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics", RTLD_LAZY)
    private let services = dlopen("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices", RTLD_LAZY)
    private let source = CGEventSource(stateID: .privateState)
    private var sequence: Int64 = 100
    private var pressedMouse: TargetWindow?
    private var pressedKeys: [(TargetWindow, CGKeyCode)] = []
    private var activationLeases: [pid_t: (id: UInt32, wasActive: Bool)] = [:]
    init(windows: WindowController) { self.windows = windows; source?.localEventsSuppressionInterval = 0 }
    private func symbol<T>(_ handle: UnsafeMutableRawPointer?, _ name: String, _: T.Type) -> T? {
        guard let handle, let address = dlsym(handle, name) else { return nil }
        return unsafeBitCast(address, to: T.self)
    }
    var privateInputAvailable: Bool {
        symbol(sky, "SLEventPostToPid", Post.self) != nil && symbol(sky, "CGEventSetWindowLocation", SetPoint.self) != nil &&
        symbol(core, "CGEventSetIntegerValueField", SetField.self) != nil && symbol(sky, "SLPSPostEventRecordTo", PostRecord.self) != nil &&
        symbol(services, "GetProcessForPID", FindProcess.self) != nil
    }
    private func prepare(_ target: TargetWindow) async throws {
        try Task.checkCancellation()
        guard AXIsProcessTrusted() else { throw ControlError("accessibility_permission", "Enable Clariti in macOS Accessibility settings.") }
        guard let post = symbol(sky, "SLPSPostEventRecordTo", PostRecord.self),
              let lookup = symbol(services, "GetProcessForPID", FindProcess.self) else {
            throw ControlError("background_input_unavailable", "This macOS version does not expose the background activation route.")
        }
        var psn = ProcessSerialNumber()
        guard withUnsafeMutablePointer(to: &psn, { lookup(target.pid, UnsafeMutableRawPointer($0)) }) == 0 else {
            throw ControlError("app_unavailable", "The selected application exited.")
        }
        // Target-only AppKit activation record. Do not defocus the user's app,
        // raise a window, or change the WindowServer front process.
        var bytes = [UInt8](repeating: 0, count: 248)
        bytes[4] = 248; bytes[8] = 13; bytes[138] = 1
        var id = target.id.littleEndian
        withUnsafeBytes(of: &id) { bytes.replaceSubrange(60..<64, with: $0) }
        let status = withUnsafeMutablePointer(to: &psn) { process in bytes.withUnsafeMutableBytes { post(UnsafeMutableRawPointer(process), $0.baseAddress!) } }
        guard status == 0 else { throw ControlError("activation_failed", "The app refused background input preparation.") }
        if activationLeases[target.pid] == nil {
            activationLeases[target.pid] = (target.id, NSWorkspace.shared.frontmostApplication?.processIdentifier == target.pid)
        }
        try await Task.sleep(nanoseconds: 80_000_000)
    }
    private func post(_ event: CGEvent, target: TargetWindow, point: CGPoint, flags: CGEventFlags = [], updateCursor: Bool = true) throws {
        guard let send = symbol(sky, "SLEventPostToPid", Post.self),
              let local = symbol(sky, "CGEventSetWindowLocation", SetPoint.self),
              let field = symbol(core, "CGEventSetIntegerValueField", SetField.self) else {
            throw ControlError("background_input_unavailable", "Background input is unavailable. No foreground fallback was attempted.")
        }
        event.flags = flags
        event.setIntegerValueField(.eventTargetUnixProcessID, value: Int64(target.pid))
        event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(target.id))
        event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(target.id))
        // CGEvent field 51 is NSEvent.windowNumber; hit-test fields 91/92 alone
        // do not associate an event with its destination window.
        field(event, 51, Int64(target.id)); local(event, point.x, point.y)
        guard NSEvent(cgEvent: event)?.windowNumber == Int(target.id) else { throw ControlError("event_binding_failed", "Could not bind input to the exact window.") }
        send(target.pid, event)
        if updateCursor, point.x >= 0, point.y >= 0 { windows.cursor = (target.id, point) }
    }
    private func mouse(_ type: CGEventType, target: TargetWindow, point: CGPoint, button: CGMouseButton = .left, count: Int64 = 1) throws {
        let global = CGPoint(x: target.frame.minX + point.x, y: target.frame.minY + point.y)
        guard let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: global, mouseButton: button) else { throw ControlError("event_failed", "Could not create mouse input.") }
        sequence += 1; event.setIntegerValueField(.mouseEventNumber, value: sequence)
        event.setIntegerValueField(.mouseEventClickState, value: count)
        try post(event, target: target, point: point)
    }
    private func click(_ target: TargetWindow, _ point: CGPoint, button: CGMouseButton = .left, count: Int = 1) async throws {
        try await prepare(target)
        // Prime first-mouse handling outside content, preserving the physical
        // pointer. Chromium otherwise consumes the first real click.
        let outside = CGPoint(x: -1, y: -1)
        try mouse(.leftMouseDown, target: target, point: outside)
        try mouse(.leftMouseUp, target: target, point: outside)
        try mouse(.mouseMoved, target: target, point: point)
        try await Task.sleep(nanoseconds: 60_000_000)
        let down: CGEventType = button == .left ? .leftMouseDown : button == .right ? .rightMouseDown : .otherMouseDown
        let up: CGEventType = button == .left ? .leftMouseUp : button == .right ? .rightMouseUp : .otherMouseUp
        for index in 1...count {
            try Task.checkCancellation()
            try mouse(down, target: target, point: point, button: button, count: Int64(index))
            do { try await Task.sleep(nanoseconds: 65_000_000) }
            catch { try? mouse(up, target: target, point: point, button: button); throw error }
            try mouse(up, target: target, point: point, button: button, count: Int64(index))
            if count > 1 { try await Task.sleep(nanoseconds: 60_000_000) }
        }
    }
    private let keyCodes: [String: CGKeyCode] = ["a":0,"s":1,"d":2,"f":3,"h":4,"g":5,"z":6,"x":7,"c":8,"v":9,"b":11,"q":12,"w":13,"e":14,"r":15,"y":16,"t":17,"1":18,"2":19,"3":20,"4":21,"6":22,"5":23,"=":24,"9":25,"7":26,"-":27,"8":28,"0":29,"]":30,"o":31,"u":32,"[":33,"i":34,"p":35,"return":36,"enter":36,"l":37,"j":38,"'":39,"k":40,";":41,"\\":42,",":43,"/":44,"n":45,"m":46,".":47,"tab":48,"space":49,"`":50,"backspace":51,"escape":53,"esc":53,"command":55,"cmd":55,"super":55,"meta":55,"shift":56,"capslock":57,"option":58,"alt":58,"control":59,"ctrl":59,"f17":64,"f18":79,"f19":80,"f20":90,"f5":96,"f6":97,"f7":98,"f3":99,"f8":100,"f9":101,"f11":103,"f13":105,"f16":106,"f14":107,"f10":109,"f12":111,"f15":113,"home":115,"pageup":116,"delete":117,"forwarddelete":117,"f4":118,"end":119,"f2":120,"pagedown":121,"f1":122,"left":123,"right":124,"down":125,"up":126]
    private func postKeyboard(_ event: CGEvent, target: TargetWindow, flags: CGEventFlags = []) throws {
        // Use the same exact-window route as mouse input. Public postToPid can
        // accept an event without delivering it to a background Chromium field.
        let point = windows.cursor.flatMap { $0.windowID == target.id ? $0.point : nil } ?? .zero
        try post(event, target: target, point: point, flags: flags, updateCursor: false)
    }
    private func key(_ code: CGKeyCode, target: TargetWindow, down: Bool, flags: CGEventFlags = []) throws {
        guard let event = CGEvent(keyboardEventSource: source, virtualKey: code, keyDown: down) else {
            throw ControlError("event_failed", "Could not create keyboard input.")
        }
        try postKeyboard(event, target: target, flags: flags)
    }
    private func chord(_ keys: [String], target: TargetWindow, hold: Double = 0.04) async throws {
        try windows.assertKeyboardTarget(target)
        guard !keys.isEmpty, keys.count <= 5 else { throw ControlError("invalid_key", "Supply one key or key chord.") }
        var flags: CGEventFlags = []; var codes: [CGKeyCode] = []
        for original in keys {
            let normalized = original.lowercased().replacingOccurrences(of: "_", with: "").replacingOccurrences(of: " ", with: "")
            let aliases = ["ctl":"ctrl", "del":"delete", "spacebar":"space", "arrowleft":"left", "arrowright":"right", "arrowup":"up", "arrowdown":"down"]
            let name = aliases[normalized] ?? normalized
            guard let code = keyCodes[name] else { throw ControlError("unsupported_key", "Unsupported key: \(original)") }
            codes.append(code)
            if ["command","cmd","super","meta"].contains(name) { flags.insert(.maskCommand) }
            if name == "shift" { flags.insert(.maskShift) }
            if ["option","alt"].contains(name) { flags.insert(.maskAlternate) }
            if ["control","ctrl"].contains(name) { flags.insert(.maskControl) }
        }
        defer { for (window, code) in pressedKeys.reversed() { try? key(code, target: window, down: false) }; pressedKeys.removeAll() }
        for code in codes { try key(code, target: target, down: true, flags: flags); pressedKeys.append((target, code)) }
        try await Task.sleep(nanoseconds: UInt64(hold * 1_000_000_000))
    }
    private func typeText(_ text: String, target: TargetWindow) async throws {
        try windows.assertKeyboardTarget(target)
        guard text.count <= 20000 else { throw ControlError("text_too_long", "Text exceeds the POC input limit.") }
        var chunks: [String] = []; var chunk = ""
        for character in text {
            if !chunk.isEmpty && chunk.utf16.count + String(character).utf16.count > 16 { chunks.append(chunk); chunk = "" }
            chunk.append(character)
        }
        if !chunk.isEmpty { chunks.append(chunk) }
        for chunk in chunks {
            try Task.checkCancellation()
            let units = Array(chunk.utf16)
            guard units.count <= 20 else { throw ControlError("unsupported_grapheme", "This text contains a grapheme too large for a native keyboard event.") }
            for down in [true, false] {
                if let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down) {
                    units.withUnsafeBufferPointer { event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: $0.baseAddress) }
                    try postKeyboard(event, target: target)
                }
            }
            try await Task.sleep(nanoseconds: 8_000_000)
        }
    }
    func release() {
        for (target, code) in pressedKeys.reversed() { try? key(code, target: target, down: false) }; pressedKeys.removeAll()
        if let target = pressedMouse { try? mouse(.leftMouseUp, target: target, point: windows.cursor?.point ?? .zero); pressedMouse = nil }
        if let post = symbol(sky, "SLPSPostEventRecordTo", PostRecord.self), let lookup = symbol(services, "GetProcessForPID", FindProcess.self) {
            for (pid, lease) in activationLeases where !lease.wasActive && NSWorkspace.shared.frontmostApplication?.processIdentifier != pid {
                var psn = ProcessSerialNumber()
                guard withUnsafeMutablePointer(to: &psn, { lookup(pid, UnsafeMutableRawPointer($0)) }) == 0 else { continue }
                var bytes = [UInt8](repeating: 0, count: 248); bytes[4] = 248; bytes[8] = 13; bytes[138] = 2
                var id = lease.id.littleEndian; withUnsafeBytes(of: &id) { bytes.replaceSubrange(60..<64, with: $0) }
                _ = withUnsafeMutablePointer(to: &psn) { process in bytes.withUnsafeMutableBytes { post(UnsafeMutableRawPointer(process), $0.baseAddress!) } }
            }
        }
        activationLeases.removeAll()
    }
    func perform(_ parameters: [String: Any]) async throws -> [String: Any] {
        guard AXIsProcessTrusted() else { throw ControlError("accessibility_permission", "Enable Clariti in macOS Accessibility settings.") }
        let target = try await windows.resolve(parameters, checkExpected: true)
        try Task.checkCancellation()
        guard let action = parameters["action"] as? String else { throw ControlError("invalid_action", "Missing action.") }
        switch action {
        case "left_click", "right_click", "middle_click", "double_click", "triple_click":
            let button: CGMouseButton = action == "right_click" ? .right : action == "middle_click" ? .center : .left
            try await click(target, target.point(parameters["coordinate"]), button: button, count: action == "double_click" ? 2 : action == "triple_click" ? 3 : 1)
        case "mouse_move":
            try await prepare(target)
            try mouse(.mouseMoved, target: target, point: target.point(parameters["coordinate"]))
        case "type":
            try await prepare(target); try await typeText(parameters["text"] as? String ?? "", target: target)
        case "set_text_field":
            let point = try target.point(parameters["coordinate"]); let text = parameters["text"] as? String ?? ""
            windows.cursor = (target.id, point)
            if let field = windows.editableElement(target: target, point: point),
               AXUIElementSetAttributeValue(field, kAXValueAttribute as CFString, text as CFString) == .success,
               (axValue(field, kAXValueAttribute) as? String) == text { break }
            try await click(target, point); try await chord(["command", "a"], target: target); try await chord(["backspace"], target: target); try await typeText(text, target: target)
        case "key", "hold_key":
            try await prepare(target)
            let keys = (parameters["keys"] as? [String]) ?? (parameters["text"] as? String ?? "").split(separator: "+").map(String.init)
            let duration = action == "hold_key" ? number(parameters["duration"]) ?? 1 : 0.04
            guard duration > 0, duration <= 10 else { throw ControlError("invalid_duration", "Key holds must be between 0 and 10 seconds.") }
            try await chord(keys, target: target, hold: duration)
        case "scroll":
            let point = try target.point(parameters["coordinate"] ?? [target.frame.width / 2, target.frame.height / 2])
            let direction = parameters["scroll_direction"] as? String ?? "down"
            let amount = number(parameters["scroll_amount"]) ?? 3
            guard amount > 0, amount <= 100, ["up","down","left","right"].contains(direction) else { throw ControlError("invalid_scroll", "Invalid scroll direction or amount.") }
            try await prepare(target)
            let delta = Int32(amount * 40)
            guard let event = CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2, wheel1: direction == "up" ? delta : direction == "down" ? -delta : 0, wheel2: direction == "left" ? delta : direction == "right" ? -delta : 0, wheel3: 0) else { throw ControlError("event_failed", "Could not create scroll input.") }
            event.location = CGPoint(x: target.frame.minX + point.x, y: target.frame.minY + point.y); try post(event, target: target, point: point)
        case "left_click_drag":
            let start: CGPoint
            if let coordinate = parameters["start_coordinate"] { start = try target.point(coordinate) }
            else if let cursor = windows.cursor, cursor.windowID == target.id { start = cursor.point }
            else { throw ControlError("missing_drag_start", "Move the agent pointer first or provide an explicit swipe start coordinate.") }
            let end = try target.point(parameters["coordinate"])
            let duration = number(parameters["duration"]) ?? 0.4
            guard start != end, duration >= 0.15, duration <= 1.5 else { throw ControlError("invalid_drag", "Use different endpoints and a duration between 0.15 and 1.5 seconds.") }
            try await prepare(target); try mouse(.mouseMoved, target: target, point: start)
            try await Task.sleep(nanoseconds: 60_000_000)
            try mouse(.leftMouseDown, target: target, point: start); pressedMouse = target
            defer { try? mouse(.leftMouseUp, target: target, point: windows.cursor?.point ?? end); pressedMouse = nil }
            try await Task.sleep(nanoseconds: 100_000_000)
            let steps = max(2, Int(duration * 60))
            for step in 1...steps {
                try Task.checkCancellation()
                let fraction = Double(step) / Double(steps)
                try mouse(.leftMouseDragged, target: target, point: CGPoint(x: start.x + (end.x - start.x) * fraction, y: start.y + (end.y - start.y) * fraction))
                try await Task.sleep(nanoseconds: UInt64(duration / Double(steps) * 1_000_000_000))
            }
        case "wait": try await Task.sleep(nanoseconds: 1_000_000_000)
        default: throw ControlError("unsupported_action", "Unsupported background action: \(action)")
        }
        return ["action": action, "window_id": String(target.id), "executed": true]
    }
}
