import Foundation

/// Result of a finished process.
struct CmdResult {
    let code: Int32
    let out: String
}

/// Small process helper: synchronous capture, shell one-liners and line streaming.
enum Shell {
    static let extraPath = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

    static func environment(_ extra: [String: String]? = nil) -> [String: String] {
        var e = ProcessInfo.processInfo.environment
        var parts = (e["PATH"] ?? "").split(separator: ":").map(String.init)
        for p in extraPath.split(separator: ":") where !parts.contains(String(p)) { parts.append(String(p)) }
        e["PATH"] = parts.joined(separator: ":")
        if let extra { for (k, v) in extra { e[k] = v } }
        return e
    }

    static func which(_ name: String) -> String? {
        for dir in (environment()["PATH"] ?? "").split(separator: ":") {
            let p = dir + "/" + name
            if FileManager.default.isExecutableFile(atPath: p) { return p }
        }
        return nil
    }

    static func run(_ exe: String, _ args: [String], env: [String: String]? = nil, cwd: String? = nil,
                    timeout: Double = 60, stdin: Data? = nil) -> CmdResult {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.environment = environment(env)
        if let cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd) }
        let pipe = Pipe()
        let inPipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.standardInput = inPipe
        do { try p.run() } catch { return CmdResult(code: 127, out: "\(exe): \(error.localizedDescription)") }
        let reader = pipe.fileHandleForReading
        let done = DispatchSemaphore(value: 0)
        var outData = Data()
        let q = DispatchQueue(label: "ps5panel.read")
        q.async {
            outData = reader.readDataToEndOfFile()
            done.signal()
        }
        if let stdin { inPipe.fileHandleForWriting.write(stdin) }
        try? inPipe.fileHandleForWriting.close()
        if timeout > 0 && done.wait(timeout: .now() + timeout) == .timedOut {
            p.terminate()
            _ = done.wait(timeout: .now() + 3)
            let text = String(data: outData, encoding: .utf8) ?? ""
            return CmdResult(code: 124, out: text + "\n(таймаут \(Int(timeout)) с)")
        }
        p.waitUntilExit()
        let text = String(data: outData, encoding: .utf8) ?? ""
        return CmdResult(code: p.terminationStatus, out: text.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    static func runShell(_ cmd: String, timeout: Double = 60) -> CmdResult {
        run("/bin/sh", ["-c", cmd], timeout: timeout)
    }

    /// Run and forward every output line; returns exit status.
    static func stream(_ exe: String, _ args: [String], env: [String: String]? = nil, cwd: String? = nil,
                       onLine: @escaping (String) -> Void) -> Int32 {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.environment = environment(env)
        if let cwd { p.currentDirectoryURL = URL(fileURLWithPath: cwd) }
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        do { try p.run() } catch {
            onLine("\(exe): \(error.localizedDescription)")
            return 127
        }
        let reader = pipe.fileHandleForReading
        var buffer = Data()
        while true {
            let chunk = reader.availableData
            if chunk.isEmpty { break }
            buffer.append(chunk)
            while let nl = buffer.firstIndex(of: 0x0A) {
                let line = buffer.prefix(upTo: nl)
                buffer.removeSubrange(buffer.startIndex...nl)
                onLine(String(data: line, encoding: .utf8) ?? "")
            }
        }
        if !buffer.isEmpty { onLine(String(data: buffer, encoding: .utf8) ?? "") }
        p.waitUntilExit()
        return p.terminationStatus
    }
}

/// Locations shared by the panel (same files the Tk installer used).
enum Paths {
    static let projectRoot: String = resolveProjectRoot()
    static let configDir: String = resolveConfigDir()

    static func resolveConfigDir() -> String {
        let env = ProcessInfo.processInfo.environment
        if let x = env["XDG_CONFIG_HOME"], !x.isEmpty {
            return x + "/ps5-jailbreak"
        }
        return (env["HOME"] ?? NSHomeDirectory()) + "/.config/ps5-jailbreak"
    }

    static func resolveProjectRoot() -> String {
        let fm = FileManager.default
        func valid(_ d: String) -> Bool { fm.fileExists(atPath: d + "/docker-compose.user.yml") }
        var cands: [String] = []
        if let e = ProcessInfo.processInfo.environment["PS5_PANEL_PROJECT"], !e.isEmpty { cands.append(e) }
        // also accept a project folder placed inside the .app (Resources/app) or next to it
        cands.append(Bundle.main.resourceURL?.appendingPathComponent("app").path ?? "")
        var b = Bundle.main.bundleURL
        for _ in 0..<4 { cands.append(b.path); b = b.deletingLastPathComponent() }
        cands.append(fm.currentDirectoryPath)
        for c in cands where valid(c) { return c }
        return cands.first ?? fm.currentDirectoryPath
    }

    static func ensureDir(_ path: String) {
        try? FileManager.default.createDirectory(atPath: path, withIntermediateDirectories: true)
    }

    static func readJSON(_ path: String) -> [String: Any]? {
        guard let data = FileManager.default.contents(atPath: path),
              let obj = try? JSONSerialization.jsonObject(with: data) else { return nil }
        return obj as? [String: Any]
    }

    @discardableResult
    static func writeJSON(_ path: String, _ obj: Any) -> Bool {
        ensureDir((path as NSString).deletingLastPathComponent)
        guard let data = try? JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys]) else { return false }
        var d = data; d.append(0x0A)
        return (try? d.write(to: URL(fileURLWithPath: path), options: .atomic)) != nil
    }
}

/// Parses "KEY=VALUE" env files (only what the panel needs).
enum EnvFile {
    static func read(_ path: String) -> [String: String] {
        var data: [String: String] = [:]
        guard let text = try? String(contentsOfFile: path, encoding: .utf8) else { return data }
        for raw in text.split(separator: "\n") {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty || line.hasPrefix("#") { continue }
            guard let eq = line.firstIndex(of: "=") else { continue }
            let key = String(line[..<eq]).trimmingCharacters(in: .whitespaces)
            var value = String(line[line.index(after: eq)...]).trimmingCharacters(in: .whitespaces)
            value = value.trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
            data[key] = value
        }
        return data
    }
}

func validIPv4(_ value: String) -> Bool {
    let parts = value.split(separator: ".", omittingEmptySubsequences: false)
    if parts.count != 4 { return false }
    for p in parts {
        guard let n = Int(p), n >= 0, n <= 255, String(n) == p || (p.count > 1 && p.first != "0") else { return false }
    }
    return true
}

/// This Mac's LAN address (same UDP-connect trick as the Tk installer).
func localIPv4() -> String {
    for target in ["8.8.8.8", "1.1.1.1"] {
        let fd = socket(AF_INET, SOCK_DGRAM, 0)
        if fd < 0 { continue }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UInt16(80).bigEndian
        if inet_pton(AF_INET, target, &addr.sin_addr) == 1 {
            let rc = withUnsafePointer(to: &addr) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
            if rc == 0 {
                var out = sockaddr_in()
                var len = socklen_t(MemoryLayout<sockaddr_in>.size)
                let rc2 = withUnsafeMutablePointer(to: &out) {
                    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                        getsockname(fd, $0, &len)
                    }
                }
                if rc2 == 0 {
                    var buf = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
                    inet_ntop(AF_INET, &out.sin_addr, &buf, socklen_t(INET_ADDRSTRLEN))
                    let ip = String(cString: buf)
                    if !ip.isEmpty && !ip.hasPrefix("127.") { return ip }
                }
            }
        }
    }
    return "192.168.1.50"
}
