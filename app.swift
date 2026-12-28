// The Mac window for Spotify Agent: starts web.py and shows its page. Built by make_app.py.
import AVFoundation
import Cocoa
import Speech
import WebKit

let info = Bundle.main.infoDictionary!
let folder = info["AgentFolder"] as! String
let python = info["AgentPython"] as! String
let logFile = info["AgentLog"] as! String
let address = URL(string: "http://127.0.0.1:8765")!

// Web speech does not work in this window, so the page's microphone button is given a
// stand-in that asks the Mac to listen instead.
let speechBridge = """
window.SpeechRecognition = class {
  start() { window.listener = this; webkit.messageHandlers.mic.postMessage("start"); }
  stop() { webkit.messageHandlers.mic.postMessage("stop"); }
};
"""

final class Listener: NSObject, WKScriptMessageHandler {
    weak var web: WKWebView?
    let speech = SFSpeechRecognizer()
    let engine = AVAudioEngine()
    var request: SFSpeechAudioBufferRecognitionRequest?
    var task: SFSpeechRecognitionTask?

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.body as? String == "start" { askThenStart() } else { finish() }
    }

    // macOS asks you once for each of these.
    func askThenStart() {
        SFSpeechRecognizer.requestAuthorization { status in
            AVCaptureDevice.requestAccess(for: .audio) { microphone in
                DispatchQueue.main.async {
                    if status == .authorized && microphone { self.start() } else { self.fail("not-allowed") }
                }
            }
        }
    }

    func start() {
        finish(tellPage: false)
        guard let speech = speech, speech.isAvailable else { return fail("service-not-allowed") }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0 && format.sampleRate > 0 else { return fail("audio-capture") }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        // Keep the sound on this Mac when it can do the work itself.
        if speech.supportsOnDeviceRecognition { request.requiresOnDeviceRecognition = true }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in request.append(buffer) }
        engine.prepare()
        do { try engine.start() } catch {
            input.removeTap(onBus: 0)
            return fail("audio-capture")
        }
        self.request = request
        task = speech.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, self.request === request else { return }
                if let text = result?.bestTranscription.formattedString, !text.isEmpty { self.heard(text) }
                if error != nil || result?.isFinal == true { self.finish() }
            }
        }
    }

    func finish(tellPage: Bool = true) {
        guard request != nil else { return }
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        task?.cancel()
        request = nil
        task = nil
        if tellPage { run("window.listener.onend()") }
    }

    func heard(_ text: String) {
        // Sent as JSON so that nothing spoken can be read as code.
        guard let data = try? JSONSerialization.data(withJSONObject: [[["transcript": text]]]),
              let results = String(data: data, encoding: .utf8) else { return }
        run("window.listener.onresult({results: \(results)})")
    }

    func fail(_ reason: String) { run("window.listener.onerror({error: '\(reason)'})") }

    func run(_ script: String) { web?.evaluateJavaScript(script, completionHandler: nil) }
}

final class App: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    let listener = Listener()
    var tries = 0

    func applicationDidFinishLaunching(_ note: Notification) {
        let settings = WKWebViewConfiguration()
        settings.userContentController.add(listener, name: "mic")
        settings.userContentController.addUserScript(
            WKUserScript(source: speechBridge, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame: .zero, configuration: settings)
        listener.web = web
        web.uiDelegate = self
        web.navigationDelegate = self

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 760),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Spotify Agent"
        window.appearance = NSAppearance(named: .darkAqua)
        window.minSize = NSSize(width: 360, height: 520)
        window.contentView = web
        window.isReleasedWhenClosed = false  // closing keeps the agent running for the phone
        window.center()
        window.setFrameAutosaveName("main")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startServer()
        load()
    }

    func startServer() {
        let check = Process()
        check.executableURL = URL(fileURLWithPath: "/usr/sbin/lsof")
        check.arguments = ["-ti", "tcp:8765", "-sTCP:LISTEN"]
        check.standardOutput = FileHandle.nullDevice
        try? check.run()
        check.waitUntilExit()
        if check.terminationStatus == 0 { return }  // already running

        if !FileManager.default.fileExists(atPath: logFile) {
            FileManager.default.createFile(atPath: logFile, contents: nil)
        }
        let log = FileHandle(forWritingAtPath: logFile)
        log?.seekToEndOfFile()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [folder + "/web.py", "--no-browser"]
        process.standardOutput = log
        process.standardError = log
        try? process.run()
        server = process
    }

    func load() { web.load(URLRequest(url: address)) }

    // The server takes a moment to start, so keep trying for half a minute.
    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        tries += 1
        if tries < 60 {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.load() }
        } else {
            let alert = NSAlert()
            alert.messageText = "Spotify Agent did not start"
            alert.informativeText = "See " + logFile
            alert.runModal()
        }
    }

    // The page asks before it removes anything.
    func webView(_ view: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationWillTerminate(_ note: Notification) { server?.terminate() }
}

// Without an Edit menu, copy and paste do not work in the window.
func menus() -> NSMenu {
    let bar = NSMenu()
    func add(_ title: String, _ items: [(String, Selector, String)]) {
        let menu = NSMenu(title: title)
        for (name, action, key) in items { menu.addItem(withTitle: name, action: action, keyEquivalent: key) }
        let item = NSMenuItem()
        item.submenu = menu
        bar.addItem(item)
    }
    add("Spotify Agent", [("Hide Spotify Agent", #selector(NSApplication.hide(_:)), "h"),
                          ("Quit Spotify Agent", #selector(NSApplication.terminate(_:)), "q")])
    add("Edit", [("Undo", Selector(("undo:")), "z"), ("Cut", #selector(NSText.cut(_:)), "x"),
                 ("Copy", #selector(NSText.copy(_:)), "c"), ("Paste", #selector(NSText.paste(_:)), "v"),
                 ("Select All", #selector(NSText.selectAll(_:)), "a")])
    add("Window", [("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
                   ("Close", #selector(NSWindow.performClose(_:)), "w")])
    return bar
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.mainMenu = menus()
app.run()
