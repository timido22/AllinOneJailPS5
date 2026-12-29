import Foundation

extension Backend {

    // ---------------------------------------------------------------- docker
    func dockerExe() -> String? { Shell.which("docker") }

    func dockerReady() -> (Bool, String) {
        guard let exe = dockerExe() else { return (false, "Docker не найден в PATH") }
        let r = Shell.run(exe, ["info", "--format", "{{.ServerVersion}}"], timeout: 12)
        if r.code != 0 { return (false, "Docker установлен, но daemon не запущен (откройте Docker Desktop)") }
        let last = r.out.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.last ?? ""
        return (true, "Docker \(last.isEmpty ? "работает" : last)")
    }

    func composePrefix() -> ([String]?, String) {
        guard let exe = dockerExe() else { return (nil, "Docker не найден") }
        if Shell.run(exe, ["compose", "version"], timeout: 10).code == 0 { return ([exe, "compose"], "docker compose") }
        if let dc = Shell.which("docker-compose"), Shell.run(dc, ["version"], timeout: 10).code == 0 { return ([dc], "docker-compose") }
        return (nil, "Docker Compose не найден")
    }

    // ---------------------------------------------------------------- native (LaunchAgent)
    func plistPath() -> String { NSHomeDirectory() + "/Library/LaunchAgents/\(LAUNCH_AGENT_LABEL).plist" }

    func nativeServiceState() -> String {
        let path = plistPath()
        if !fm.fileExists(atPath: path) { return "missing" }
        let r = Shell.run("/bin/launchctl", ["print", "gui/\(getuid())/\(LAUNCH_AGENT_LABEL)"], timeout: 10)
        return r.code == 0 ? "running" : "stopped"
    }

