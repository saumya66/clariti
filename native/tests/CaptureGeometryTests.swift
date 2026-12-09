import AppKit

@main
struct CaptureGeometryTests {
    static func scene(width: Int = 100, height: Int = 200, coverage: CGFloat = 1) -> CGImage {
        let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
            bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        context.setFillColor(CGColor(gray: 0, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: CGFloat(width) * coverage, height: CGFloat(height) * coverage))
        return context.makeImage()!
    }

    static func rejects(_ image: CGImage, size: CGSize) {
        do { try CaptureGeometry.validate(image, size: size); fatalError("Invalid capture was accepted") }
        catch let error as ControlError { precondition(error.code == "capture_invalid_frame") }
        catch { fatalError("Unexpected capture validation failure: \(error)") }
    }

    static func main() throws {
        let size = CGSize(width: 100, height: 200)
        // Black pixels are legitimate app content; brightness is not a validity test.
        try CaptureGeometry.validate(scene(), size: size)
        try CaptureGeometry.validate(scene(coverage: 0.98), size: size)
        rejects(scene(coverage: 0), size: size)
        rejects(scene(coverage: 0.2), size: size) // thumbnail on a full-size canvas
        rejects(scene(width: 84, height: 288), size: CGSize(width: 353, height: 813))
        rejects(scene(), size: CGSize(width: 0, height: 200))
        let emulatorSize = CGSize(width: 353, height: 813)
        let resized = try CaptureGeometry.resize(scene(width: 706, height: 1626), size: emulatorSize)
        precondition(resized.width == 555 && resized.height == 1280)
        try CaptureGeometry.validate(resized, size: emulatorSize)
        print("PASS: window geometry, transparent/thumbnail rejection, valid black content, and coordinate-preserving resize")
    }
}
