import Cocoa
import Darwin
import WebKit

private func findFreeLoopbackPort() -> UInt16 {
    let sock = socket(AF_INET, SOCK_STREAM, 0)
    guard sock >= 0 else { return 8765 }
    defer { close(sock) }

    var addr = sockaddr_in()
    addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = 0
    addr.sin_addr = in_addr(s_addr: UInt32(INADDR_LOOPBACK).bigEndian)

    let bindRes = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            bind(sock, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
        }
    }
    guard bindRes == 0 else { return 8765 }

    var boundAddr = sockaddr_in()
    var len = socklen_t(MemoryLayout<sockaddr_in>.size)
    let nameRes = withUnsafeMutablePointer(to: &boundAddr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            getsockname(sock, $0, &len)
        }
    }
    guard nameRes == 0 else { return 8765 }
    return UInt16(bigEndian: boundAddr.sin_port)
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var serverProcess: Process?
    private var logHandle: FileHandle?
    private var serverPort: UInt16 = 0
    private var isTerminating = false
    private var pageLoaded = false

    private let appBg = NSColor(srgbRed: 0.047, green: 0.055, blue: 0.078, alpha: 1.0) // #0c0e14

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = NSAppearance(named: .darkAqua)
        buildMenuBar()
        buildMainWindow()
        launchBackendAndLoad()
    }

    func applicationWillTerminate(_ notification: Notification) {
        isTerminating = true
        stopBackendServer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            window.makeKeyAndOrderFront(nil)
        }
        return true
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // Keep audio playback alive like Apple Music / Spotify when clicking red close button; Cmd+Q quits.
        sender.orderOut(nil)
        return false
    }

    // MARK: - Window & Menu

    private func buildMainWindow() {
        let contentRect = NSRect(x: 0, y: 0, width: 1360, height: 880)
        window = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "YTM Local"
        window.minSize = NSSize(width: 960, height: 640)
        window.backgroundColor = appBg
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("YTMLocalMainWindow")

        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")

        webView = WKWebView(frame: window.contentView?.bounds ?? contentRect, configuration: cfg)
        webView.autoresizingMask = [.width, .height]
        webView.setValue(false, forKey: "drawsBackground")
        webView.uiDelegate = self
        webView.navigationDelegate = self
        if #available(macOS 13.3, *) {
            webView.isInspectable = true
        }

        let loadingHTML = """
        <!doctype html>
        <html><head><meta charset="utf-8"><style>
        html,body{margin:0;height:100%;background:#0c0e14;color:#8f9bb3;font-family:-apple-system,sans-serif;
        display:flex;align-items:center;justify-content:center;flex-direction:column;gap:10px;}
        .title{color:#eef2ff;font-size:16px;font-weight:600;letter-spacing:0.3px;}
        .sub{font-size:12px;color:#00e5ff;}
        </style></head><body>
        <div class="title">YTM Local</div>
        <div class="sub">Starting local FastAPI audio engine...</div>
        </body></html>
        """
        webView.loadHTMLString(loadingHTML, baseURL: nil)

        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func buildMenuBar() {
        let mainMenu = NSMenu()

        // App Menu
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About YTM Local", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Hide YTM Local", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quit YTM Local", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        // Edit Menu (enables Cmd+C/V/X/A/Z inside WKWebView inputs)
        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        // View Menu
        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "View")
        viewMenu.addItem(withTitle: "Reload", action: #selector(reloadWebView), keyEquivalent: "r")
        viewMenu.addItem(NSMenuItem.separator())
        viewMenu.addItem(withTitle: "Zoom In", action: #selector(zoomIn), keyEquivalent: "=")
        viewMenu.addItem(withTitle: "Zoom Out", action: #selector(zoomOut), keyEquivalent: "-")
        viewMenu.addItem(withTitle: "Actual Size", action: #selector(zoomReset), keyEquivalent: "0")
        viewMenu.addItem(NSMenuItem.separator())
        viewMenu.addItem(withTitle: "Toggle Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = viewMenu

        // Window Menu
        let winItem = NSMenuItem()
        mainMenu.addItem(winItem)
        let winMenu = NSMenu(title: "Window")
        winMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = winMenu

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = winMenu
    }

    @objc private func reloadWebView() {
        if pageLoaded {
            webView.reload()
        } else if serverPort > 0, let url = URL(string: "http://127.0.0.1:\(serverPort)/") {
            webView.load(URLRequest(url: url))
        }
    }

    @objc private func zoomIn() {
        webView.pageZoom = min(2.0, webView.pageZoom + 0.1)
    }

    @objc private func zoomOut() {
        webView.pageZoom = max(0.6, webView.pageZoom - 0.1)
    }

    @objc private func zoomReset() {
        webView.pageZoom = 1.0
    }

    // MARK: - Backend Process Management

    private func resolveBackendPaths() -> (backendDir: URL, pythonBin: URL)? {
        let fm = FileManager.default
        let env = ProcessInfo.processInfo.environment

        // Resolve bundled relocatable Python first so the .app never depends on external venvs
        var pythonBin: URL? = nil
        if let resURL = Bundle.main.resourceURL {
            let bundledPy = resURL.appendingPathComponent("python/bin/python3.12")
            let venvPy = resURL.appendingPathComponent("venv/bin/python")
            if fm.isExecutableFile(atPath: bundledPy.path) {
                pythonBin = bundledPy
            } else if fm.isExecutableFile(atPath: venvPy.path) {
                pythonBin = venvPy
            }
        }

        // Optional live-repo override for instant hot-patching without breaking the signed .app seal:
        // set YTM_LOCAL_BACKEND_DIR or write repo path into ~/.ytm_player/dev_backend_path
        let devPathFile = fm.homeDirectoryForCurrentUser.appendingPathComponent(".ytm_player/dev_backend_path")
        var overrideDir: String? = env["YTM_LOCAL_BACKEND_DIR"]
        if (overrideDir == nil || overrideDir?.isEmpty == true),
           let raw = try? String(contentsOf: devPathFile, encoding: .utf8) {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                overrideDir = (trimmed as NSString).expandingTildeInPath
            }
        }
        if let dirPath = overrideDir, !dirPath.isEmpty {
            let dirURL = URL(fileURLWithPath: dirPath, isDirectory: true)
            if fm.fileExists(atPath: dirURL.appendingPathComponent("app/main.py").path) {
                if let py = pythonBin {
                    return (dirURL, py)
                }
                let repoPy = dirURL.appendingPathComponent(".venv/bin/python")
                if fm.isExecutableFile(atPath: repoPy.path) {
                    return (dirURL, repoPy)
                }
            }
        }

        if let resURL = Bundle.main.resourceURL {
            let backend = resURL.appendingPathComponent("backend", isDirectory: true)
            if fm.fileExists(atPath: backend.appendingPathComponent("app/main.py").path),
               let py = pythonBin {
                return (backend, py)
            }
        }

        // Fallback if binary is launched outside a bundled .app during development
        var dir = URL(fileURLWithPath: CommandLine.arguments[0]).deletingLastPathComponent()
        for _ in 0..<6 {
            let mainPy = dir.appendingPathComponent("app/main.py")
            let venvPy = dir.appendingPathComponent(".venv/bin/python")
            if fm.fileExists(atPath: mainPy.path) && fm.isExecutableFile(atPath: venvPy.path) {
                return (dir, venvPy)
            }
            dir.deleteLastPathComponent()
        }
        return nil
    }

    private func openServerLogURL() -> URL {
        let fm = FileManager.default
        let logsRoot = fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/YTM Local", isDirectory: true)
        try? fm.createDirectory(at: logsRoot, withIntermediateDirectories: true)
        let logURL = logsRoot.appendingPathComponent("server.log")
        if !fm.fileExists(atPath: logURL.path) {
            fm.createFile(atPath: logURL.path, contents: nil)
        }
        return logURL
    }

    private func launchBackendAndLoad() {
        guard let paths = resolveBackendPaths() else {
            showFatalError(
                title: "YTM Local Bundle Incomplete",
                message: "Could not locate bundled backend (`app/main.py`) or Python virtual environment (`venv/bin/python`)."
            )
            return
        }

        serverPort = findFreeLoopbackPort()
        let logURL = openServerLogURL()
        // Truncate previous session log cleanly on each launch
        try? Data().write(to: logURL)
        logHandle = try? FileHandle(forWritingTo: logURL)

        let proc = Process()
        proc.executableURL = paths.pythonBin
        proc.arguments = [
            "-B",
            "-m", "uvicorn",
            "app.main:app",
            "--app-dir", paths.backendDir.path,
            "--host", "127.0.0.1",
            "--port", "\(serverPort)",
            "--log-level", "info",
        ]
        proc.currentDirectoryURL = paths.backendDir

        var env = ProcessInfo.processInfo.environment
        let extraBins = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/Library/Frameworks/Python.framework/Versions/3.14/bin",
            "/opt/homebrew/opt/python@3.14/bin",
            paths.pythonBin.deletingLastPathComponent().path,
        ].joined(separator: ":")
        let existingPath = env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = "\(extraBins):\(existingPath)"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["YTM_LOCAL_APP"] = "1"
        proc.environment = env

        if let lh = logHandle {
            proc.standardOutput = lh
            proc.standardError = lh
        }

        proc.terminationHandler = { [weak self] p in
            Task { @MainActor [weak self] in
                guard let self else { return }
                if !self.isTerminating && !self.pageLoaded {
                    let tail = self.readLogTail(logURL: logURL)
                    self.showFatalError(
                        title: "YTM Local Server Failed (exit \(p.terminationStatus))",
                        message: tail.isEmpty ? "See \(logURL.path) for details." : tail
                    )
                }
            }
        }

        do {
            try proc.run()
            serverProcess = proc
            pollUntilReady(port: serverPort, logURL: logURL, attempt: 0)
        } catch {
            showFatalError(
                title: "Failed to Start Python Backend",
                message: "\(error.localizedDescription)\n\nPython: \(paths.pythonBin.path)"
            )
        }
    }

    private func pollUntilReady(port: UInt16, logURL: URL, attempt: Int) {
        if isTerminating { return }
        if let proc = serverProcess, !proc.isRunning {
            return
        }
        if attempt >= 120 {
            let tail = readLogTail(logURL: logURL)
            showFatalError(
                title: "Server Startup Timed Out",
                message: tail.isEmpty ? "Timed out waiting for http://127.0.0.1:\(port)/api/health" : tail
            )
            return
        }

        guard let healthURL = URL(string: "http://127.0.0.1:\(port)/api/health") else { return }
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 1.0

        URLSession.shared.dataTask(with: req) { [weak self] _, resp, _ in
            let ok = (resp as? HTTPURLResponse)?.statusCode == 200
            Task { @MainActor [weak self] in
                guard let self, !self.isTerminating else { return }
                if ok {
                    self.pageLoaded = true
                    if let appURL = URL(string: "http://127.0.0.1:\(port)/") {
                        self.webView.load(URLRequest(url: appURL))
                    }
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
                        self?.pollUntilReady(port: port, logURL: logURL, attempt: attempt + 1)
                    }
                }
            }
        }.resume()
    }

    private func stopBackendServer() {
        guard let proc = serverProcess else { return }
        let pid = proc.processIdentifier
        if proc.isRunning {
            proc.terminate()
            let deadline = Date().addingTimeInterval(1.5)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning && pid > 0 {
                kill(pid, SIGKILL)
            }
        }
        serverProcess = nil
        try? logHandle?.close()
        logHandle = nil
    }

    private func readLogTail(logURL: URL) -> String {
        guard let txt = try? String(contentsOf: logURL, encoding: .utf8) else { return "" }
        let lines = txt.split(separator: "\n", omittingEmptySubsequences: false).suffix(18)
        return lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func showFatalError(title: String, message: String) {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "Quit")
        alert.runModal()
        NSApp.terminate(nil)
    }

    // MARK: - WKUIDelegate (alert / confirm / prompt)

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "YTM Local"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window) { _ in
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "YTM Local"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { resp in
            completionHandler(resp == .alertFirstButtonReturn)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "YTM Local"
        alert.informativeText = prompt
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.window.initialFirstResponder = input

        alert.beginSheetModal(for: window) { resp in
            completionHandler(resp == .alertFirstButtonReturn ? input.stringValue : nil)
        }
    }

    // MARK: - WKNavigationDelegate

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let host = url.host ?? ""
        if url.scheme == "about" || host == "127.0.0.1" || host == "localhost" {
            decisionHandler(.allow)
            return
        }
        if navigationAction.navigationType == .linkActivated,
           url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.regular)
    let delegate = AppDelegate()
    app.delegate = delegate
    app.run()
}
