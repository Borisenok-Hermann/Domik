// Domik – Symbol in der Menüleiste des Mac.
// Wird vom Installer mit `swiftc` gebaut (Teil der Apple-Entwicklerwerkzeuge).
import Cocoa

let port = 8642
let agent = "de.hermann.domik"

func shell(_ path: String, _ args: [String]) -> String {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = Pipe()
    do { try p.run() } catch { return "" }
    p.waitUntilExit()
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    return String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
}

class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var item: NSStatusItem!
    var statusLine: NSMenuItem!

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = item.button {
            if #available(macOS 11.0, *), let img = NSImage(systemSymbolName: "music.note.house", accessibilityDescription: "Domik") {
                img.isTemplate = true
                button.image = img
            } else {
                button.title = "♫"
            }
            button.toolTip = "Domik"
        }
        let menu = NSMenu()
        menu.delegate = self
        statusLine = NSMenuItem(title: "Domik", action: nil, keyEquivalent: "")
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(NSMenuItem.separator())
        add(menu, "Domik öffnen", #selector(openApp), "o")
        add(menu, "Adresse fürs iPhone kopieren", #selector(copyAddress), "c")
        menu.addItem(NSMenuItem.separator())
        add(menu, "Musik am Mac anhalten", #selector(stopMusic), "")
        add(menu, "Bibliothek aktualisieren", #selector(rescan), "")
        add(menu, "Domik neu starten", #selector(restart), "r")
        menu.addItem(NSMenuItem.separator())
        add(menu, "Menüleisten-Symbol ausblenden", #selector(quit), "q")
        item.menu = menu
        if CommandLine.arguments.contains("--open") { openApp() }
    }

    func add(_ menu: NSMenu, _ title: String, _ action: Selector, _ key: String) {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
        i.target = self
        menu.addItem(i)
    }

    func menuWillOpen(_ menu: NSMenu) {
        statusLine.title = "Domik – wird geprüft …"
        let url = URL(string: "http://localhost:\(port)/api/status")!
        URLSession.shared.dataTask(with: url) { data, _, _ in
            var text = "Domik läuft nicht"
            if let d = data, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                let v = j["version"] as? String ?? ""
                let ok = j["musicOk"] as? Bool ?? true
                text = ok ? "Domik \(v) läuft ✓" : "Domik läuft – Musik-Ordner nicht lesbar"
            }
            DispatchQueue.main.async { self.statusLine.title = text }
        }.resume()
    }

    func localName() -> String {
        let n = shell("/usr/sbin/scutil", ["--get", "LocalHostName"])
        return n.isEmpty ? "localhost" : n + ".local"
    }

    @objc func openApp() {
        NSWorkspace.shared.open(URL(string: "http://localhost:\(port)")!)
    }

    @objc func copyAddress() {
        let addr = "http://\(localName()):\(port)"
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(addr, forType: .string)
        let n = NSUserNotification()
        n.title = "Adresse kopiert"
        n.informativeText = addr
        NSUserNotificationCenter.default.deliver(n)
    }

    func post(_ path: String, _ body: String) {
        var r = URLRequest(url: URL(string: "http://localhost:\(port)\(path)")!)
        r.httpMethod = "POST"
        r.httpBody = body.data(using: .utf8)
        URLSession.shared.dataTask(with: r).resume()
    }

    @objc func stopMusic() { post("/api/mac", "{\"cmd\":\"stop\"}") }
    @objc func rescan() { post("/api/rescan", "{}") }

    @objc func restart() {
        _ = shell("/bin/launchctl", ["kickstart", "-k", "gui/\(getuid())/\(agent)"])
    }

    @objc func quit() { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
