import CryptoKit
import Darwin
import Foundation
import Security

private let service = "local.vpn.autoconnect"
private let systemKeychainPath = "/Library/Keychains/System.keychain"
private let installedDirectory = "/Library/Application Support/Local VPN"

private struct Failure: Error {
    let message: String
    let status: OSStatus?

    init(message: String, status: OSStatus? = nil) {
        self.message = message
        self.status = status
    }
}

private func fail(_ message: String, _ status: OSStatus? = nil) -> Never {
    if let status {
        fputs("vpn-keychain-authorization: \(message) (status \(status))\n", stderr)
    } else {
        fputs("vpn-keychain-authorization: \(message)\n", stderr)
    }
    exit(1)
}

private func require(_ condition: @autoclosure () -> Bool, _ message: String,
                     _ status: OSStatus? = nil) throws {
    if !condition() { throw Failure(message: message, status: status) }
}

private func checkedPath(_ path: String, requireExecutable: Bool) throws -> (String, stat) {
    guard path.hasPrefix("/"), !path.split(separator: "/").contains("..") else {
        throw Failure(message: "unsafe helper path")
    }
    let normalized = URL(fileURLWithPath: path).standardizedFileURL.path
    var current = "/"
    let components = normalized.split(separator: "/").map(String.init)
    var final = stat()
    for (index, component) in components.enumerated() {
        current = current == "/" ? current + component : current + "/" + component
        var info = stat()
        guard lstat(current, &info) == 0 else { throw Failure(message: "unsafe helper path") }
        let kind = info.st_mode & mode_t(S_IFMT)
        guard kind != mode_t(S_IFLNK), info.st_uid == 0 else {
            throw Failure(message: "unsafe helper path")
        }
        if info.st_mode & 0o022 != 0 {
            let allowedTemp = current == "/private/tmp" && index < components.count - 1
                && kind == mode_t(S_IFDIR) && info.st_mode & mode_t(S_ISVTX) != 0
            guard allowedTemp else { throw Failure(message: "unsafe helper path") }
        }
        final = info
    }
    guard final.st_mode & mode_t(S_IFMT) == mode_t(S_IFREG), final.st_mode & 0o111 != 0 else {
        throw Failure(message: "unsafe helper binary")
    }
    if requireExecutable {
        var attributes = stat()
        guard lstat(normalized, &attributes) == 0,
              attributes.st_mode & mode_t(S_IFMT) == mode_t(S_IFREG) else {
            throw Failure(message: "unsafe helper binary")
        }
    }
    return (normalized, final)
}

private func sha256(_ path: String) throws -> String {
    let bytes = try Data(contentsOf: URL(fileURLWithPath: path), options: .mappedIfSafe)
    return SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
}

private func verifyCodeSignature(_ path: String) throws {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/codesign")
    process.arguments = ["--verify", "--strict", path]
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    try process.run()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else { throw Failure(message: "helper signature invalid") }
}

private func profileAccount(_ value: String) -> Bool {
    let pattern = #"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"#
    return value.range(of: pattern, options: .regularExpression) != nil
}

private func accountValue(_ value: String) throws -> (String, String) {
    if value == "primary" { return ("primary", "vpn-keychain") }
    guard profileAccount(value) else { throw Failure(message: "invalid account selector") }
    return ("profile-" + value, "vpn-profile-keychain")
}

private func trustedApplication(_ path: String) throws -> SecTrustedApplication {
    var app: SecTrustedApplication?
    let status = path.withCString { SecTrustedApplicationCreateFromPath($0, &app) }
    guard status == errSecSuccess, let app else {
        throw Failure(message: "could not identify helper", status: status)
    }
    return app
}

private func trustedData(_ app: SecTrustedApplication) throws -> Data {
    var result: CFData?
    let status = SecTrustedApplicationCopyData(app, &result)
    guard status == errSecSuccess, let result else {
        throw Failure(message: "could not compare trusted helper", status: status)
    }
    return result as Data
}

