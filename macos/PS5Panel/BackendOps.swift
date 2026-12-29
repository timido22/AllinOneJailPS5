import AppKit
import Foundation

extension Backend {

    // ---------------------------------------------------------------- task runner
    func startTask(_ title: String, _ body: @escaping () -> Void) {
        if busy {
            log("Подождите: «\(taskTitle)» ещё выполняется.")
            return
        }
        busy = true
        taskTitle = title
        emit?("busy", ["busy": true, "title": title])
        log("\n=== \(title) ===")
        work.async {
            body()
            DispatchQueue.main.async {
                self.busy = false
                self.taskTitle = ""
                self.emit?("busy", ["busy": false, "title": ""])
                self.refreshStatus()
            }
        }
    }

    func finishOk(_ text: String) { log(text) }

    // ---------------------------------------------------------------- native mode
    func installNative() {
        let server = serverIp, ps5 = ps5Ip
        guard validIPv4(server), validIPv4(ps5) else {
            log("ОШИБКА: не удалось определить LAN-IP этого ПК или введён неверный IP PS5.")
            return
        }
        let helper = p("native/PS5JailbreakServiceMac")
        guard fm.isExecutableFile(atPath: helper) else {
            log("ОШИБКА: в этой сборке нет native-службы macOS (native/PS5JailbreakServiceMac).")
            return
        }
        startTask("Установка: \(NATIVE_LABEL)") {
            if self.nativeServiceState() != "missing" { _ = self.nativeStop() }
            let busy = self.portsBusy()
            if !busy.isEmpty {
                self.log("ОШИБКА: порты \(busy.map(String.init).joined(separator: ", ")) уже заняты другой программой. Остановите её и повторите установку.")
                return
            }
            _ = self.writeNativeConfig(server: server, ps5: ps5)
            self.updateInstance("local") { $0.serverIp = server; $0.ps5Ip = ps5; $0.installed = true }
            for rel in ["native-data/state/web-shared.json", "native-data/ava/consoles", "native-data/ava/peers"] {
                try? self.fm.removeItem(atPath: self.p(rel))
            }
            let (ok, out) = self.nativeInstall(program: helper, root: self.project)
            for l in out.split(separator: "\n") { self.log(String(l)) }
            if !ok {
                var hint = ""
                if let t = try? String(contentsOfFile: self.p("native/logs/launchd.err.log"), encoding: .utf8) { hint = String(t.suffix(600)) }
                self.log("ОШИБКА: установка службы не удалась. \(hint)")
                return
            }
            self.log("\(NATIVE_LABEL) установлена. Локальный DNS: \(server)")
            self.log("PS5Upload: http://\(server):19113")
        }
    }

    func stopNative() {
        startTask("Остановка: \(NATIVE_LABEL)") {
            let (ok, out) = self.nativeStop()
            if !out.isEmpty { self.log(out) }
            if !ok { self.log("ОШИБКА: остановка службы не удалась.") }
        }
    }

    func uninstallNative() {
        startTask("Удаление: \(NATIVE_LABEL)") {
            let (ok, out) = self.nativeUninstall()
            if !out.isEmpty { self.log(out) }
            if !ok { self.log("ОШИБКА: удаление службы не удалось.") }
            self.updateInstance("local") { $0.installed = false }
            self.log("\(NATIVE_LABEL) удалена; downloads/, pkgs/ и native-data/ сохранены.")
        }
    }

    func showNativeLogs() {
        startTask("Журнал") {
            let dir = self.p("native/logs")
            var printed = false
            for name in ["launchd.err.log", "service.log", "engine.out.log", "engine.err.log", "launchd.out.log"] {
                let path = dir + "/" + name
                guard let attrs = try? self.fm.attributesOfItem(atPath: path), (attrs[.size] as? Int ?? 0) > 0 else { continue }
                self.log("--- \(name) ---")
                let text = (try? String(contentsOfFile: path, encoding: .utf8)) ?? ""
                for l in text.suffix(6000).split(separator: "\n").suffix(60) { self.log(String(l)) }
                printed = true
            }
            if !printed { self.log("Журнал: служба macOS ещё не запускалась.") }
        }
    }

