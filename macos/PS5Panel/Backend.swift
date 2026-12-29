import Foundation

/// One of the install targets shown in the panel.
struct Instance {
    var id: String
    var name: String
    var kind: String            // "local" | "remote"
    var host: String = ""
    var port: Int = 22
    var user: String = ""
    var keyPath: String = ""
    var remoteDir: String = ""
    var serverIp: String = ""
    var ps5Ip: String = ""
    var installed: Bool = false
    var lastUsed: Int = 0
}

/// Mirrors COMPONENT_DEFS from installer/ps5_jailbreak_installer.py.
struct ComponentDef {
    let key: String
    let name: String
    let repo: String
    let asset: String
    let assetTemplate: String
    let target: String
    let defaultValue: String
    let note: String
    let localOnly: Bool
    let envTag: Bool

    static let all: [ComponentDef] = [
        ComponentDef(key: "autoloader", name: "ElNino Autoloader", repo: "Ace-Fan/elnino-autoloader",
                     asset: "eymenhuda-elninoautoloader.elf", assetTemplate: "", target: "web/site/payloads/eymenhuda-elninoautoloader.elf",
                     defaultValue: "elnino-v1.0.8",
                     note: "Ace-Fan fork 1.0.8: встроенный PM NG 0.7.8 с патчем 14.40/14.42. После обновления удалите старую иконку, нажмите «Установить ElNino на PS5» и перезагрузите PS5.",
                     localOnly: false, envTag: false),
        ComponentDef(key: "payloadmanager", name: "Payload Manager NG", repo: "corgan2222/ps5-payload-manager",
                     asset: "pldmgr-ng_v0.7.8.elf", assetTemplate: "", target: "web/site/payloads/pldmgr.elf",
                     defaultValue: "v0.7.8",
                     note: "PM NG 0.7.8 с патчем 14.40/14.42. Загружается при следующем запуске цепочки ElNino; использует ту же папку /data/pldmgr и порт 8084. Автообновление с upstream отключено: обычный 0.7.8 не запускается на 14.40/14.42.",
                     localOnly: true, envTag: false),
        ComponentDef(key: "kstuff", name: "kstuff-ng-14.xx", repo: "Fenix46/kstuff-ng-14.xx",
                     asset: "kstuff.elf", assetTemplate: "", target: "web/site/payloads/kstuff.elf",
                     defaultValue: "v0.1.6", note: "Применится при следующем запуске цепочки ElNino.",
                     localOnly: false, envTag: false),
        ComponentDef(key: "shadowmountplus", name: "ShadowMountPlus", repo: "drakmor/ShadowMountPlus",
                     asset: "shadowmountplus.elf", assetTemplate: "", target: "web/site/payloads/shadowmountplus.elf",
                     defaultValue: "1.17beta13b", note: "Применится при следующем запуске цепочки ElNino.",
                     localOnly: false, envTag: false),
        ComponentDef(key: "ps5upload", name: "PS5Upload", repo: "phantomptr/ps5upload",
                     asset: "", assetTemplate: "ps5upload-{ver}.elf", target: "web/site/payloads/ps5upload.elf",
                     defaultValue: "v14.0.11",
                     note: "Движок и helper обновляются вместе; контейнер PS5Upload кратковременно перезапустится.",
                     localOnly: false, envTag: true),
    ]
}

let ELNINO_PAGE_COMMIT = "8f31ebd"
let ELNINO_PAGE_COMMIT_FULL = "8f31ebde107afa98dbda9a8f5ab47c6e0e87f42e"
let PR54_FILES = ["src/core.js", "src/native/boot.fast.js", "src/webkit/fontranges-entry.js"]
let NATIVE_LABEL = "Служба macOS"
let LAUNCH_AGENT_LABEL = "com.ps5jailbreak.native"
let APP_VERSION = "1.1"

/// All mutable panel state + operations. Every mutation is published to the web UI as a full snapshot.
final class Backend {
    static let shared = Backend()

    var emit: ((String, [String: Any]) -> Void)?
    let work = DispatchQueue(label: "ps5panel.work")

    // ---- persistent settings ----
    var mode: String = "docker"
    var modeChosen: Bool = false
    var instances: [Instance] = []
    var activeId: String = "local"
    var remotePasswords: [String: String] = [:]
    var serverIp: String = ""
    var ps5Ip: String = ""

