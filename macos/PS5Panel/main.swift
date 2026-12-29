import AppKit
import WebKit

/// Bridge between JavaScript (window.webkit.messageHandlers.panel) and Backend.
final class Bridge: NSObject, WKScriptMessageHandler {
    weak var web: WKWebView?

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        let b = Backend.shared
        let str: (String) -> String = { body[$0] as? String ?? "" }
        switch action {
        case "ready":
            b.emit = { [weak self] kind, data in self?.push(kind, data) }
            b.emit?("snapshot", b.snapshot())
            b.refreshStatus(forceDocker: true)
        case "setMode":
            b.setMode(str("mode"))
            b.emit?("snapshot", b.snapshot())
        case "saveSettings":
            let newMode = str("mode")
            b.serverIp = str("serverIp"); b.ps5Ip = str("ps5Ip")
            b.setMode(newMode == "native" ? "native" : "docker")
            b.updateInstance("local") { $0.serverIp = b.serverIp; $0.ps5Ip = b.ps5Ip }
            if b.mode == "native" { _ = b.writeNativeConfig(server: b.serverIp, ps5: b.ps5Ip) }
            b.emit?("snapshot", b.snapshot())
        case "refresh": b.refreshStatus(forceDocker: true); b.emit?("status_ack", [:])
        case "checkDocker": b.checkDockerNow()
        case "checkPS5": b.checkPS5()
        case "primary": runPrimary(b)
        case "nativeInstall": b.installNative()
        case "nativeStop": b.stopNative()
        case "nativeUninstall": b.uninstallNative()
        case "nativeLogs": b.showNativeLogs()
        case "sendAutoloader": b.sendAutoloader()
        case "openUI": b.openPS5Upload()
        case "openGuide": b.openGuide()
        case "openExternal": b.openExternal(str("url"))
        case "dockerInstall": b.dockerInstallLocal()
        case "dockerStop": b.dockerStopLocal()
        case "dockerUpdate": b.dockerUpdateLocal()
        case "dockerUninstall": b.dockerUninstallLocal()
        case "dockerLogs": b.librariesLogs()
        case "fetchReleases": b.fetchAllReleases()
        case "installComponent": b.installComponent(str("key"), tag: str("tag"))
        case "applyPr54": b.applyPr54FromPanel(body["enabled"] as? Bool ?? true)
        case "openLogs": b.openLogsInBrowser()
        case "clearLog":
            b.logLines.removeAll()
            b.emit?("log_clear", [:])
        case "remoteInstall": b.remoteInstall()
        case "remoteStop": b.remoteStop()
        case "remoteUpdate": b.remoteUpdate()
        case "remoteUninstall": b.remoteUninstall()
        case "remoteLogs": b.remoteLogs()
        case "activateInstance":
            b.setActive(str("id"))
            b.refreshStatus(forceDocker: true)
            b.emit?("snapshot", b.snapshot())
        case "removeInstance":
            let id = str("id")
            if id != "local" { b.instances.removeAll { $0.id == id }; if b.activeId == id { b.activeId = "local" }; b.saveInstances(); b.emit?("snapshot", b.snapshot()) }
        case "addRemote":
            let host = str("host").trimmingCharacters(in: .whitespaces)
            let user = str("user").trimmingCharacters(in: .whitespaces)
            let dir = str("dir").trimmingCharacters(in: .whitespaces)
            let port = Int(str("port")) ?? 22
            let keyPath = str("key").trimmingCharacters(in: .whitespaces)
            let password = str("password")
            if host.isEmpty || user.isEmpty || !dir.hasPrefix("/") {
                b.emit?("remote_error", ["message": "Заполните хост, пользователя и каталог (каталог должен начинаться с /)."]); return
            }
            if keyPath.isEmpty && password.isEmpty {
                b.emit?("remote_error", ["message": "Укажите SSH-пароль или приватный ключ."]); return
            }
            b.emit?("remote_busy", ["busy": true])
            b.work.async {
                let inst = b.upsertRemote(host: host, port: port, user: user, keyPath: keyPath, remoteDir: dir, password: password, remember: body["remember"] as? Bool ?? false)
                b.setActive(inst.id)
                b.refreshStatus(forceDocker: true)
                DispatchQueue.main.async {
                    b.emit?("remote_busy", ["busy": false])
                    b.emit?("remote_added", ["id": inst.id])
                    b.emit?("snapshot", b.snapshot())
                }
            }
        case "remoteTest":
            let host = str("host"), user = str("user"), dir = str("dir"), keyPath = str("key"), password = str("password")
            let port = Int(str("port")) ?? 22
            let testInst = Instance(id: "test", name: "test", kind: "remote", host: host, port: port, user: user, keyPath: keyPath, remoteDir: dir)
            b.emit?("remote_busy", ["busy": true])
            b.work.async {
                b.remotePasswords["test"] = password
                let err = b.remoteTestConnection(testInst)
                b.remotePasswords["test"] = nil
                DispatchQueue.main.async {
                    b.emit?("remote_busy", ["busy": false])
                    b.emit?("remote_test", ["ok": err == nil, "message": err ?? "Подключение успешно"])
                }
            }
        case "disableRemote": b.disableRemote(); b.refreshStatus(forceDocker: true); b.emit?("snapshot", b.snapshot())
        default:
            b.log("panel: неизвестное действие \(action)")
        }
    }

    private func runPrimary(_ b: Backend) {
        if b.mode == "native" {
            if b.nativeServiceState() == "running" { b.stopNative() } else { b.installNative() }
            return
        }
        let inst = b.active
        if inst.kind == "remote" {
            if inst.installed { b.remoteUpdate() } else { b.remoteInstall() }
            return
        }
        switch b.serviceState {
        case "running": b.dockerStopLocal()
        case "stopped": b.dockerUpdateLocal()
        default: b.dockerInstallLocal()
        }
    }

    func push(_ kind: String, _ data: [String: Any]) {
        guard let web else { return }
        guard let json = try? JSONSerialization.data(withJSONObject: ["kind": kind, "data": data]),
              let text = String(data: json, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.panelEvent(\(text))", completionHandler: nil)
    }
}