    // ---------------------------------------------------------------- ElNino autoloader (PS5:9021)
    func sendAutoloader() {
        let ip = ps5Ip
        guard validIPv4(ip) else { log("ОШИБКА: введите корректный IPv4 PS5."); return }
        let rel = "web/site/payloads/eymenhuda-elninoautoloader.elf"
        let payload = p(rel)
        guard let data = fm.contents(atPath: payload) else { log("ОШИБКА: файл не найден: \(payload)"); return }
        startTask("Установка автозагрузчика") {
            self.log("Отправка eymenhuda-elninoautoloader.elf на \(ip):9021")
            let fd = socket(AF_INET, SOCK_STREAM, 0)
            if fd < 0 { self.log("ОШИБКА: сокет недоступен"); return }
            defer { close(fd) }
            var addr = sockaddr_in()
            addr.sin_family = sa_family_t(AF_INET)
            addr.sin_port = UInt16(9021).bigEndian
            inet_pton(AF_INET, ip, &addr.sin_addr)
            let rc = withUnsafePointer(to: &addr) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
            if rc != 0 {
                self.log("ОШИБКА: не удалось подключиться к \(ip):9021. Сначала запустите ElNino на PS5.")
                return
            }
            var tv = timeval(tv_sec: 5, tv_usec: 0)
            setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
            let sent = data.withUnsafeBytes { send(fd, $0.baseAddress, $0.count, 0) }
            if sent < 0 { self.log("ОШИБКА: отправка не удалась"); return }
            shutdown(fd, SHUT_WR)
            var buf = [UInt8](repeating: 0, count: 4096)
            while recv(fd, &buf, buf.count, 0) > 0 {}
            self.log("Отправлено \(data.count) байт.")
            self.log("На PS5 откроется установщик. Дождитесь окончания кэширования и перезагрузите PS5.")
        }
    }

    // ---------------------------------------------------------------- checks
    func checkPS5() {
        let ip = ps5Ip
        guard validIPv4(ip) else { log("ОШИБКА: введите корректный IPv4 PS5."); return }
        startTask("Проверка PS5") {
            var ok = false
            for port in [8084, 9021] {
                let fd = socket(AF_INET, SOCK_STREAM, 0)
                if fd < 0 { continue }
                var addr = sockaddr_in()
                addr.sin_family = sa_family_t(AF_INET)
                addr.sin_port = UInt16(port).bigEndian
                inet_pton(AF_INET, ip, &addr.sin_addr)
                let rc = withUnsafePointer(to: &addr) {
                    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
                }
                close(fd)
                if rc == 0 { self.log("Порт \(ip):\(port) открыт"); ok = true } else { self.log("Порт \(ip):\(port) закрыт") }
            }
            if !ok { self.log("PS5 пока не отвечает на 8084/9021. Сначала запустите ElNino на PS5.") }
        }
    }

    func checkDockerNow() {
        startTask("Проверка Docker") {
            if let inst = self.instance(self.activeId), inst.kind == "remote" {
                let r = self.remoteDockerReady(inst)
                self.log(r.1)
                return
            }
            let (ok, msg) = self.dockerReady()
            self.log(msg)
            if !ok {
                let (pref, _) = self.composePrefix()
                _ = pref
            }
        }
    }

    // ---------------------------------------------------------------- open URLs
    func openExternal(_ url: String) {
        guard let u = URL(string: url) else { return }
        NSWorkspace.shared.open(u)
    }

    func openPS5Upload() {
        let host = mode == "native" ? (localIPv4()) : serverIp
        guard validIPv4(host) else { log("ОШИБКА: не удалось определить LAN-IP этого ПК."); return }
        openExternal("http://\(host):19113")
    }

    func openGuide() {
        let rels = ["docs/PS5-ElNino-Jailbreak-Guide.pdf", "docs/PS5-ElNino-Jailbreak-Guide.html", "PS5-ElNino-Jailbreak-Guide.pdf",
                    "PS5-ElNino-Jailbreak-Guide.html", "ps5-guide/PS5-ElNino-Jailbreak-Guide.pdf", "ps5-guide/PS5-ElNino-Jailbreak-Guide.html"]
        for rel in rels where fm.fileExists(atPath: p(rel)) {
            NSWorkspace.shared.open(URL(fileURLWithPath: p(rel)))
            return
        }
        log("Руководство: файл руководства не найден рядом с установщиком.")
    }

    func openLogsInBrowser() {
        // /api/logs? keep simple: open the app's log file directory in Finder
        NSWorkspace.shared.open(URL(fileURLWithPath: p("downloads")))
    }