private func keychainItem(_ account: String) throws -> SecKeychainItem {
    var keychain: SecKeychain?
    var status = SecKeychainOpen(systemKeychainPath, &keychain)
    guard status == errSecSuccess, let keychain else {
        throw Failure(message: "could not open system keychain", status: status)
    }
    var item: SecKeychainItem?
    status = service.withCString { serviceName in
        account.withCString { accountName in
            SecKeychainFindGenericPassword(keychain, UInt32(service.utf8.count), serviceName,
                                           UInt32(account.utf8.count), accountName, nil, nil, &item)
        }
    }
    guard status == errSecSuccess, let item else {
        throw Failure(message: "credential item not found", status: status)
    }
    return item
}

private struct DecryptACL {
    let applications: CFArray?
    let description: CFString
    let promptSelector: SecKeychainPromptSelector
}

private func decryptACLs(_ item: SecKeychainItem, access: inout SecAccess?) throws -> [DecryptACL] {
    let status = SecKeychainItemCopyAccess(item, &access)
    guard status == errSecSuccess, let access else {
        throw Failure(message: "could not read item access rules", status: status)
    }
    var result: [DecryptACL] = []
    for acl in try accessRules(access) {
        let authorizations = SecACLCopyAuthorizations(acl) as? [CFString] ?? []
        guard authorizations.contains(where: { CFEqual($0, kSecACLAuthorizationDecrypt) }) else { continue }
        var applications: CFArray?
        var description: CFString?
        var selector = SecKeychainPromptSelector(rawValue: 0)
        let status = SecACLCopyContents(acl, &applications, &description, &selector)
        guard status == errSecSuccess, let description else {
            throw Failure(message: "could not inspect decrypt access rule", status: status)
        }
        result.append(DecryptACL(applications: applications,
                                 description: description, promptSelector: selector))
    }
    guard !result.isEmpty else { throw Failure(message: "decrypt rule is missing") }
    return result
}

private func accessRules(_ access: SecAccess) throws -> [SecACL] {
    var list: CFArray?
    let status = SecAccessCopyACLList(access, &list)
    guard status == errSecSuccess, let entries = list as? [SecACL] else {
        throw Failure(message: "could not enumerate item access rules", status: status)
    }
    return entries
}

private func matchCount(_ applications: CFArray?, identity: Data) throws -> Int? {
    guard let applications else { return nil } // nil means all applications are trusted.
    guard let values = applications as? [SecTrustedApplication] else {
        throw Failure(message: "invalid trusted application list")
    }
    var matches = 0
    for value in values where try trustedData(value) == identity { matches += 1 }
    return matches
}

private func installedHelper(_ name: String) -> String {
    installedDirectory + "/" + name
}

private func addDecryptRule(_ access: SecAccess, helper: SecTrustedApplication,
                            description: CFString, selector: SecKeychainPromptSelector) throws {
    var acl: SecACL?
    let create = SecACLCreateWithSimpleContents(access, [helper] as CFArray, description, selector, &acl)
    guard create == errSecSuccess, let acl else {
        throw Failure(message: "could not create helper rule", status: create)
    }
    let restrict = SecACLUpdateAuthorizations(acl, [kSecACLAuthorizationDecrypt] as CFArray)
    guard restrict == errSecSuccess else {
        throw Failure(message: "could not restrict helper rule", status: restrict)
    }
}

