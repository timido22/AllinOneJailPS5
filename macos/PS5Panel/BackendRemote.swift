import Foundation
import CommonCrypto

extension Backend {

    // ---------------------------------------------------------------- SSH primitives (system /usr/bin/ssh + scp + sshpass-less)
    // Key auth: ssh directly. Password auth: ssh uses SSH_ASKPASS helper with our own script (no sshpass needed).

    func sshArgs(_ inst: Instance, password: String, remoteCommand: String? = nil) -> [String] {
        var a = ["-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=20", "-o", "BatchMode=no", "-p", String(inst.port)]
        if inst.keyPath.isEmpty {
            a += ["-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no"]
        } else {
            a += ["-i", (inst.keyPath as NSString).expandingTildeInPath, "-o", "IdentitiesOnly=yes"]
        }
        a.append("\(inst.user)@\(inst.host)")
        if let remoteCommand { a.append(remoteCommand) }
        _ = password
        return a
    }

    /// Returns path of a temporary askpass script that prints the password from the environment.
    func askpassEnv(password: String) -> [String: String] {
        let script = "#!/bin/sh\nprintf '%s\\n' \"$PS5PANEL_SSH_PASSWORD\"\n"
        let path = NSTemporaryDirectory() + "ps5panel-askpass-\(getuid()).sh"
        try? script.write(toFile: path, atomically: true, encoding: .utf8)
        _ = Shell.run("/bin/chmod", ["700", path])
        return ["SSH_ASKPASS": path, "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": "ps5panel", "PS5PANEL_SSH_PASSWORD": password]
    }

    func sshExec(_ inst: Instance, password: String, command: String, timeout: Double = 120) -> CmdResult {
        let env = inst.keyPath.isEmpty ? askpassEnv(password: password) : [:]
        var args = sshArgs(inst, password: password)
        args.append(command)
        return Shell.run("/usr/bin/ssh", args, env: env, timeout: timeout)
    }

    func scpUpload(_ inst: Instance, password: String, local: String, remote: String, timeout: Double = 600) -> CmdResult {
        var a = ["-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=20", "-P", String(inst.port)]
        if inst.keyPath.isEmpty {
            a += ["-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no"]
        } else {
            a += ["-i", (inst.keyPath as NSString).expandingTildeInPath, "-o", "IdentitiesOnly=yes"]
        }
        a.append(local)
        a.append("\(inst.user)@\(inst.host):\(remote)")
        let env = inst.keyPath.isEmpty ? askpassEnv(password: password) : [:]
        return Shell.run("/usr/bin/scp", a, env: env, timeout: timeout)
    }

    func passwordFor(_ inst: Instance) -> String {
        if let p = remotePasswords[inst.id], !p.isEmpty { return p }
        // keychain lookup (the Tk installer's "Запомнить SSH-пароль")
        let r = Shell.run("/usr/bin/security", ["find-generic-password", "-s", "PS5Jailbreak", "-a", inst.id, "-w"], timeout: 10)
        if r.code == 0, !r.out.isEmpty { remotePasswords[inst.id] = r.out; return r.out }
        return ""
    }

    // ---------------------------------------------------------------- remote docker check
    func remoteDockerReady(_ inst: Instance) -> (Bool, String) {
        guard !inst.host.isEmpty else { return (false, "Не указан SSH-хост удалённого сервера.") }
        let pw = passwordFor(inst)
        if inst.keyPath.isEmpty && pw.isEmpty { return (false, "Удалённый сервер — нужен SSH-пароль") }
        let r = sshExec(inst, password: pw, command: "docker version --format '{{.Server.Version}}'", timeout: 30)
        if r.code != 0 { return (false, "Удалённый Docker недоступен: \(r.out)") }
        let r2 = sshExec(inst, password: pw, command: "docker compose version", timeout: 30)
        if r2.code != 0 { return (false, "Удалённый Docker Compose недоступен: \(r2.out)") }
        return (true, "Удалённый Docker \(r.out) / \(r2.out)")
    }