    // ---------------------------------------------------------------- docker local actions
    func dockerInstallLocal() {
        startTask("Установка / запуск (Docker)") {
            let (ok, msg) = self.dockerReady()
            self.log(msg)
            if !ok { self.log("ОШИБКА: Docker Desktop/Engine не запущен. Установите и запустите Docker, затем нажмите «Проверить Docker»."); return }
            guard let (pref, label) = self.composePrefix().0.map({ ($0, self.composePrefix().1) }) else {
                self.log("ОШИБКА: не найден Docker Compose (нужен Docker Compose v2).")
                return
            }
            self.log("Compose: \(label)")
            self.writeEnv(server: self.serverIp, ps5: self.ps5Ip)
            Paths.ensureDir(self.p("downloads")); Paths.ensureDir(self.p("pkgs"))
            let rc = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "up", "-d", "--build"], env: [:])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            var up = false
            for _ in 0..<30 {
                if self.httpOK("http://127.0.0.1/healthz") { up = true; break }
                usleep(1_500_000)
            }
            if !up { self.log("ОШИБКА: сервис не ответил за 45 с"); return }
            self.log("Стек запущен.")
            self.updateInstance("local") { $0.serverIp = self.serverIp; $0.ps5Ip = self.ps5Ip; $0.installed = true }
            self.log("PS5Upload: http://\(self.serverIp):19113")
            self.log("DNS для PS5: \(self.serverIp)")
        }
    }

    func httpOK(_ url: String, timeout: Double = 2) -> Bool {
        let r = Shell.run("/usr/bin/curl", ["-s", "-m", "\(Int(timeout))", "-o", "/dev/null", "-w", "%{http_code}", url], timeout: timeout + 3)
        if let code = Int(r.out.trimmingCharacters(in: .whitespacesAndNewlines)) { return code > 0 && code < 500 }
        return false
    }

    func writeEnv(server: String, ps5: String) {
        let net = server.split(separator: ".").prefix(3).joined(separator: ".") + ".0/24"
        let allow = "\(net),10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
        let comps = loadComponentVersions()
        var tag = comps["ps5upload"] ?? "v14.0.11"
        if tag.hasPrefix("v") { tag.removeFirst() }
        let text = "SERVER_IP=\(server)\nPS5_IP=\(ps5)\nPS5UPLOAD_TAG=\(tag)\nPS5UPLOAD_ALLOW_IP=\(allow)\nPS5_DOWNLOADS_DIR=./downloads\n"
        try? text.write(toFile: p(".env"), atomically: true, encoding: .utf8)
        log("Записан .env")
    }

    @discardableResult
    func runStreaming(_ args: [String], env: [String: String] = [:], cwd: String? = nil) -> Int32 {
        log("$ " + args.joined(separator: " "))
        return Shell.stream(args[0], Array(args.dropFirst()), env: env.isEmpty ? nil : env, cwd: cwd ?? project) { line in
            self.log(line)
        }
    }

    func dockerStopLocal() {
        startTask("Остановка (Docker)") {
            guard let pref = self.composePrefix().0 else { self.log("ОШИБКА: Docker Compose не найден."); return }
            let rc = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "down"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            self.log("Контейнеры остановлены. Данные PS5Upload и сертификат сохранены.")
        }
    }

    func dockerUpdateLocal() {
        guard fm.fileExists(atPath: p(".env")) else { log("ОШИБКА: сервис ещё не установлен: сначала нажмите «Установить / запустить»."); return }
        startTask("Обновление сервиса (Docker)") {
            let (ok, msg) = self.dockerReady()
            self.log(msg)
            if !ok { self.log("ОШИБКА: Docker не запущен."); return }
            guard let pref = self.composePrefix().0 else { self.log("ОШИБКА: Docker Compose не найден."); return }
            self.log("Пересборка образа и перезапуск сервиса (данные сохраняются)…")
            let rc = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "up", "-d", "--build"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            var up = false
            for _ in 0..<30 { if self.httpOK("http://127.0.0.1/healthz") { up = true; break }; usleep(1_500_000) }
            if !up { self.log("ОШИБКА: сервис не ответил за 45 с"); return }
            self.log("Сервис обновлён. .env, volumes, downloads, pkgs и components.json сохранены.")
        }
    }

    func dockerUninstallLocal() {
        startTask("Удаление установки (Docker)") {
            let env = EnvFile.read(self.p(".env"))
            guard let pref = self.composePrefix().0 else { self.log("ОШИБКА: Docker Compose не найден."); return }
            var e: [String: String] = [:]
            for (k, v) in env { e[k] = v }
            if e["SERVER_IP"] == nil { e["SERVER_IP"] = self.serverIp }
            if e["PS5_IP"] == nil { e["PS5_IP"] = self.ps5Ip }
            let rc = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "down", "-v", "--remove-orphans"], env: e)
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            if self.fm.fileExists(atPath: self.p(".env")) {
                try? self.fm.removeItem(atPath: self.p(".env"))
                self.log("Удалён .env")
            }
            if let exe = self.dockerExe() {
                let r = Shell.run(exe, ["image", "rm", "ps5-jailbreak-elnino:local"], timeout: 30)
                self.log(r.out.isEmpty ? "docker image rm rc=\(r.code)" : r.out)
            }
            self.updateInstance("local") { $0.installed = false }
            self.log("Установка удалена. downloads/ и pkgs/ сохранены.")
            self.log("На PS5 удалите приложение ElNino eymenhuda's Fork и верните DNS на автоматический.")
        }
    }

    func librariesLogs() {
        // docker logs of the compose stack
        guard fm.fileExists(atPath: p(".env")) else { log("Журнал: сервис ещё не установлен — показывать нечего."); return }
        startTask("Журнал") {
            guard let pref = self.composePrefix().0 else { self.log("ОШИБКА: Docker Compose не найден."); return }
            _ = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "logs", "--tail", "200"])
        }
    }
}