final class Panel: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private let page = Bundle.main.url(forResource: "index", withExtension: "html")
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 1040, height: 680),
        styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
        backing: .buffered, defer: false
    )
    private let bridge = Bridge()

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let page else {
            NSApp.presentError(CocoaError(.fileNoSuchFile))
            NSApp.terminate(nil)
            return
        }
        let menu = NSMenu()
        let appMenu = NSMenu()
        menu.addItem(withTitle: "PS5 Setup", action: nil, keyEquivalent: "").submenu = appMenu
        appMenu.addItem(withTitle: "Скрыть окно", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Закрыть окно", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: "Завершить PS5 Setup", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        NSApp.mainMenu = menu

        let config = WKWebViewConfiguration()
        config.userContentController.add(bridge, name: "panel")
        let web = WKWebView(frame: window.contentLayoutRect, configuration: config)
        web.navigationDelegate = self
        bridge.web = web
        window.title = "PS5 Setup"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 760, height: 560)
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web.loadFileURL(page, allowingReadAccessTo: page)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let allowed = action.targetFrame?.isMainFrame == true && action.request.url == page
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        NSApp.presentError(error)
    }

    // Smoke-test hook: PS5_PANEL_AUTOTEST=<js file> runs an async script against the real app.
    // The script reports through window.__test ("ok" or an error string); the app exits with its verdict.
    // PS5_PANEL_AUTOTEST_HOLD=<seconds> keeps the window open after the verdict for a screenshot.
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let env = ProcessInfo.processInfo.environment
        guard let path = env["PS5_PANEL_AUTOTEST"], let js = try? String(contentsOfFile: path, encoding: .utf8) else { return }
        let hold = Double(env["PS5_PANEL_AUTOTEST_HOLD"] ?? "") ?? 0
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
            webView.evaluateJavaScript(js, completionHandler: nil)
        }
        let deadline = Date().addingTimeInterval(Double(env["PS5_PANEL_AUTOTEST_TIMEOUT"] ?? "") ?? 120)
        func poll() {
            webView.evaluateJavaScript("window.__test || ''") { result, error in
                let verdict = result as? String ?? ""
                if verdict.isEmpty {
                    if Date() < deadline {
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { poll() }
                    } else {
                        print("AUTOTEST: timeout")
                        fflush(stdout)
                        exit(1)
                    }
                    return
                }
                print("AUTOTEST: \(verdict)")
                fflush(stdout)
                if hold > 0 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + hold) { exit(verdict == "ok" ? 0 : 1) }
                } else {
                    exit(verdict == "ok" ? 0 : 1)
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { poll() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
let panel = Panel()
app.delegate = panel
app.run()
