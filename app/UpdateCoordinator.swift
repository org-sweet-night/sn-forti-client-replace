import AppKit

enum UpdateConfiguration {
    static func isValidPackage(_ asset: URL?, feed: String?) -> Bool {
        guard let asset, let feed, let source = URLComponents(string: feed),
              let target = URLComponents(url: asset, resolvingAgainstBaseURL: false),
              target.scheme == "https", target.host == "github.com", target.user == nil,
              target.password == nil, target.port == nil, target.query == nil, target.fragment == nil else { return false }
        let expected = source.path.split(separator: "/")
        let parts = target.path.split(separator: "/")
        return expected.count >= 2 && parts.count == 6 && parts[0] == expected[0] && parts[1] == expected[1]
            && parts[2] == "releases" && parts[3] == "download" && parts[5].hasSuffix(".pkg")
    }

    static func isValid(_ info: [String: Any]) -> Bool {
        guard let feed = info["SUFeedURL"] as? String,
              let url = URLComponents(string: feed), url.scheme == "https", url.host == "github.com",
              url.user == nil, url.password == nil, url.port == nil, url.query == nil, url.fragment == nil,
              let key = info["SUPublicEDKey"] as? String,
              let decoded = Data(base64Encoded: key), decoded.count == 32,
              decoded.base64EncodedString() == key else { return false }
        let parts = url.path.split(separator: "/", omittingEmptySubsequences: true)
        guard parts.count >= 6, parts[2] == "releases", parts.last == "appcast.xml" else { return false }
        return parts[3] == "download" || (parts.count == 6 && parts[3] == "latest" && parts[4] == "download")
    }

    static func releasePage(in info: [String: Any]) -> URL? {
        guard isValid(info), let feed = info["SUFeedURL"] as? String, let source = URL(string: feed) else { return nil }
        let repository = source.pathComponents.dropFirst().prefix(2).joined(separator: "/")
        return URL(string: "https://github.com")?.appendingPathComponent(repository + "/releases")
    }

    static func selfTest() {
        let key = Data(repeating: 1, count: 32).base64EncodedString()
        let valid: [String: Any] = ["SUFeedURL": "https://github.com/example/vpn/releases/download/updates/appcast.xml", "SUPublicEDKey": key]
        precondition(isValid(valid))
        precondition(releasePage(in: valid)?.absoluteString == "https://github.com/example/vpn/releases")
        var latest = valid; latest["SUFeedURL"] = "https://github.com/example/vpn/releases/latest/download/appcast.xml"
        precondition(isValid(latest))
        let feed = latest["SUFeedURL"] as? String
        precondition(isValidPackage(URL(string: "https://github.com/example/vpn/releases/download/v1/VPN.pkg"), feed: feed))
        for asset in ["https://github.com/other/vpn/releases/download/v1/VPN.pkg", "https://github.com/example/vpn/releases/download/v1/VPN.zip", "https://evil.test/example/vpn/releases/download/v1/VPN.pkg", "https://github.com/example/vpn/releases/download/v1/VPN.pkg?token=secret"] {
            precondition(!isValidPackage(URL(string: asset), feed: feed))
        }
        for feed in ["http://github.com/example/vpn/releases/download/updates/appcast.xml", "https://github.com.evil.test/example/vpn/releases/download/updates/appcast.xml", "https://user@github.com/example/vpn/releases/download/updates/appcast.xml", "https://github.com/example/vpn/releases/download/updates/appcast.xml?token=secret"] {
            var bad = valid; bad["SUFeedURL"] = feed; precondition(!isValid(bad))
        }
        var bad = valid; bad["SUPublicEDKey"] = "invalid"; precondition(!isValid(bad))
        precondition(!isValid([:]))
    }
}

@MainActor
final class UpdateCoordinator {
    static let shared = UpdateCoordinator()
    private var opening = false
    private var pendingManual = false

    func check(manually: Bool) {
        guard Bundle.main.bundleURL.path == Brand.installPath else {
            if manually { showError("请从“应用程序”中的 \(Brand.displayName) 检查更新。开发构建不执行安装更新。") }
            return
        }
        guard UpdateConfiguration.isValid(Bundle.main.infoDictionary ?? [:]) else {
            if manually { showError("自动更新尚未配置。请联系发布者提供更新源和签名公钥。") }
            return
        }
        guard !opening else { pendingManual = pendingManual || manually; return }
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/\(Brand.updaterName).app")
        if !manually, NSWorkspace.shared.runningApplications.contains(where: { $0.bundleURL == url }) { return }
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = manually
        configuration.arguments = [manually ? "--manual" : "--background"]
        opening = true
        NSWorkspace.shared.openApplication(at: url, configuration: configuration) { _, error in
            DispatchQueue.main.async {
                self.opening = false
                if let error, manually { self.showError("无法启动更新器。\(error.localizedDescription.prefix(220))") }
                if self.pendingManual { self.pendingManual = false; self.check(manually: true) }
            }
        }
    }

    private func showError(_ message: String) {
        let alert = NSAlert(); alert.messageText = "检查更新"; alert.informativeText = message
        alert.addButton(withTitle: "好"); alert.runModal()
    }
}
