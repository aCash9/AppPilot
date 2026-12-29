// Original AppPilot runner. Uses public XCTest/UIKit APIs; no external packages.
import XCTest
import UIKit
import CryptoKit
import Darwin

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
    private struct SessionEnvelope: Decodable {
        let id: String
        let request: Request
    }
    private var sessionDirectory: URL?
    private var requestID: String?
    private var currentPhase = "runner"
    private var phaseSerial = 0
    private var waitProgress: [String: Any]?

    func testCommand() throws {
        continueAfterFailure = false
        let environment = ProcessInfo.processInfo.environment
        if let path = environment["APP_PILOT_SESSION_DIR"] {
            try serve(URL(fileURLWithPath: path, isDirectory: true))
            return
        }
        do {
            guard let encoded = environment["APP_PILOT_REQUEST"], let data = Data(base64Encoded: encoded) else {
                throw Failure(message: "Missing APP_PILOT_REQUEST")
            }
            let request = try JSONDecoder().decode(Request.self, from: data)
            #if targetEnvironment(simulator)
            let result = execute(request)
            #else
            if let token = environment["APP_PILOT_PHONE_SESSION"] {
                try servePhone(token, initial: request)
                return
            }
            let result = try phoneCommand(request)
            #endif
            emit(result)
            if let error = result["error"] as? String { throw Failure(message: error) }
        } catch let error as DecodingError {
            emit(["error": String(describing: error), "code": "driver_error"])
            throw error
        }
    }

    #if !targetEnvironment(simulator)
    // One private, single-use mailbox per wired session. A different request
    // filename for every sequence prevents a retried read from replaying input.
    private struct PhoneEnvelope: Decodable {
        let sequence: Int
        let expires: Double
        let request: Request
    }

    private func servePhone(_ token: String, initial: Request) throws {
        guard UUID(uuidString: token) != nil, initial.op == "phone.observe",
              case let .string(bundle)? = initial.args["app"] else {
            throw Failure(message: "Invalid phone session")
        }
        let manager = FileManager.default
        let directory = manager.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent(token)
        try manager.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? manager.removeItem(at: directory) }
        var request = initial
        var sequence = 0
        while true {
            guard case let .string(app)? = request.args["app"], app == bundle else { return }
            var reply = try phoneCommand(request, mailbox: true)
            reply["sequence"] = sequence
            let output = directory.appendingPathComponent("result.json")
            try JSONSerialization.data(withJSONObject: reply).write(to: output, options: .atomic)
            sequence += 1
            let input = directory.appendingPathComponent("request-\(sequence).json")
            let end = ProcessInfo.processInfo.systemUptime + 210
            while true {
                guard ProcessInfo.processInfo.systemUptime < end else { return }
                RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
                guard let data = try? Data(contentsOf: input),
                      let envelope = try? JSONDecoder().decode(PhoneEnvelope.self, from: data) else { continue }
                // CoreDevice checks the uploaded file even after we decode it.
                // Retire only the previous, already acknowledged request.
                if sequence > 1 {
                    try? manager.removeItem(at: directory.appendingPathComponent("request-\(sequence-1).json"))
                }
                try manager.removeItem(at: output)
                guard envelope.sequence == sequence, envelope.expires >= Date().timeIntervalSince1970,
                      envelope.request.op != "phone.stop" else { return }
                request = envelope.request
                break
            }
        }
    }

    // Ignore small animated regions while waiting for a quiet frame. This
    // heuristic never authorizes input or establishes that loading succeeded.
    private func thumbnail(_ shot: XCUIScreenshot) -> [UInt8]? {
        guard let image = shot.image.cgImage else { return nil }
        var bytes = [UInt8](repeating: 0, count: 32 * 64)
        let ok = bytes.withUnsafeMutableBytes { raw -> Bool in
            guard let context = CGContext(data: raw.baseAddress, width: 32, height: 64, bitsPerComponent: 8,
                    bytesPerRow: 32, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return false }
            context.interpolationQuality = .high
            context.draw(image, in: CGRect(x: 0, y: 0, width: 32, height: 64))
            return true
        }
        return ok ? bytes : nil
    }

    private func phoneCommand(_ request: Request, mailbox: Bool = false) throws -> [String: Any] {
        guard case let .string(bundle)? = request.args["app"], !bundle.isEmpty,
              ["phone.observe", "ui.tap", "ui.swipe", "ui.long_press", "input.text"].contains(request.op)
        else { throw Failure(message: "Invalid physical iPhone request") }
        let target = XCUIApplication(bundleIdentifier: bundle)
        guard target.state == .runningForeground else {
            return ["error": "Bring the selected app to the foreground", "code": "app_not_active"]
        }
        var navigation: Any?
        if request.op != "phone.observe" {
            let result = execute(request)
            if result["error"] != nil { return result }
            navigation = result["navigation"]
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.35))
        }
        guard target.state == .runningForeground else { throw Failure(message: "App left foreground") }
        var shot = XCUIScreen.main.screenshot()
        var quiet = false
        let limit = ProcessInfo.processInfo.systemUptime + 1.6
        while ProcessInfo.processInfo.systemUptime < limit {
            let previous = thumbnail(shot)
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.22))
            guard target.state == .runningForeground else { throw Failure(message: "App left foreground") }
            shot = XCUIScreen.main.screenshot()
            if let a = previous, let b = thumbnail(shot),
               zip(a,b).filter({ abs(Int($0.0)-Int($0.1)) > 12 }).count <= 20 {
                quiet = true
                break
            }
        }
        guard target.state == .runningForeground, let pixels = shot.image.cgImage else {
            throw Failure(message: "Could not verify the app during capture")
        }
        var info: [String: Any] = ["pixel_width": pixels.width, "pixel_height": pixels.height, "scale": shot.image.scale]
        info["navigation"] = navigation
        if mailbox {
            info["quiet"] = quiet
            info["png"] = shot.pngRepresentation.base64EncodedString()
            return info
        }
        let attachment = XCTAttachment(data: shot.pngRepresentation, uniformTypeIdentifier: "public.png")
        attachment.name = "AppPilotFrame.png"
        attachment.lifetime = .keepAlways
        add(attachment)
        return info
    }
    #endif

    // Only static navigation vocabulary crosses the process boundary. Never
    // export field values, search results, arbitrary identifiers or the tree.
    private func landmarks(_ app: XCUIApplication) -> [[String: Any]] {
        guard let snapshot = try? app.snapshot() else { return [] }
        let vocabulary: Set<String> = ["home", "shop", "account", "profile", "search", "cart",
                                       "wallet", "library", "favorites", "debug", "debug settings", "environments",
                                       "back", "close", "help", "support", "settings", "orders"]
        var pending = snapshot.children
        var result: [[String: Any]] = []
        var visited = 0
        while let item = pending.popLast() {
            visited += 1
            guard visited < 2500, result.count < 64 else { return [] }
            if item.elementType == .alert || item.elementType == .sheet || item.elementType == .keyboard { return [] }
            pending.append(contentsOf: item.children)
            let name = item.label.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
            let r = item.frame
            guard vocabulary.contains(name), !r.isEmpty, snapshot.frame.contains(r),
                  [.button, .staticText, .navigationBar, .cell].contains(item.elementType) else { continue }
            result.append(["name": name, "button": item.elementType == .button || item.elementType == .cell,
                           "selected": item.isSelected, "box": [r.minX, r.minY, r.width, r.height]])
        }
        return result
    }



    private func serve(_ directory: URL) throws {
        sessionDirectory = directory
        let requestFile = directory.appendingPathComponent("request.json")
        let stopFile = directory.appendingPathComponent("stop")
        let resultFile = directory.appendingPathComponent("result.json")
        // A restarted test process must never consume a previous process's request.
        let ready = directory.appendingPathComponent("ready")
        let descriptor = open(ready.path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        guard descriptor >= 0 else { throw Failure(message: "XCTest mailbox is unavailable or was already opened") }
        close(descriptor)
        var lastID: String?
        while !FileManager.default.fileExists(atPath: stopFile.path) {
            if !FileManager.default.fileExists(atPath: requestFile.path) {
                // XCTest delivers external app-state changes through this run loop.
                RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.04))
                continue
            }
            let data: Data
            do {
                data = try Data(contentsOf: requestFile)
            } catch let error as NSError where error.domain == NSCocoaErrorDomain && error.code == NSFileReadNoSuchFileError {
                continue
            }
            let envelope = try JSONDecoder().decode(SessionEnvelope.self, from: data)
            if envelope.id == lastID {
                // XCTest delivers external app-state changes through this run loop.
                RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.04))
                continue
            }
            guard !FileManager.default.fileExists(atPath: stopFile.path) else { return }
            lastID = envelope.id
            requestID = envelope.id
            waitProgress = nil
            let result = execute(envelope.request)
            let response = try JSONSerialization.data(withJSONObject: ["id": envelope.id, "result": result])
            try response.write(to: resultFile, options: .atomic)
            requestID = nil
        }
    }

    private func execute(_ request: Request) -> [String: Any] {
        phase("runner")
        do {
            if request.op == "journey" {
                guard let steps = request.steps, !steps.isEmpty, steps.count <= 100 else { throw Failure(message: "Journey requires 1..100 steps") }
                let delays = steps.map { $0.delay_ms ?? 0 }
                guard !steps.contains(where: { $0.op == "journey" }), delays.allSatisfy({ $0 >= 0 && $0 <= 10000 }), delays.reduce(0, +) <= 60000 else { throw Failure(message: "Journey delay/nesting bounds exceeded") }
                var results: [[String: Any]] = []
                for (index, step) in steps.enumerated() {
                    do {
                        if let delay = step.delay_ms, delay > 0 { Thread.sleep(forTimeInterval: Double(delay) / 1000) }
                        let result = try command(step)
                        if result["error"] != nil {
                            return result.merging(["results": results, "failed_index": index]) { _, value in value }
                        }
                        results.append(["index": index, "op": step.op, "result": result])
                    } catch {
                        return ["results": results, "failed_index": index, "error": String(describing: error), "code": "driver_error"]
                    }
                }
                return ["results": results, "completed": results.count]
            }
            let result = try command(request)
            phase("complete")
            return result
        } catch {
            return ["error": String(describing: error), "code": "driver_error"]
        }
    }

    private func sessionProgress() {
        guard let directory = sessionDirectory, let id = requestID else { return }
        var payload: [String: Any] = ["id": id, "phase": currentPhase, "phase_serial": phaseSerial]
        if let progress = waitProgress { payload["wait_progress"] = progress }
        if let data = try? JSONSerialization.data(withJSONObject: payload) {
            try? data.write(to: directory.appendingPathComponent("progress.json"), options: .atomic)
        }
    }

    private func phase(_ name: String) {
        if sessionDirectory != nil {
            currentPhase = name
            phaseSerial += 1
            sessionProgress()
        } else {
            print("APP_PILOT_PHASE:" + name)
            fflush(stdout)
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
        if request.op == "ui.wait" {
            // ui.screen already applies the selector and records source completeness.
            let probe = Request(op: "ui.screen", args: args, steps: nil, delay_ms: nil)
            var attempts = 0
            let deadline = ProcessInfo.processInfo.systemUptime + number("timeout")
            repeat {
                var screen = try command(probe)
                if screen["error"] != nil { return screen }
                attempts += 1
                let nodes = screen["elements"] as? [[String: Any]] ?? []
                let present = nodes.contains { $0["in_viewport"] as? Bool == true }
                let visible = nodes.contains { $0["hittable"] as? Bool == true }
                let complete = screen["inspection_complete"] as? Bool == true
                let met: Bool
                switch text("mode") {
                case "present": met = present
                case "visible": met = visible
                case "absent": met = complete && nodes.isEmpty
                default: throw Failure(message: "Invalid wait mode")
                }
                if sessionDirectory != nil {
                    waitProgress = ["attempts": attempts, "match_count": nodes.count, "inspection_complete": complete,
                                    "in_viewport": present, "hittable": visible]
                    sessionProgress()
                } else {
                    print("APP_PILOT_WAIT: attempts=\(attempts) matches=\(nodes.count) complete=\(complete) present=\(present) visible=\(visible)")
                    fflush(stdout)
                }
                if met {
                    screen["attempts"] = attempts
                    return screen
                }
                Thread.sleep(forTimeInterval: min(number("interval"), max(0, deadline - ProcessInfo.processInfo.systemUptime)))
            } while ProcessInfo.processInfo.systemUptime < deadline
            throw Failure(message: "Wait deadline expired")
        }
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
        phase("app_activation")
        let app = XCUIApplication(bundleIdentifier: text("app"))
        if request.op == "apps.foreground" {
            let state = app.state
            return ["app": text("app"), "foreground": state == .runningForeground, "state": state.rawValue]
        }
        if request.op == "ui.landmark" {
            guard app.state == .runningForeground, !text("text").isEmpty else { return ["visible": false] }
            let query = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", text("text")))
            return ["visible": query.count == 1 && query.firstMatch.isHittable]
        }
        if request.op == "apps.terminate" { app.terminate(); return ["terminated": text("app")] }
        var state = app.state
        if state == .notRunning || state == .unknown {
            // A simctl launch may precede delivery of XCTest's process notification.
            _ = app.wait(for: .runningForeground, timeout: 1)
            state = app.state
            if state == .notRunning || state == .unknown {
                let unknown = state == .unknown
                return ["error": unknown ? "XCTest could not determine app state" : "XCTest reports the app is not running",
                        "code": unknown ? "app_state_unknown" : "app_not_running",
                        "app": text("app"), "state": state.rawValue, "action": "not_attempted"]
            }
        }
        if request.op == "ui.transition" && app.state != .runningForeground {
            return ["verified": false, "action": "not_attempted", "reason": "app_not_active"]
        }
        let activated = app.state != .runningForeground
        #if targetEnvironment(simulator)
        if activated { app.activate() }
        #else
        guard !activated else { throw Failure(message: "Physical target lost foreground") }
        #endif
        guard app.wait(for: .runningForeground, timeout: 10) else { throw Failure(message: "Could not activate explicitly requested app") }
        func report(_ data: [String: Any]) -> [String: Any] {
            var result = data
            result["activated_requested_app"] = activated
            result["app"] = text("app")
            return result
        }
        if request.op == "ui.transition" {
            phase("lookup")
            func unique(_ key: String) -> XCUIElement? {
                let identifier = text(key + "_identifier")
                let label = text(key + "_text")
                guard !identifier.isEmpty || !label.isEmpty else { return nil }
                let predicate = identifier.isEmpty
                    ? NSPredicate(format: "label == %@", label)
                    : NSPredicate(format: "identifier == %@", identifier)
                let matches = app.descendants(matching: .any).matching(predicate)
                guard matches.count == 1, matches.firstMatch.isHittable else { return nil }
                return matches.firstMatch
            }
            func outcome(_ verified: Bool, _ action: String, _ reason: String) -> [String: Any] {
                return report(["verified": verified, "action": action, "reason": reason])
            }
            guard let target = unique("target"), target.isEnabled, unique("start") != nil else {
                return outcome(false, "not_attempted", "starting_landmark_or_target_unavailable")
            }
            let destinationID = text("expected_identifier")
            let destinationLabel = text("expected_text")
            guard !destinationID.isEmpty || !destinationLabel.isEmpty else {
                return outcome(false, "not_attempted", "destination_selector_missing")
            }
            let destination = app.descendants(matching: .any).matching(destinationID.isEmpty
                ? NSPredicate(format: "label == %@", destinationLabel)
                : NSPredicate(format: "identifier == %@", destinationID))
            guard destination.count == 0 else {
                return outcome(false, "not_attempted", "destination_already_present_or_ambiguous")
            }
            phase("action")
            target.tap()
            let deadline = ProcessInfo.processInfo.systemUptime + number("timeout_ms") / 1000
            phase("transition_destination")
            repeat {
                let found = unique("expected") != nil
                guard ProcessInfo.processInfo.systemUptime < deadline else { break }
                if found {
                    return outcome(true, "tapped", "destination_verified")
                }
                Thread.sleep(forTimeInterval: min(0.2, max(0, deadline - ProcessInfo.processInfo.systemUptime)))
            } while ProcessInfo.processInfo.systemUptime < deadline
            return outcome(false, "tapped", "destination_unverified")
        }
        func fingerprint(_ type: XCUIElement.ElementType, _ identifier: String, _ label: String, _ frame: CGRect) -> String {
            let value = "\(type.rawValue)|\(identifier)|\(label)|\(frame)"
            return "qa:" + SHA256.hash(data: Data(value.utf8)).prefix(8).map { String(format: "%02x", $0) }.joined()
        }
        if request.op == "ui.screen" || request.op == "ui.tree" {
            let started = ProcessInfo.processInfo.systemUptime
            let full = request.op == "ui.tree"
            let wanted = full ? "" : text("identifier")
            let search = full ? "" : text("text")
            let wantedRef = full ? "" : text("ref")
            let scrollTypes: Set<XCUIElement.ElementType> = [.scrollView, .table, .collectionView, .webView]
            let containerTypes: Set<XCUIElement.ElementType> = [.application, .window, .other, .group]
            func matchesText(_ label: String, _ value: String) -> Bool {
                search.isEmpty || [label, value].contains { truth("exact") ? $0 == search : $0.contains(search) }
            }
            func node(_ attrs: any XCUIElementAttributes, rect: CGRect, outputRect: CGRect, inViewport: Bool) -> [String: Any] {
                let values = [outputRect.minX, outputRect.minY, outputRect.width, outputRect.height]
                let bounds: Any = values.allSatisfy { $0.isFinite }
                    ? ["x": outputRect.minX, "y": outputRect.minY, "width": outputRect.width, "height": outputRect.height] as Any : NSNull()
                return ["ref": fingerprint(attrs.elementType, attrs.identifier, attrs.label, rect),
                        "type": attrs.elementType.rawValue, "identifier": attrs.identifier, "label": attrs.label,
                        "value": String(describing: attrs.value ?? ""), "enabled": attrs.isEnabled,
                        "scrollable": scrollTypes.contains(attrs.elementType), "rect": bounds, "in_viewport": inViewport]
            }
            func inspection(_ nodes: [[String: Any]], truncated: Bool, complete: Bool, inspected: Int, source: String) -> [String: Any] {
                report(["scope": full ? "hierarchy" : "viewport", "elements": nodes, "truncated": truncated,
                        "inspection_complete": complete && !truncated && inspected > 0, "inspected_count": inspected, "units": "points", "visibility_source": source,
                        "collection_ms": Int((ProcessInfo.processInfo.systemUptime - started) * 1000)])
            }
            if !wanted.isEmpty {
                phase("lookup")
                let matches = app.descendants(matching: .any).matching(identifier: wanted)
                let candidate = matches.firstMatch
                if matches.count == 1 && candidate.isHittable {
                    let snapshot = try candidate.snapshot()
                    let rect = snapshot.frame
                    let clipped = rect.intersection(app.frame)
                    if !rect.isEmpty && !rect.isInfinite && !clipped.isEmpty
                        && matchesText(snapshot.label, String(describing: snapshot.value ?? "")) {
                        var item = node(snapshot, rect: rect, outputRect: clipped, inViewport: true)
                        if wantedRef.isEmpty || item["ref"] as? String == wantedRef {
                            item["hittable"] = true
                            return inspection([item], truncated: false, complete: true, inspected: 1, source: "XCTest hit testing; unique identifier")
                        }
                    }
                }
            }
            phase("snapshot")
            // One immutable snapshot, never a live property/hit-test query per node.
            // This synchronous Apple API is bounded by the host's phase watchdog.
            let snapshot = try app.snapshot()
            phase("traversal")
            let traversalStarted = ProcessInfo.processInfo.systemUptime
            var nodes: [[String: Any]] = []
            var visited = 0
            var truncated = false
            // Iterative DFS avoids a stack overflow on deeply nested app layouts.
            var pending: [(element: any XCUIElementSnapshot, clip: CGRect)] = snapshot.children.reversed().map { ($0, snapshot.frame) }
            while !pending.isEmpty {
                if visited >= (full ? 20000 : 5000) || nodes.count >= (full ? 1000 : 256)
                    || ProcessInfo.processInfo.systemUptime - traversalStarted >= 15 {
                    truncated = true
                    break
                }
                let (element, clip) = pending.removeLast()
                visited += 1
                let type = element.elementType
                let rect = element.frame
                let intersection = rect.intersection(clip)
                let hasBounds = !rect.isEmpty && !rect.isInfinite
                let inViewport = hasBounds && !intersection.isEmpty
                let clipsChildren = hasBounds && (scrollTypes.contains(type) || type == .window)
                if !full && clipsChildren && intersection.isEmpty { continue }
                if full || (inViewport && (wanted.isEmpty || element.identifier == wanted)
                    && (scrollTypes.contains(type) || !containerTypes.contains(type) || !element.label.isEmpty || !element.identifier.isEmpty)
                    && matchesText(element.label, String(describing: element.value ?? ""))) {
                    var item = node(element, rect: rect, outputRect: full ? rect : intersection, inViewport: inViewport)
                    if !inViewport { item["visible"] = false }
                    if wantedRef.isEmpty || item["ref"] as? String == wantedRef { nodes.append(item) }
                }
                for child in element.children.reversed() {
                    pending.append((child, clipsChildren ? intersection : clip))
                }
            }
            if !full && (!search.isEmpty || !wanted.isEmpty || !wantedRef.isEmpty), nodes.count == 1, !truncated {
                let item = nodes[0]
                let identifier = item["identifier"] as? String ?? ""
                let label = item["label"] as? String ?? ""
                if !identifier.isEmpty || !label.isEmpty {
                    phase("lookup")
                    let predicate = identifier.isEmpty ? NSPredicate(format: "label == %@", label)
                        : NSPredicate(format: "identifier == %@", identifier)
                    let matches = app.descendants(matching: .any).matching(predicate)
                    let candidate = matches.firstMatch
                    if matches.count == 1 && candidate.isHittable
                        && fingerprint(candidate.elementType, candidate.identifier, candidate.label, candidate.frame) == item["ref"] as? String {
                        nodes[0]["hittable"] = true
                    }
                }
            }
            return inspection(nodes, truncated: truncated, complete: visited > 0, inspected: visited,
                              source: "XCTest snapshot frames clipped to viewport; occlusion unknown, off-screen nodes retained only in hierarchy mode")
        }
        let frame = app.frame
        func coord(_ x: Double, _ y: Double) throws -> XCUICoordinate {
            guard x.isFinite && y.isFinite && frame.contains(CGPoint(x: x, y: y)) else { throw Failure(message: "Coordinate outside application frame") }
            return app.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0)).withOffset(CGVector(dx: x - frame.minX, dy: y - frame.minY))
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
            let kind = XCUIElement.ElementType(rawValue: UInt(number(key + "_type"))) ?? .any
            var query = app.descendants(matching: kind)
            if !identifier.isEmpty { query = query.matching(NSPredicate(format: "identifier == %@", identifier)) }
            if key == "ref" && truth("resolved_unique_ref") && !identifier.isEmpty && kind != .any {
                guard query.count == 1 else { throw Failure(message: "Semantic target is no longer unique") }
                return query.firstMatch
            }
            if identifier.isEmpty && !label.isEmpty { query = query.matching(NSPredicate(format: "label == %@", label)) }
            let candidates = kind == .any && identifier.isEmpty && label.isEmpty ? allElements() : query.allElementsBoundByIndex
            let matches = candidates.filter { fingerprint($0.elementType, $0.identifier, $0.label, $0.frame) == ref }
            guard matches.count == 1, matches[0].exists else { throw Failure(message: "Stale or ambiguous ref; take a fresh ui.tree and select a unique ref") }
            return matches[0]
        }
        switch request.op {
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
                if request.op == "ui.tap" {
                    let before = landmarks(app)
                    guard app.state == .runningForeground else { throw Failure(message: "App lost foreground") }
                    c.tap()
                    if !before.isEmpty && app.state == .runningForeground {
                        return report(["performed": request.op, "navigation": ["before": before, "after": landmarks(app)]])
                    }
                }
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
                let distance = number("distance", min(frame.width, frame.height) * 0.35)
                var dx = 0.0, dy = 0.0
                switch text("direction") {
                case "up": dy = -distance
                case "down": dy = distance
                case "left": dx = -distance
                case "right": dx = distance
                default: throw Failure(message: "direction must be up/down/left/right")
                }
                // Keep the existing center start when it fits; center a longer
                // stroke on its axis when the implicit endpoint would be outside.
                let centerFits = frame.contains(CGPoint(x: frame.midX + dx, y: frame.midY + dy))
                let x = number("x", centerFits ? frame.midX : frame.midX - dx / 2)
                let y = number("y", centerFits ? frame.midY : frame.midY - dy / 2)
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
            var timings: [String: Int] = [:]
            var phaseStart = ProcessInfo.processInfo.systemUptime
            func mark(_ name: String) {
                let now = ProcessInfo.processInfo.systemUptime
                timings[name] = Int((now - phaseStart) * 1000)
                phaseStart = now
            }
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
            mark("resolve")
            field.tap()
            mark("focus")
            let value = field.value as? String ?? ""
            let count = value == field.placeholderValue ? 0 : value.count
            if count > 0 { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: count)) }
            mark("clear")
            field.typeText(text("text") + (truth("submit") ? "\n" : ""))
            mark("type")
            if field.elementType != .secureTextField && !truth("submit") {
                let actual = field.value as? String ?? ""
                let expected = text("text")
                guard actual == expected || (expected.isEmpty && actual == field.placeholderValue) else { throw Failure(message: "Fill produced an unexpected field value; stop typing, leave the field unsubmitted and inspect its state") }
            }
            mark("verify")
            return report(["performed": request.op, "timing_ms": timings])
        case "input.text":
            app.typeText(text("text") + (truth("submit") ? "\n" : ""))
        default: throw Failure(message: "Unknown native operation: " + request.op)
        }
        return report(["performed": request.op])
    }
}
