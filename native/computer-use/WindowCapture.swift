import AppKit
import ScreenCaptureKit
import Darwin

/// A window image must describe the same rectangle used for input. In
/// particular, a Stage Manager thumbnail stretched onto a full-size canvas
/// must never become the model's coordinate space.
enum CaptureGeometry {
    static func dimensions(_ size: CGSize) -> (width: Int, height: Int) {
        let scale = min(2, 1280 / max(size.width, size.height))
        return (max(2, Int(size.width * scale)), max(2, Int(size.height * scale)))
    }

    static func validate(_ image: CGImage, size: CGSize) throws {
        guard size.width.isFinite, size.height.isFinite, size.width > 0, size.height > 0,
              image.width > 0, image.height > 0 else {
            throw ControlError("capture_invalid_frame", "The selected window has invalid capture dimensions.")
        }
        let imageRatio = Double(image.width) / Double(image.height)
        let windowRatio = size.width / size.height
        guard abs(imageRatio / windowRatio - 1) < 0.02 else {
            throw ControlError("capture_invalid_frame", "The capture does not match the selected window's geometry.")
        }
        // Sample alpha rather than brightness: a genuinely black app screen is
        // valid, while the transparent canvas surrounding a thumbnail is not.
        let edge = 64
        var pixels = [UInt8](repeating: 0, count: edge * edge * 4)
        let coverage: Double = try pixels.withUnsafeMutableBytes { bytes in
            guard let context = CGContext(data: bytes.baseAddress, width: edge, height: edge,
                bitsPerComponent: 8, bytesPerRow: edge * 4, space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue) else {
                throw ControlError("capture_failed", "Could not validate the selected window capture.")
            }
            context.draw(image, in: CGRect(x: 0, y: 0, width: edge, height: edge))
            let visible = stride(from: 3, to: bytes.count, by: 4).reduce(0) { $0 + (bytes[$1] > 16 ? 1 : 0) }
            return Double(visible) / Double(edge * edge)
        }
        guard coverage >= 0.5 else {
            throw ControlError("capture_invalid_frame", "The window returned an empty or thumbnail capture. Restore the app window before retrying.")
        }
    }

    static func resize(_ image: CGImage, size: CGSize) throws -> CGImage {
        let output = dimensions(size)
        if image.width == output.width && image.height == output.height { return image }
        guard let context = CGContext(data: nil, width: output.width, height: output.height,
            bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            throw ControlError("capture_failed", "Could not resize the selected window capture.")
        }
        context.interpolationQuality = .high
        context.draw(image, in: CGRect(x: 0, y: 0, width: output.width, height: output.height))
        guard let resized = context.makeImage() else { throw ControlError("capture_failed", "Could not encode the selected window capture.") }
        return resized
    }
}

@MainActor
final class WindowCapture {
    private typealias Connection = @convention(c) () -> Int32
    private typealias Capture = @convention(c) (Int32, UnsafeMutablePointer<UInt32>, Int32, UInt32) -> Unmanaged<CFArray>?
    private let sky = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY)
    private var hardwarePreferred = Set<String>()

    private func backingImage(_ target: TargetWindow) throws -> CGImage {
        guard let sky, let connectionAddress = dlsym(sky, "SLSMainConnectionID"),
              let captureAddress = dlsym(sky, "SLSHWCaptureWindowList") else {
            throw ControlError("capture_unavailable", "WindowServer window capture is unavailable on this macOS version.")
        }
        let connection = unsafeBitCast(connectionAddress, to: Connection.self)
        let capture = unsafeBitCast(captureAddress, to: Capture.self)
        var id = target.id
        // Exactly one window, never a display or a global desktop crop. These
        // SPI options preserve backing resolution and off-Space window contents.
        let options: UInt32 = (1 << 19) | (1 << 11) | (1 << 8)
        guard let images = capture(connection(), &id, 1, options)?.takeRetainedValue(),
              CFArrayGetCount(images) == 1, let pointer = CFArrayGetValueAtIndex(images, 0) else {
            throw ControlError("capture_unavailable", "WindowServer could not capture the selected window.")
        }
        let value = Unmanaged<CFTypeRef>.fromOpaque(pointer).takeUnretainedValue()
        guard CFGetTypeID(value) == CGImage.typeID else {
            throw ControlError("capture_invalid_frame", "WindowServer returned an invalid window image.")
        }
        return unsafeBitCast(value, to: CGImage.self)
    }

    func capture(_ target: TargetWindow) async throws -> (image: CGImage, backend: String) {
        // The SPI fallback obeys the same existing Screen Recording grant.
        guard CGPreflightScreenCaptureAccess() else {
            throw ControlError("screen_permission", "Enable Clariti in macOS Screen Recording settings, then reopen Clariti.")
        }
        let key = "\(target.pid):\(target.id)"
        let preferBacking = !target.window.isOnScreen || hardwarePreferred.contains(key)
        var errors: [String] = []
        for backing in (preferBacking ? [true, false] : [false, true]) {
            do {
                let image: CGImage
                if backing {
                    image = try backingImage(target)
                } else {
                    let config = SCStreamConfiguration()
                    let output = CaptureGeometry.dimensions(target.frame.size)
                    config.width = output.width; config.height = output.height
                    config.ignoreShadowsSingleWindow = true; config.showsCursor = false
                    image = try await SCScreenshotManager.captureImage(
                        contentFilter: SCContentFilter(desktopIndependentWindow: target.window), configuration: config)
                }
                try Task.checkCancellation()
                try CaptureGeometry.validate(image, size: target.frame.size)
                if hardwarePreferred.count >= 64 { hardwarePreferred.removeAll() }
                if backing { hardwarePreferred.insert(key) } else { hardwarePreferred.remove(key) }
                return (try CaptureGeometry.resize(image, size: target.frame.size), backing ? "window_server" : "screen_capture_kit")
            } catch is CancellationError { throw CancellationError() }
            catch { errors.append("\(backing ? "WindowServer" : "ScreenCaptureKit"): \(error)") }
        }
        throw ControlError("capture_unavailable", "Could not capture the selected app window. " + errors.joined(separator: " "))
    }
}