    // ---- transient ----
    var busy = false
    var taskTitle = ""
    var logLines: [String] = []
    var releases: [String: [[String: Any]]] = [:]
    var componentsReleasesBusy = false
    var componentsStatus = ""
    var dockerState: (found: Bool, ok: Bool, msg: String) = (false, false, "Docker не проверялся")
    var serviceState: String = "missing"     // native: missing|stopped|running ; docker: not_installed|stopped|running
    var nativeState: String = "missing"
    var serviceRunning: Bool = false
    var remoteConnected: [String: Bool] = [:]

    let fm = FileManager.default

    var project: String { Paths.projectRoot }
    var configDir: String { Paths.configDir }
    func p(_ rel: String) -> String { project + "/" + rel }

    init() {
        loadSettings()
        loadInstances()
        loadComponentVersions()
        let env = EnvFile.read(p(".env"))
        let local = localInstance()
        let savedServer = local?.serverIp ?? ""
        serverIp = !savedServer.isEmpty ? savedServer : (env["SERVER_IP"] ?? localIPv4())
        ps5Ip = !(local?.ps5Ip ?? "").isEmpty ? local!.ps5Ip : (env["PS5_IP"] ?? "192.168.1.50")
        if let a = instance(activeId), a.kind == "remote" {
            if !a.serverIp.isEmpty { serverIp = a.serverIp }
            if !a.ps5Ip.isEmpty { ps5Ip = a.ps5Ip }
        }
    }

    // ---------------------------------------------------------------- logging
    func log(_ text: String) {
        let lines = text.components(separatedBy: "\n")
        DispatchQueue.main.async {
            for l in lines {
                self.logLines.append(l)
                self.emit?("log", ["line": l])
            }
            if self.logLines.count > 600 { self.logLines.removeFirst(self.logLines.count - 600) }
        }
    }

    func logSync(_ text: String) {
        for l in text.components(separatedBy: "\n") { logLines.append(l); emit?("log", ["line": l]) }
        if logLines.count > 600 { logLines.removeFirst(logLines.count - 600) }
    }

    // ---------------------------------------------------------------- settings/instances
    func loadSettings() {
        let s = Paths.readJSON(configDir + "/settings.json") ?? [:]
        let m = s["mode"] as? String ?? ""
        if m == "docker" || m == "native" {
            mode = m; modeChosen = true
        } else if let legacy = Paths.readJSON(configDir + "/panel-settings.json"), let old = legacy["mode"] as? String, old == "docker" || old == "native" {
            // keep the choice made in the first preview of the panel
            mode = old; modeChosen = true
            saveSettings()
        }
    }

    func saveSettings() {
        Paths.writeJSON(configDir + "/settings.json", ["mode": mode])
    }

    func savePanelLegacy() {
        // the preview kept its choice in localStorage; nothing to write here
    }

    func loadInstances() {
        let raw = Paths.readJSON(configDir + "/instances.json") ?? [:]
        activeId = raw["active"] as? String ?? "local"
        var list: [Instance] = []
        if let im = raw["instances"] as? [String: [String: Any]] {
            for (_, v) in im {
                let inst = Instance(
                    id: v["id"] as? String ?? "local",
                    name: v["name"] as? String ?? "Этот компьютер",
                    kind: v["kind"] as? String ?? "local",
                    host: v["host"] as? String ?? "",
                    port: v["port"] as? Int ?? 22,
                    user: v["user"] as? String ?? "",
                    keyPath: v["key_path"] as? String ?? "",
                    remoteDir: v["remote_dir"] as? String ?? "/root/ps5-jailbreak",
                    serverIp: v["server_ip"] as? String ?? "",
                    ps5Ip: v["ps5_ip"] as? String ?? "",
                    installed: v["installed"] as? Bool ?? false,
                    lastUsed: v["last_used"] as? Int ?? 0)
                list.append(inst)
            }
        }
        if !list.contains(where: { $0.id == "local" }) {
            list.append(Instance(id: "local", name: "Этот компьютер", kind: "local"))
        }
        for i in list.indices where list[i].id == "local" {
            list[i].installed = fm.fileExists(atPath: p(".env"))
            if list[i].name.isEmpty { list[i].name = "Этот компьютер" }
        }
        instances = list
        if !instances.contains(where: { $0.id == activeId }) { activeId = "local" }
        saveInstances()
    }

    func saveInstances() {
        var im: [String: [String: Any]] = [:]
        for i in instances {
            im[i.id] = ["id": i.id, "name": i.name, "kind": i.kind, "host": i.host, "port": i.port, "user": i.user,
                        "key_path": i.keyPath, "remote_dir": i.remoteDir, "server_ip": i.serverIp, "ps5_ip": i.ps5Ip,
                        "installed": i.installed, "last_used": i.lastUsed]
        }
        Paths.writeJSON(configDir + "/instances.json", ["version": 1, "active": activeId, "instances": im])
    }