    func portOpen(_ port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        if fd < 0 { return false }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UInt16(port).bigEndian
        inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr)
        let rc = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return rc == 0
    }

    func portsBusy() -> [Int] {
        var busy: [Int] = []
        for p in [53, 80, 443, 19113] {
            if portOpen(p) { busy.append(p); continue }
            if p == 53 {
                let fd = socket(AF_INET, SOCK_DGRAM, 0)
                if fd >= 0 {
                    var addr = sockaddr_in()
                    addr.sin_family = sa_family_t(AF_INET)
                    addr.sin_port = UInt16(53).bigEndian
                    addr.sin_addr.s_addr = INADDR_ANY
                    let rc = withUnsafePointer(to: &addr) {
                        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                            bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                        }
                    }
                    if rc != 0 { busy.append(53) }
                    close(fd)
                }
            }
        }
        return Array(Set(busy)).sorted()
    }

    func renderPlist(program: String, root: String, logDir: String) -> String {
        let esc: (String) -> String = { s in
            s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
        }
        return """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>Label</key><string>\(LAUNCH_AGENT_LABEL)</string>
            <key>ProgramArguments</key><array><string>\(esc(program))</string></array>
            <key>WorkingDirectory</key><string>\(esc(root))</string>
            <key>RunAtLoad</key><true/>
            <key>KeepAlive</key><true/>
            <key>ProcessType</key><string>Background</string>
            <key>StandardOutPath</key><string>\(esc(logDir + "/launchd.out.log"))</string>
            <key>StandardErrorPath</key><string>\(esc(logDir + "/launchd.err.log"))</string>
            <key>EnvironmentVariables</key>
            <dict><key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
        </dict>
        </plist>
        """
    }

    func targetDomain() -> String { "gui/\(getuid())/\(LAUNCH_AGENT_LABEL)" }

    func nativeInstall(program: String, root: String, timeout: Double = 12) -> (Bool, String) {
        let logDir = root + "/native/logs"
        Paths.ensureDir(logDir)
        let plist = plistPath()
        Paths.ensureDir((plist as NSString).deletingLastPathComponent)
        let text = renderPlist(program: program, root: root, logDir: logDir)
        let tmp = plist + ".tmp"
        do { try text.write(toFile: tmp, atomically: true, encoding: .utf8) } catch { return (false, "\(error)") }
        _ = Shell.run("/bin/chmod", ["644", tmp])
        _ = Shell.run("/bin/mv", ["-f", tmp, plist])
        if fm.fileExists(atPath: "/usr/bin/plutil") {
            let lint = Shell.run("/usr/bin/plutil", ["-lint", plist])
            if lint.code != 0 { return (false, "plutil: \(lint.out)") }
        }
        _ = Shell.run("/bin/launchctl", ["bootout", targetDomain()], timeout: 15)
        usleep(300_000)
        let boot = Shell.run("/bin/launchctl", ["bootstrap", "gui/\(getuid())", plist], timeout: 15)
        if boot.code != 0 { return (false, boot.out.isEmpty ? "launchctl bootstrap failed" : boot.out) }
        _ = Shell.run("/bin/launchctl", ["kickstart", "-k", targetDomain()], timeout: 15)
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if nativeServiceState() == "running" && (portOpen(19113) || portOpen(80)) { return (true, "Служба macOS запущена") }
            usleep(300_000)
        }
        var tail = ""
        if let t = try? String(contentsOfFile: logDir + "/launchd.err.log", encoding: .utf8) { tail = String(t.suffix(500)).trimmingCharacters(in: .whitespacesAndNewlines) }
        if nativeServiceState() == "running" { return (true, "Служба macOS запущена") }
        return (false, tail.isEmpty ? "Служба не ответила за отведённое время" : tail)
    }

    func nativeStop(timeout: Double = 8) -> (Bool, String) {
        if nativeServiceState() != "running" { return (true, "Служба уже остановлена") }
        let r = Shell.run("/bin/launchctl", ["bootout", targetDomain()], timeout: 15)
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline && nativeServiceState() == "running" { usleep(300_000) }
        while Date() < deadline && [53, 80, 443, 19113].contains(where: { portOpen($0) }) { usleep(300_000) }
        if nativeServiceState() == "running" { return (false, r.out.isEmpty ? "Не удалось остановить службу" : r.out) }
        return (true, "Служба остановлена")
    }

    func nativeUninstall() -> (Bool, String) {
        _ = nativeStop()
        let plist = plistPath()
        if fm.fileExists(atPath: plist) {
            do { try fm.removeItem(atPath: plist) } catch { return (false, "\(error)") }
        }
        return (true, "Служба macOS удалена")
    }

    func nativeConfigPath() -> String { p("native/native-config.json") }

    func readNativeConfig() -> [String: Any] { Paths.readJSON(nativeConfigPath()) ?? [:] }

    func writeNativeConfig(server: String, ps5: String) -> Bool {
        let env = EnvFile.read(p(".env"))
        var data: [String: Any] = [
            "server_ip": server,
            "ps5_ip": ps5,
            "upstream_dns_1": env["UPSTREAM_DNS_1"] ?? "1.1.1.1",
            "upstream_dns_2": env["UPSTREAM_DNS_2"] ?? "8.8.8.8",
        ]
        // the native service inherits nothing from our environment: pass the CA bundle explicitly
        if let bundle = ProcessInfo.processInfo.environment["SSL_CERT_FILE"], fm.fileExists(atPath: bundle) {
            data["ssl_cert_file"] = bundle
        } else if fm.fileExists(atPath: "/etc/ssl/cert.pem") {
            data["ssl_cert_file"] = "/etc/ssl/cert.pem"
        }
        return Paths.writeJSON(nativeConfigPath(), data)
    }

    // ---------------------------------------------------------------- refresh
    func refreshStatus(forceDocker: Bool = false) {
        work.async {
            let inst = self.active
            var result: [String: Any] = [:]
            // native
            let nstate = self.nativeServiceState()
            self.nativeState = nstate
            result["native"] = nstate
            // docker (local or remote lightweight probe)
            if self.mode == "docker" {
                if inst.kind == "remote" {
                    result["docker"] = ["found": true, "ok": self.dockerState.ok, "msg": self.dockerState.msg]
                    result["service"] = inst.installed ? (self.dockerState.ok ? "running" : "stopped") : "not_installed"
                } else {
                    let (ok, msg) = self.dockerReady()
                    self.dockerState = (self.dockerExe() != nil, ok, msg)
                    result["docker"] = ["found": self.dockerExe() != nil, "ok": ok, "msg": msg]
                    let installed = self.fm.fileExists(atPath: self.p(".env"))
                    let running = installed && self.portOpen(19113)
                    self.serviceRunning = running
                    self.serviceState = !installed ? "not_installed" : (running ? "running" : "stopped")
                    result["service"] = self.serviceState
                }
            } else {
                self.serviceState = self.mode == "native" ? (nstate == "running" ? "running" : "not_installed") : self.serviceState
            }
            _ = forceDocker
            DispatchQueue.main.async { self.emit?("status", result) }
        }
    }
}