    // ---------------------------------------------------------------- remote helpers
    func remotePath(_ inst: Instance, _ rel: String) -> String {
        return inst.remoteDir.hasSuffix("/") ? inst.remoteDir + rel : inst.remoteDir + "/" + rel
    }

    func remoteUpload(_ inst: Instance, local: String, rel: String) throws {
        let pw = passwordFor(inst)
        let dir = (remotePath(inst, rel) as NSString).deletingLastPathComponent
        let mk = sshExec(inst, password: pw, command: "mkdir -p " + shQuote(dir), timeout: 30)
        if mk.code != 0 { throw NSError(domain: "ssh", code: Int(mk.code), userInfo: [NSLocalizedDescriptionKey: mk.out]) }
        let r = scpUpload(inst, password: pw, local: local, remote: remotePath(inst, rel))
        if r.code != 0 { throw NSError(domain: "scp", code: Int(r.code), userInfo: [NSLocalizedDescriptionKey: r.out]) }
    }

    func shQuote(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }

    func remoteWrite(_ inst: Instance, rel: String, text: String) throws {
        let pw = passwordFor(inst)
        let tmp = NSTemporaryDirectory() + "ps5panel-" + UUID().uuidString
        try text.write(toFile: tmp, atomically: true, encoding: .utf8)
        defer { try? fm.removeItem(atPath: tmp) }
        try remoteUpload(inst, local: tmp, rel: rel)
    }

    func remoteRead(_ inst: Instance, rel: String) -> String? {
        let pw = passwordFor(inst)
        let r = sshExec(inst, password: pw, command: "cat " + shQuote(remotePath(inst, rel)), timeout: 30)
        return r.code == 0 ? r.out : nil
    }

    func remoteExists(_ inst: Instance, rel: String) -> Bool {
        let pw = passwordFor(inst)
        return sshExec(inst, password: pw, command: "test -e " + shQuote(remotePath(inst, rel)), timeout: 30).code == 0
    }

    func remoteComponentVersions(_ inst: Instance) -> [String: String]? {
        guard let t = remoteRead(inst, rel: "components.json"), let data = t.data(using: .utf8), let obj = try? JSONSerialization.jsonObject(with: data) as? [String: String] else { return nil }
        return obj
    }

    func remoteUpdateEnvTag(_ inst: Instance, tag: String) throws {
        guard let text = remoteRead(inst, rel: ".env") else {
            throw NSError(domain: "ssh", code: 1, userInfo: [NSLocalizedDescriptionKey: "На удалённом сервере нет .env — сначала установите сервис."])
        }
        var ver = tag
        if ver.hasPrefix("v") { ver.removeFirst() }
        var lines = text.components(separatedBy: "\n")
        var found = false
        for (i, l) in lines.enumerated() where l.hasPrefix("PS5UPLOAD_TAG=") { lines[i] = "PS5UPLOAD_TAG=\(ver)"; found = true }
        if !found { lines.append("PS5UPLOAD_TAG=\(ver)") }
        try remoteWrite(inst, rel: ".env", text: lines.joined(separator: "\n"))
    }

    func remoteCompose(_ inst: Instance, args: [String]) -> Int32 {
        let pw = passwordFor(inst)
        let cmd = "cd " + shQuote(inst.remoteDir) + " && docker compose -p ps5-jailbreak -f docker-compose.user.yml " + args.map(shQuote).joined(separator: " ")
        let r = sshExec(inst, password: pw, command: cmd, timeout: 900)
        if !r.out.isEmpty { log(r.out) }
        return r.code
    }