private func run(mode: String, newHelperPath: String, accountSelector: String, expectedHash: String) throws {
    guard geteuid() == 0 else { throw Failure(message: "root required") }
    guard expectedHash.range(of: #"^[0-9a-fA-F]{64}$"#, options: .regularExpression) != nil else {
        throw Failure(message: "invalid expected hash")
    }
    let (account, helperName) = try accountValue(accountSelector)
    let (candidate, _) = try checkedPath(newHelperPath, requireExecutable: true)
    guard URL(fileURLWithPath: candidate).lastPathComponent == helperName else {
        throw Failure(message: "helper does not match account type")
    }
    guard try sha256(candidate).caseInsensitiveCompare(expectedHash) == .orderedSame else {
        throw Failure(message: "helper hash mismatch")
    }
    try verifyCodeSignature(candidate)
    let candidateIdentity = try trustedApplication(candidate)
    let candidateData = try trustedData(candidateIdentity)
    let oldPath = installedHelper(helperName)
    let oldIdentity: SecTrustedApplication? = {
        guard let (path, _) = try? checkedPath(oldPath, requireExecutable: true) else { return nil }
        return try? trustedApplication(path)
    }()
    let oldData = try oldIdentity.map(trustedData)

    let item = try keychainItem(account)
    var access: SecAccess?
    let rules = try decryptACLs(item, access: &access)
    if mode == "audit" {
        let newMatches = try rules.compactMap { try matchCount($0.applications, identity: candidateData) }
        let oldMatches = try oldData.map { identity in
            try rules.compactMap { try matchCount($0.applications, identity: identity) }.reduce(0, +)
        }
        let current = newMatches.count == rules.count ? String(newMatches.reduce(0, +)) : "all-apps"
        print("audit: decrypt_acls=\(rules.count) old_helper_matches=\(oldMatches.map(String.init) ?? "unknown") new_helper_matches=\(current)")
        return
    }
    guard mode == "authorize" else { throw Failure(message: "invalid operation") }
    if rules.contains(where: { $0.applications == nil }) {
        print("authorize: already authorized by all-apps ACL; unchanged")
        return
    }
    guard let access else { throw Failure(message: "missing access object") }
    // Existing decrypt rules can also grant other operations. Keep their trusted applications intact.
    try addDecryptRule(access, helper: candidateIdentity, description: rules[0].description,
                       selector: rules[0].promptSelector)
    let persistStatus = SecKeychainItemSetAccess(item, access)
    guard persistStatus == errSecSuccess else {
        throw Failure(message: "could not save helper rule", status: persistStatus)
    }
    print("authorize: helper added to decrypt ACL; credential data unchanged")
}

private func selfTest() throws {
    let legacy = try trustedApplication("/usr/bin/codesign")
    let candidate = try trustedApplication("/usr/bin/security")
    let name = "VPN ACL self-test" as CFString
    let selector = SecKeychainPromptSelector(rawValue: 0)
    var value: SecAccess?
    let code = SecAccessCreate(name, [legacy] as CFArray, &value)
    guard code == errSecSuccess, let access = value else { throw Failure(message: "self-test access", status: code) }
    for _ in 0..<3 {
        try addDecryptRule(access, helper: legacy, description: name, selector: selector)
    }
    let before = try accessRules(access)
    let decryptCount = before.filter { rule in
        (SecACLCopyAuthorizations(rule) as? [CFString] ?? []).contains { CFEqual($0, kSecACLAuthorizationDecrypt) }
    }.count
    try require(decryptCount == 4, "self-test requires four original decrypt rules")
    try addDecryptRule(access, helper: candidate, description: name, selector: selector)
    let after = try accessRules(access)
    try require(after.count == before.count + 1 && before.allSatisfy { original in
        after.contains { CFEqual($0, original) }
    }, "self-test changed existing ACL entries")
    guard let added = after.first(where: { acl in !before.contains { CFEqual($0, acl) } }),
          let operations = SecACLCopyAuthorizations(added) as? [CFString], operations.count == 1,
          CFEqual(operations[0], kSecACLAuthorizationDecrypt) else {
        throw Failure(message: "self-test helper rule is not decrypt-only")
    }
    var apps: CFArray?
    var description: CFString?
    var promptSelector = selector
    let contents = SecACLCopyContents(added, &apps, &description, &promptSelector)
    try require(contents == errSecSuccess && apps.map { CFArrayGetCount($0) } == 1,
                "self-test helper rule must authorize exactly one application")
    let matches = try matchCount(apps, identity: trustedData(candidate))
    try require(matches == 1, "self-test helper rule must authorize the candidate")
    print("credential authorization self-test passed")
}

let args = Array(CommandLine.arguments.dropFirst())
if args == ["--self-test"] {
    do { try selfTest(); exit(0) }
    catch let error as Failure { fail(error.message, error.status) }
    catch { fail("self-test failed") }
}
guard args.count == 5, args[0] == "--audit" || args[0] == "--authorize",
      args[3] == "--expected-sha256" else {
    fputs("usage: vpn-keychain-authorization --audit|--authorize NEWHELPER ACCOUNT --expected-sha256 HASH\n", stderr)
    exit(2)
}
do {
    try run(mode: args[0] == "--audit" ? "audit" : "authorize",
            newHelperPath: args[1], accountSelector: args[2], expectedHash: args[4])
} catch let error as Failure {
    fail(error.message, error.status)
} catch {
    fail("operation failed")
}
