// Original AppPilot runner. Uses public XCTest/UIKit APIs; no external packages.
import XCTest
import UIKit
import CryptoKit

final class AppPilotTests: XCTestCase {
    struct Request: Decodable { let op: String; let args: [String: Value]; let steps: [Request]?; let delay_ms: Int? }
    enum Value: Decodable {
        case string(String), number(Double), bool(Bool), array([Value]), null
        init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if c.decodeNil() { self = .null }
            else if let v = try? c.decode(String.self) { self = .string(v) }
            else if let v = try? c.decode(Bool.self) { self = .bool(v) }
            else if let v = try? c.decode([Value].self) { self = .array(v) }
            else { self = .number(try c.decode(Double.self)) }
        }
    }
    struct Failure: Error { let message: String }
    func testCommand() throws {
        continueAfterFailure = false
        var emittedFailure = false
        do {
            guard let encoded = ProcessInfo.processInfo.environment["APP_PILOT_REQUEST"], let data = Data(base64Encoded: encoded) else { throw Failure(message: "Missing APP_PILOT_REQUEST") }
            let request = try JSONDecoder().decode(Request.self, from: data)
            if request.op == "journey" {
                guard let steps = request.steps, !steps.isEmpty, steps.count <= 100 else { throw Failure(message: "Journey requires 1..100 steps") }
                let delays = steps.map { $0.delay_ms ?? 0 }
                guard !steps.contains(where: { $0.op == "journey" }), delays.allSatisfy({ $0 >= 0 && $0 <= 10000 }), delays.reduce(0, +) <= 60000 else { throw Failure(message: "Journey delay/nesting bounds exceeded") }
                var results: [[String: Any]] = []
                for (index, step) in steps.enumerated() {
                    do {
                        if let delay = step.delay_ms, delay > 0 { Thread.sleep(forTimeInterval: Double(delay) / 1000) }
                        let result = try command(step)
                        results.append(["index": index, "op": step.op, "result": result])
                    } catch {
                        emit(["results": results, "failed_index": index, "error": String(describing: error), "code": "driver_error"])
                        emittedFailure = true
                        throw error
                    }
                }
                emit(["results": results, "completed": results.count])
            } else {
                let result = try command(request)
                emit(result)
            }
        } catch {
            if !emittedFailure { emit(["error": String(describing: error), "code": "driver_error"]) }
            throw error
        }
    }
    private func emit(_ object: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) {
            print("APP_PILOT_RESULT:" + data.base64EncodedString())
        }
    }
    private func command(_ request: Request) throws -> [String: Any] {
        let args = request.args
        func text(_ key: String, _ fallback: String = "") -> String { if case let .string(value)? = args[key] { return value }; return fallback }
        func number(_ key: String, _ fallback: Double = 0) -> Double { if case let .number(value)? = args[key] { return value }; return fallback }
        func truth(_ key: String) -> Bool { if case let .bool(value)? = args[key] { return value }; return false }
        if request.op == "screen.size" {
            let image = XCUIScreen.main.screenshot().image
            guard let pixels = image.cgImage else { throw Failure(message: "Screen snapshot has no pixel dimensions") }
            let scale = UIScreen.main.scale
            guard scale > 0 else { throw Failure(message: "Screen scale unavailable") }
            return ["width": CGFloat(pixels.width) / scale, "height": CGFloat(pixels.height) / scale, "scale": scale, "pixel_width": pixels.width, "pixel_height": pixels.height, "units": "points", "origin_x": 0, "origin_y": 0, "activated_requested_app": false]
        }
        if request.op == "apps.foreground" && text("app").isEmpty {
            guard case let .array(values)? = args["candidate_apps"] else { throw Failure(message: "Foreground discovery requires installed candidate bundle IDs") }
            let candidates = values.compactMap { value -> String? in if case let .string(id) = value { return id }; return nil }
            guard !candidates.isEmpty && candidates.count <= 256 && candidates.count == values.count else { throw Failure(message: "Foreground candidate bounds invalid") }
            let foreground = candidates.filter { !$0.hasPrefix("org.apppilot.") && XCUIApplication(bundleIdentifier: $0).state == .runningForeground }
            return ["app": foreground.count == 1 ? foreground[0] as Any : NSNull(), "apps": foreground, "observed_candidates": candidates.count, "ambiguous": foreground.count > 1, "activated_requested_app": false, "scope": "Installed candidate bundle IDs, excluding QA runner; empty means none matched at observation time"]
        }
        if request.op == "screen.screenshot" {
            let original = XCUIScreen.main.screenshot().image
            guard let cg = original.cgImage else { throw Failure(message: "Screenshot has no image pixels") }
            let sx = UIScreen.main.scale
            let sy = sx
            let bounds = CGRect(x: 0, y: 0, width: CGFloat(cg.width) / sx, height: CGFloat(cg.height) / sy)
            var crop = CGRect(x: 0, y: 0, width: CGFloat(cg.width), height: CGFloat(cg.height))
            if case let .array(values)? = args["clip"] {
                let numbers = values.compactMap { value -> Double? in if case let .number(n) = value { return n }; return nil }
                guard numbers.count == 4 else { throw Failure(message: "clip must contain four numbers") }
                let points = CGRect(x: numbers[0], y: numbers[1], width: numbers[2], height: numbers[3])
                guard points.width > 0 && points.height > 0 && bounds.contains(points) else { throw Failure(message: "Screenshot clip outside screen point bounds") }
                crop = CGRect(x: points.minX * sx, y: points.minY * sy, width: points.width * sx, height: points.height * sy).integral
            }
            guard let cropped = cg.cropping(to: crop) else { throw Failure(message: "Cannot crop screenshot") }
            let maxSize = number("max_size", 0)
            var factor = number("scale", 1)
            if maxSize > 0 { factor = min(1, maxSize / Double(max(cropped.width, cropped.height))) }
            guard factor > 0 && factor <= 1 else { throw Failure(message: "Screenshot scale must be (0,1]") }
            let size = CGSize(width: max(1, floor(Double(cropped.width) * factor)), height: max(1, floor(Double(cropped.height) * factor)))
            let format = text("format", "png")
            let rendererFormat = UIGraphicsImageRendererFormat()
            rendererFormat.scale = 1
            rendererFormat.opaque = format == "jpeg"
            let rendered = UIGraphicsImageRenderer(size: size, format: rendererFormat).image { _ in
                UIImage(cgImage: cropped).draw(in: CGRect(origin: .zero, size: size))
            }
            let quality = number("quality", 90)
            guard quality >= 1 && quality <= 100 else { throw Failure(message: "JPEG quality must be 1..100") }
            let data = format == "jpeg" ? rendered.jpegData(compressionQuality: quality / 100) : rendered.pngData()
            guard let encoded = data else { throw Failure(message: "Screenshot encoding failed") }
            return ["data_base64": encoded.base64EncodedString(), "format": format, "width": size.width, "height": size.height, "source_pixels_per_point_x": sx, "source_pixels_per_point_y": sy]
        }
        if request.op == "orientation.get" {
            let names: [UIDeviceOrientation: String] = [.portrait: "portrait", .portraitUpsideDown: "portrait-upside-down", .landscapeLeft: "landscape-left", .landscapeRight: "landscape-right", .faceUp: "face-up", .faceDown: "face-down", .unknown: "unknown"]
            return ["orientation": names[XCUIDevice.shared.orientation] ?? "unknown"]
        }
        if request.op == "orientation.set" {
            let values: [String: UIDeviceOrientation] = ["portrait": .portrait, "portraitUpsideDown": .portraitUpsideDown, "landscapeLeft": .landscapeLeft, "landscapeRight": .landscapeRight, "landscape": .landscapeLeft, "landscape-left": .landscapeLeft, "landscape-right": .landscapeRight, "portrait-upside-down": .portraitUpsideDown]
            guard let value = values[text("orientation")] else { throw Failure(message: "Unsupported orientation") }
            XCUIDevice.shared.orientation = value
            return ["orientation": text("orientation")]
        }
        if request.op == "clipboard.set" {
            UIPasteboard.general.string = text("text")
            return ["written": true]
        }
        if request.op == "input.button" {
            switch text("button").lowercased() {
            case "home": XCUIDevice.shared.press(.home)
            #if targetEnvironment(simulator)
            case "volume_up", "volume_down": throw Failure(message: "Volume buttons are unavailable in iOS Simulator")
            #else
            case "volume_up": XCUIDevice.shared.press(.volumeUp)
            case "volume_down": XCUIDevice.shared.press(.volumeDown)
            #endif
            default: throw Failure(message: "Supported buttons: home, volume_up, volume_down")
            }
            return ["pressed": text("button")]
        }
        guard !text("app").isEmpty else { throw Failure(message: "Explicit app bundle ID required for this XCTest operation") }
        let app = XCUIApplication(bundleIdentifier: text("app"))
        if request.op == "apps.foreground" { return ["app": text("app"), "foreground": app.state == .runningForeground, "state": app.state.rawValue] }
        if request.op == "apps.terminate" { app.terminate(); return ["terminated": text("app")] }
        guard app.state != .notRunning && app.state != .unknown else { throw Failure(message: "Requested app is not running; launch it explicitly first") }
        let activated = app.state != .runningForeground
        if activated { app.activate() }
        guard app.wait(for: .runningForeground, timeout: 10) else { throw Failure(message: "Could not activate explicitly requested app") }
        func report(_ data: [String: Any]) -> [String: Any] {
            var result = data
            result["activated_requested_app"] = activated
            result["app"] = text("app")
            return result
        }
        let frame = app.frame
        func coord(_ x: Double, _ y: Double) throws -> XCUICoordinate {
            guard x.isFinite && y.isFinite && frame.contains(CGPoint(x: x, y: y)) else { throw Failure(message: "Coordinate outside application frame") }
            return app.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0)).withOffset(CGVector(dx: x - frame.minX, dy: y - frame.minY))
        }
        func fingerprint(_ type: XCUIElement.ElementType, _ identifier: String, _ label: String, _ frame: CGRect) -> String {
            let value = "\(type.rawValue)|\(identifier)|\(label)|\(frame)"
            return "qa:" + SHA256.hash(data: Data(value.utf8)).prefix(8).map { String(format: "%02x", $0) }.joined()
        }
        var cachedElements: [XCUIElement]?
        func allElements() -> [XCUIElement] {
            if let existing = cachedElements { return existing }
            let result = app.descendants(matching: .any).allElementsBoundByIndex
            cachedElements = result
            return result
        }
        func target(_ key: String = "ref") throws -> XCUIElement {
            let ref = text(key)
            let identifier = text(key + "_identifier")
            let label = text(key + "_label")
            var query = app.descendants(matching: .any)
            if !identifier.isEmpty { query = query.matching(identifier: identifier) }
            else if !label.isEmpty { query = query.matching(NSPredicate(format: "label == %@", label)) }
            let candidates = identifier.isEmpty && label.isEmpty ? allElements() : query.allElementsBoundByIndex
            let matches = candidates.filter { fingerprint($0.elementType, $0.identifier, $0.label, $0.frame) == ref }
            guard matches.count == 1, matches[0].exists else { throw Failure(message: "Stale or ambiguous ref; take a fresh ui.tree and select a unique ref") }
            return matches[0]
        }
        switch request.op {
        case "ui.tree":
            let elements = allElements()
            let nodes: [[String: Any]] = elements.prefix(1000).map { e in
                let type = e.elementType
                let identifier = e.identifier
                let label = e.label
                let value = String(describing: e.value ?? "")
                let rect = e.frame
                let enabled = e.isEnabled
                let hittable = e.isHittable
                return ["ref": fingerprint(type, identifier, label, rect), "type": type.rawValue, "identifier": identifier, "label": label, "value": value, "enabled": enabled, "hittable": hittable, "rect": ["x": rect.minX, "y": rect.minY, "width": rect.width, "height": rect.height]]
            }
            return report(["elements": nodes, "truncated": elements.count > 1000, "units": "points"])
        case "ui.tap", "ui.double_tap", "ui.long_press":
            let duration = min(10, max(0.05, number("duration_ms", 1000) / 1000))
            if !text("ref").isEmpty {
                let e = try target()
                guard e.isHittable else { throw Failure(message: "Referenced element is not hittable") }
                if request.op == "ui.tap" { e.tap() }
                else if request.op == "ui.double_tap" { e.doubleTap() }
                else { e.press(forDuration: duration) }
            } else {
                let c = try coord(number("x"), number("y"))
                if request.op == "ui.tap" { c.tap() }
                else if request.op == "ui.double_tap" { c.doubleTap() }
                else { c.press(forDuration: duration) }
            }
        case "ui.drag", "ui.swipe":
            var start: XCUICoordinate
            var end: XCUICoordinate
            if !text("from_ref").isEmpty || !text("to_ref").isEmpty {
                let source = try target("from_ref")
                let destination = try target("to_ref")
                guard source.isHittable && destination.isHittable else { throw Failure(message: "Drag endpoints must be hittable") }
                start = source.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
                end = destination.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
            } else if args["x1"] != nil {
                start = try coord(number("x1"), number("y1"))
                end = try coord(number("x2"), number("y2"))
            } else if request.op == "ui.swipe" {
                let x = number("x", frame.midX)
                let y = number("y", frame.midY)
                let distance = number("distance", min(frame.width, frame.height) * 0.35)
                var dx = 0.0, dy = 0.0
                switch text("direction") {
                case "up": dy = -distance
                case "down": dy = distance
                case "left": dx = -distance
                case "right": dx = distance
                default: throw Failure(message: "direction must be up/down/left/right")
                }
                start = try coord(x, y)
                end = try coord(x + dx, y + dy)
            } else { throw Failure(message: "Drag requires paired coordinate or ref endpoints") }
            let seconds = min(10, max(0.001, number("duration_ms", 500) / 1000))
            let movement = hypot(end.screenPoint.x - start.screenPoint.x, end.screenPoint.y - start.screenPoint.y)
            let hold = min(10, max(0, number("hold_ms", request.op == "ui.drag" ? 500 : 0) / 1000))
            start.press(forDuration: hold, thenDragTo: end, withVelocity: XCUIGestureVelocity(rawValue: movement / seconds), thenHoldForDuration: 0)
        case "ui.pinch":
            let scale = number("scale", 1)
            let velocity = number("velocity", scale < 1 ? -1 : 1)
            guard scale > 0 && scale <= 10 && velocity != 0 && abs(velocity) <= 20 else { throw Failure(message: "Pinch requires scale (0,10] and nonzero velocity [-20,20]") }
            let element = text("ref").isEmpty ? app : try target()
            element.pinch(withScale: scale, velocity: velocity)
        case "input.fill":
            let selected: XCUIElement
            if !text("ref").isEmpty { selected = try target() }
            else {
                let types: [XCUIElement.ElementType] = [.textField, .secureTextField, .textView]
                let candidates = allElements().filter { types.contains($0.elementType) && $0.isHittable && $0.isEnabled }
                guard candidates.count == 1 else { throw Failure(message: "input.fill requires a ref when multiple editable fields are visible") }
                selected = candidates[0]
            }
            let kind = selected.elementType
            guard [.textField, .secureTextField, .textView].contains(kind) else { throw Failure(message: "Fill ref must select an editable text field/view") }
            // Descendant indexes change when the keyboard appears. Keep a
            // semantic query so later typing cannot resolve to a keyboard button.
            let identifier = selected.identifier
            let label = selected.label
            let query = app.descendants(matching: kind)
            let matches: XCUIElementQuery
            if !identifier.isEmpty { matches = query.matching(identifier: identifier) }
            else if !label.isEmpty { matches = query.matching(NSPredicate(format: "label == %@", label)) }
            else { matches = query }
            guard matches.count == 1 else { throw Failure(message: "Fill requires a uniquely identifiable editable field") }
            let field = matches.element
            field.tap()
            let value = field.value as? String ?? ""
            let count = value == field.placeholderValue ? 0 : value.count
            if count > 0 { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: count)) }
            field.typeText(text("text") + (truth("submit") ? "\n" : ""))
            if field.elementType != .secureTextField && !truth("submit") {
                let actual = field.value as? String ?? ""
                let expected = text("text")
                guard actual == expected || (expected.isEmpty && actual == field.placeholderValue) else { throw Failure(message: "Fill did not produce expected field value; inspect field/cursor state before retrying") }
            }
        case "input.text":
            app.typeText(text("text") + (truth("submit") ? "\n" : ""))
        default: throw Failure(message: "Unknown native operation: " + request.op)
        }
        return report(["performed": request.op])
    }
}