    func remoteUploadApp(_ inst: Instance) {
        let pw = passwordFor(inst)
        let files = ["Dockerfile.user", "docker-compose.user.yml", ".dockerignore", "components.json", "local_patches.json"]
        let dirs = ["docker", "dns", "licenses", "patches", "scripts", "web"]
        _ = sshExec(inst, password: pw, command: "mkdir -p " + shQuote(remotePath(inst, "downloads")) + " " + shQuote(remotePath(inst, "pkgs")), timeout: 30)
        for name in files where fm.fileExists(atPath: p(name)) {
            let r = scpUpload(inst, password: pw, local: p(name), remote: remotePath(inst, name))
            if r.code != 0 { log("scp \(name): \(r.out)") }
        }
        for dir in dirs {
            let base = p(dir)
            guard let en = fm.enumerator(atPath: base) else { continue }
            for case let rel as String in en {
                let full = base + "/" + rel
                var isDir: ObjCBool = false
                if fm.fileExists(atPath: full, isDirectory: &isDir), isDir.boolValue { continue }
                if rel.contains(".git/") || rel.contains("__pycache__") { continue }
                let r = scpUpload(inst, password: pw, local: full, remote: remotePath(inst, dir + "/" + rel))
                if r.code != 0 { log("scp \(dir)/\(rel): \(r.out)") }
            }
        }
    }

