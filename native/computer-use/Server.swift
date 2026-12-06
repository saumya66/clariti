import AppKit
import Foundation

@MainActor
final class ControlServer {
    let windows = WindowController()
    lazy var input = InputController(windows: windows)
    private var action: Task<[String: Any], Error>?
    private var cancelling = false
    func handle(_ request: [String: Any]) async {
        let id = request["id"] as? String ?? ""
        let parameters = request["params"] as? [String: Any] ?? [:]
        do {
            let result: Any
            switch request["method"] as? String {
            case "status":
                var status = windows.permissions(); status["private_input_available"] = input.privateInputAvailable; result = status
            case "request_permissions": result = windows.requestPermissions(parameters["kind"] as? String ?? "")
            case "windows": result = try await windows.list()
            case "select":
                guard action == nil, !cancelling else { throw ControlError("busy", "Stop the active action before selecting a window.") }
                result = try await windows.select(parameters)
            case "observe": result = try await windows.observe(parameters)
            case "preview_window": result = try await windows.preview(parameters)
            case "perform":
                guard action == nil, !cancelling else { throw ControlError("busy", "An input action is already running.") }
                let task = Task { @MainActor in try await self.input.perform(parameters) }; action = task
                defer { action = nil }
                result = try await task.value
            case "cancel":
                try windows.requireSession(parameters["session_id"])
                guard !cancelling else { throw ControlError("busy", "Input cancellation is already in progress.") }
                cancelling = true
                defer { cancelling = false }
                let current = action; current?.cancel(); input.release()
                _ = try? await current?.value
                action = nil
                windows.releaseSession()
                result = ["cancelled": true]
            default: throw ControlError("unknown_method", "Unknown native method.")
            }
            respond(["id": id, "ok": true, "result": result])
        } catch {
            let failure = error as? ControlError ?? ControlError(error is CancellationError ? "cancelled" : "native_error", String(describing: error))
            respond(["id": id, "ok": false, "error": ["code": failure.code, "message": failure.message]])
        }
    }
    private func respond(_ value: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: value), let text = String(data: data, encoding: .utf8) {
            FileHandle.standardOutput.write(Data((text + "\n").utf8))
        }
    }
}

@main
struct ComputerUseMain {
    @MainActor static func main() {
        let app = NSApplication.shared; app.setActivationPolicy(.accessory)
        let server = ControlServer()
        DispatchQueue.global(qos: .userInitiated).async {
            while let line = readLine() {
                guard line.utf8.count <= 1_000_000, let data = line.data(using: .utf8),
                      let request = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { continue }
                Task { @MainActor in await server.handle(request) }
            }
            Task { @MainActor in server.input.release(); app.terminate(nil) }
        }
        app.run()
    }
}
