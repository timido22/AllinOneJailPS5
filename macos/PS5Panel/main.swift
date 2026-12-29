import AppKit
import WebKit

final class Panel: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private let page = Bundle.main.url(forResource: "index", withExtension: "html")
    private let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 936, height: 610),
        styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
        backing: .buffered, defer: false
    )

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let page else {
            NSApp.presentError(CocoaError(.fileNoSuchFile))
            NSApp.terminate(nil)
            return
        }
        let menu = NSMenu()
        let appMenu = NSMenu()
        menu.addItem(withTitle: "PS5 Setup Preview", action: nil, keyEquivalent: "").submenu = appMenu
        appMenu.addItem(withTitle: "Скрыть окно", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Закрыть окно", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: "Завершить PS5 Setup Preview", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        NSApp.mainMenu = menu

        let web = WKWebView(frame: window.contentLayoutRect)
        web.navigationDelegate = self
        window.title = "PS5 Setup Preview"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 690, height: 520)
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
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

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
let panel = Panel()
app.delegate = panel
app.run()