    // ---------------------------------------------------------------- remote actions from the UI
    func remoteInstall() {
        guard let inst = instance(activeId), inst.kind == "remote" else { return }
        startTask("Установка на удалённый сервер \(inst.user)@\(inst.host)") {
            let pw = self.passwordFor(inst)
            self.log("SSH: \(inst.user)@\(inst.host):\(inst.port)")
            let probe = self.sshExec(inst, password: pw, command: "echo ok", timeout: 30)
            if probe.code != 0 { self.log("ОШИБКА SSH: \(probe.out)"); return }
            var (ok, msg) = self.remoteDockerReady(inst)
            if !ok {
                self.log(msg + " — пробую установить Docker Engine на сервере…")
                let instRes = self.remoteInstallDocker(inst)
                self.log(instRes)
                (ok, msg) = self.remoteDockerReady(inst)
                if !ok { self.log("ОШИБКА: \(msg)"); return }
            }
            self.log(msg)
            self.log("Загрузка приложения на удалённый сервер…")
            self.remoteUploadApp(inst)
            let net = self.serverIp.split(separator: ".").prefix(3).joined(separator: ".") + ".0/24"
            let comps = self.loadComponentVersions()
            var tag = comps["ps5upload"] ?? "v14.0.11"
            if tag.hasPrefix("v") { tag.removeFirst() }
            let env = "SERVER_IP=\(self.serverIp)\nPS5_IP=\(self.ps5Ip)\nPS5UPLOAD_TAG=\(tag)\nPS5UPLOAD_ALLOW_IP=\(net),10.0.0.0/8,172.16.0.0/12,192.168.0.0/16\nPS5_DOWNLOADS_DIR=./downloads\n"
            do { try self.remoteWrite(inst, rel: ".env", text: env) } catch { self.log("ОШИБКА записи .env: \(error.localizedDescription)"); return }
            let rc = self.remoteCompose(inst, args: ["up", "-d", "--build"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            self.log("Стек запущен.")
            self.updateInstance(inst.id) { $0.installed = true; $0.serverIp = self.serverIp; $0.ps5Ip = self.ps5Ip }
            self.log("PS5Upload: http://\(self.serverIp):19113")
            self.log("DNS для PS5: \(self.serverIp)")
        }
    }

    func remoteInstallDocker(_ inst: Instance) -> String {
        let pw = passwordFor(inst)
        let idu = sshExec(inst, password: pw, command: "id -u", timeout: 20)
        if idu.code != 0 || idu.out.trimmingCharacters(in: .whitespacesAndNewlines) != "0" {
            return "Автоустановка Docker поддерживается только для root. Войдите как root или установите Docker вручную."
        }
        let pm = sshExec(inst, password: pw, command: "command -v apt-get || command -v dnf || command -v pacman", timeout: 20)
        if pm.code != 0 || pm.out.isEmpty { return "Не удалось определить пакетный менеджер (apt/dnf/pacman)." }
        let pmPath = pm.out.split(separator: "\n").last.map(String.init) ?? ""
        if pmPath.contains("pacman") {
            let r = sshExec(inst, password: pw, command: "pacman -Sy --noconfirm docker docker-compose", timeout: 900)
            if r.code != 0 { return "Установка Docker через pacman не удалась: \(r.out.suffix(1200))" }
        } else {
            let prereq = pmPath.contains("apt-get") ? "apt-get update -qq && apt-get install -y ca-certificates curl" : "dnf install -y curl ca-certificates"
            let r0 = sshExec(inst, password: pw, command: "sh -c " + shQuote(prereq), timeout: 300)
            if r0.code != 0 { return "Не удалось установить curl/ca-certificates: \(r0.out.suffix(1000))" }
            let r = sshExec(inst, password: pw, command: "sh -c " + shQuote("curl -fsSL https://get.docker.com | sh"), timeout: 900)
            if r.code != 0 { return "Установка Docker не удалась: \(r.out.suffix(1200))" }
        }
        if sshExec(inst, password: pw, command: "systemctl enable --now docker", timeout: 120).code != 0 {
            _ = sshExec(inst, password: pw, command: "service docker start", timeout: 120)
        }
        _ = sshExec(inst, password: pw, command: "mkdir -p /etc/systemd/system/docker.service.d", timeout: 30)
        _ = sshExec(inst, password: pw, command: "sh -c " + shQuote("printf '%s\\n' '[Service]' 'Environment=\"GODEBUG=netdns=cgo\"' > /etc/systemd/system/docker.service.d/ps5-jailbreak-netns.conf"), timeout: 30)
        _ = sshExec(inst, password: pw, command: "systemctl daemon-reload", timeout: 60)
        _ = sshExec(inst, password: pw, command: "systemctl restart docker", timeout: 120)
        return "Docker установлен на сервере."
    }

    func remoteStop() {
        guard let inst = instance(activeId), inst.kind == "remote" else { return }
        startTask("Остановка на сервере \(inst.host)") {
            let rc = self.remoteCompose(inst, args: ["down"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            self.log("Контейнеры остановлены. Данные PS5Upload и сертификат сохранены.")
        }
    }

    func remoteUpdate() {
        guard let inst = instance(activeId), inst.kind == "remote" else { return }
        startTask("Обновление сервиса на сервере \(inst.host)") {
            let (ok, msg) = self.remoteDockerReady(inst)
            self.log(msg)
            if !ok { self.log("ОШИБКА: \(msg)"); return }
            self.log("Загрузка файлов и пересборка удалённого сервиса (данные сохраняются)…")
            self.remoteUploadApp(inst)
            let rc = self.remoteCompose(inst, args: ["up", "-d", "--build"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            self.log("Сервис обновлён. .env, volumes, downloads, pkgs и components.json сохранены.")
        }
    }

    func remoteUninstall() {
        guard let inst = instance(activeId), inst.kind == "remote" else { return }
        startTask("Удаление установки на сервере \(inst.host)") {
            let rc = self.remoteCompose(inst, args: ["down", "-v", "--remove-orphans"])
            if rc != 0 { self.log("ОШИБКА: docker compose завершился с кодом \(rc)"); return }
            let pw = self.passwordFor(inst)
            _ = self.sshExec(inst, password: pw, command: "rm -f " + self.shQuote(self.remotePath(inst, ".env")), timeout: 30)
            let img = self.sshExec(inst, password: pw, command: "docker image rm ps5-jailbreak-elnino:local", timeout: 60)
            self.log(img.out)
            self.updateInstance(inst.id) { $0.installed = false }
            self.log("Удалённая установка удалена. downloads/ и pkgs/ на сервере сохранены.")
            self.log("На PS5 удалите приложение ElNino eymenhuda's Fork и верните DNS на автоматический.")
        }
    }

    func remoteLogs() {
        guard let inst = instance(activeId), inst.kind == "remote" else { return }
        startTask("Журнал \(inst.host)") {
            let pw = self.passwordFor(inst)
            let r = self.sshExec(inst, password: pw, command: "cd " + self.shQuote(inst.remoteDir) + " && docker compose -p ps5-jailbreak -f docker-compose.user.yml logs --tail 200", timeout: 180)
            if !r.out.isEmpty { self.log(r.out) }
            if r.code != 0 { self.log("docker compose logs завершился с кодом \(r.code)") }
        }
    }

    func remoteTestConnection(_ inst: Instance) -> String? {
        let pw = passwordFor(inst)
        if inst.keyPath.isEmpty && pw.isEmpty { return "Укажите SSH-пароль или приватный ключ." }
        let r = sshExec(inst, password: pw, command: "echo ok", timeout: 30)
        return r.code == 0 ? nil : r.out.isEmpty ? "Не удалось подключиться" : r.out
    }

    func upsertRemote(host: String, port: Int, user: String, keyPath: String, remoteDir: String, password: String, remember: Bool) -> Instance {
        let key = "\(user)@\(host):\(port):\(remoteDir)".data(using: .utf8)!
        let digest = key.sha1Hex()
        let id = "remote-" + String(digest.prefix(12))
        // probe: docker ready + installed?
        let probe = Instance(id: id, name: "\(user)@\(host)", kind: "remote", host: host, port: port, user: user, keyPath: keyPath, remoteDir: remoteDir, serverIp: validIPv4(host) ? host : "", ps5Ip: "", installed: false, lastUsed: Int(Date().timeIntervalSince1970))
        if remember && !password.isEmpty { remotePasswords[id] = password }
        var dockerOK = false
        var installed = false
        var sshOK = true
        if !password.isEmpty || !keyPath.isEmpty {
            let echo = sshExec(probe, password: password, command: "echo ok", timeout: 25)
            sshOK = echo.code == 0
            if !sshOK {
                log("Не удалось подключиться по SSH к \(user)@\(host):\(port): \(echo.out.isEmpty ? "нет ответа" : String(echo.out.suffix(300)))")
            } else {
                let (ok, msg) = remoteDockerReady(probe)
                dockerOK = ok
                if ok { installed = remoteExists(probe, rel: ".env") }
                log(ok ? msg : "SSH-подключение есть, но \(msg)")
            }
        }
        if !sshOK {
            // keep the server in the list with its error; the user can fix credentials or retry
            log("Сервер добавлен в список, но сейчас недоступен.")
        }
        if remember && !password.isEmpty {
            // save to the login keychain the same way the Tk installer did (via the security tool)
            let r = Shell.run("/usr/bin/security", ["add-generic-password", "-U", "-s", "PS5Jailbreak", "-a", id, "-w", password], timeout: 10)
            if r.code != 0 { log("Не удалось сохранить пароль в связке ключей: \(r.out)") }
        } else if !password.isEmpty {
            remotePasswords[id] = password
        }
        var inst = probe
        inst.installed = installed
        inst.lastUsed = Int(Date().timeIntervalSince1970)
        if let idx = instances.firstIndex(where: { $0.id == id }) {
            inst.serverIp = instances[idx].serverIp.isEmpty ? inst.serverIp : instances[idx].serverIp
            instances[idx] = inst
        } else {
            instances.append(inst)
        }
        saveInstances()
        dockerState = (true, dockerOK, dockerOK ? "Docker готов" : "Docker недоступен")
        return inst
    }

    func disableRemote() {
        if let inst = instance(activeId), inst.kind == "remote" {
            log("Удалённый режим отключён; используется локальный Docker.")
        }
        setActive("local")
    }
}

extension Data {
    func sha1Hex() -> String {
        var digest = [UInt8](repeating: 0, count: 20)
        withUnsafeBytes { _ = CC_SHA1($0.baseAddress, CC_LONG(count), &digest) }
        return digest.map { String(format: "%02x", $0) }.joined()
    }
}
