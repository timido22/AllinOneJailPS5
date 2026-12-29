import AppKit
import WebKit

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 690, height: 520), configuration: config)

final class Check: NSObject, WKNavigationDelegate {
    var reloaded = false

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        let run = """
        (() => {
          const q = selector => document.querySelector(selector)
          const click = selector => q(selector).click()
          if (document.documentElement.scrollWidth > innerWidth) return 'horizontal overflow'
          if (\(reloaded)) return q('#mode').textContent === 'Docker' ? 'ok' : 'mode lost'
          if (q('#mode').textContent !== 'Не выбран') return 'first launch'
          click('#choose')
          click('[value=docker]')
          click('#cancel')
          if (localStorage.getItem('mode') !== null) return 'cancel saved selection'
          click('[data-page=settings]')
          if (!q('[value=native]').checked) return 'unexpected selection'
          click('[value=docker]')
          click('footer .primary')
          click('summary')
          if (q('#home').hidden || !q('details').open || !q('#log').textContent.includes('Docker')) return 'save'
          for (const page of ['updates', 'help', 'home']) {
            click('[data-page=' + page + ']')
            if (q('#' + page).hidden || document.querySelectorAll('section:not([hidden])').length !== 1) return page
          }
          return 'ok'
        })()
        """
        view.evaluateJavaScript(run) { result, error in
            guard result as? String == "ok" else {
                print("FAIL", error?.localizedDescription ?? String(describing: result))
                exit(1)
            }
            if self.reloaded {
                print("WKWebView OK")
                exit(0)
            }
            self.reloaded = true
            view.reload()
        }
    }
}

let check = Check()
web.navigationDelegate = check
let url = URL(fileURLWithPath: CommandLine.arguments[1])
web.loadFileURL(url, allowingReadAccessTo: url)
DispatchQueue.main.asyncAfter(deadline: .now() + 15) { print("WebKit timeout"); exit(1) }
app.run()