    func localInstance() -> Instance? { instances.first { $0.id == "local" } }
    func instance(_ id: String) -> Instance? { instances.first { $0.id == id } }
    var active: Instance { instance(activeId) ?? localInstance() ?? Instance(id: "local", name: "Этот компьютер", kind: "local") }

    func updateInstance(_ id: String, _ change: (inout Instance) -> Void) {
        guard let idx = instances.firstIndex(where: { $0.id == id }) else { return }
        change(&instances[idx])
        saveInstances()
    }

    func setActive(_ id: String) {
        guard let inst = instance(id) else { return }
        activeId = id
        if inst.kind == "remote" {
            if !inst.serverIp.isEmpty { serverIp = inst.serverIp }
            if !inst.ps5Ip.isEmpty { ps5Ip = inst.ps5Ip }
        } else {
            let env = EnvFile.read(p(".env"))
            if !inst.serverIp.isEmpty { serverIp = inst.serverIp } else if let e = env["SERVER_IP"], !e.isEmpty { serverIp = e } else { serverIp = localIPv4() }
            if !inst.ps5Ip.isEmpty { ps5Ip = inst.ps5Ip } else if let e = env["PS5_IP"], !e.isEmpty { ps5Ip = e }
        }
        saveInstances()
    }

    // ---------------------------------------------------------------- mode
    func setMode(_ m: String) {
        guard m == "native" || m == "docker" else { return }
        mode = m; modeChosen = true
        saveSettings()
        log("Выбран режим: " + (m == "native" ? "\(NATIVE_LABEL) (без Docker)" : "Docker"))
        refreshStatus(forceDocker: m == "docker")
    }

    // ---------------------------------------------------------------- snapshot for the web UI
    func snapshot() -> [String: Any] {
        let inst = active
        var instList: [[String: Any]] = []
        for i in instances {
            instList.append(["id": i.id, "name": i.name, "kind": i.kind, "host": i.host, "port": i.port, "user": i.user,
                             "remoteDir": i.remoteDir, "serverIp": i.serverIp, "ps5Ip": i.ps5Ip, "installed": i.installed,
                             "active": i.id == activeId])
        }
        var relOut: [String: Any] = [:]
        for (k, v) in releases { relOut[k] = v }
        let states = Dictionary(uniqueKeysWithValues: ComponentDef.all.map { c in
            (c.key, ["name": c.name, "current": loadComponentVersions()[c.key] ?? c.defaultValue, "default": c.defaultValue,
                     "localOnly": c.localOnly, "envTag": c.envTag, "note": c.note, "repo": c.repo, "target": c.target] as [String: Any])
        })
        return [
            "mode": mode,
            "modeChosen": modeChosen,
            "version": APP_VERSION,
            "project": project,
            "serverIp": serverIp,
            "ps5Ip": ps5Ip,
            "localIp": localIPv4(),
            "busy": busy,
            "taskTitle": taskTitle,
            "native": nativeState,
            "service": serviceState,
            "docker": ["found": dockerState.found, "ok": dockerState.ok, "msg": dockerState.msg],
            "active": ["id": inst.id, "kind": inst.kind, "name": inst.name, "host": inst.host, "port": inst.port, "user": inst.user,
                       "dir": inst.remoteDir, "installed": inst.installed],
            "instances": instList,
            "components": states,
            "releases": relOut,
            "pr54": pr54Enabled(),
            "componentsStatus": componentsStatus,
            "log": logLines,
            "help": helpDocument(),
        ]
    }

    /// docs/help.html (the same file the Tk installer rendered) plus its section list.
    func helpDocument() -> [String: Any] {
        let path = p("docs/help.html")
        let raw = (try? String(contentsOfFile: path, encoding: .utf8)) ?? ""
        var sections: [[String: String]] = []
        if let re = try? NSRegularExpression(pattern: "<h2[^>]*id=\"([^\"]+)\"[^>]*>(.*?)</h2>", options: [.dotMatchesLineSeparators]) {
            let ns = raw as NSString
            for m in re.matches(in: raw, range: NSRange(location: 0, length: ns.length)) {
                let id = ns.substring(with: m.range(at: 1))
                let title = ns.substring(with: m.range(at: 2)).replacingOccurrences(of: "<[^>]+>", with: "", options: .regularExpression)
                sections.append(["id": id, "title": title])
            }
        }
        return ["html": raw, "sections": sections]
    }
}