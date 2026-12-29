import Foundation

extension Backend {

    // ---------------------------------------------------------------- components.json / local_patches.json
    func loadComponentVersions() -> [String: String] {
        var data: [String: String] = [:]
        for c in ComponentDef.all { data[c.key] = c.defaultValue }
        if let raw = Paths.readJSON(p("components.json")) {
            for c in ComponentDef.all { if let v = raw[c.key] as? String, !v.isEmpty { data[c.key] = v } }
        }
        let env = EnvFile.read(p(".env"))
        if let tag = env["PS5UPLOAD_TAG"], !tag.isEmpty, Paths.readJSON(p("components.json"))?["ps5upload"] == nil {
            data["ps5upload"] = tag.hasPrefix("v") ? tag : "v" + tag
        }
        return data
    }

    func saveComponentVersion(key: String, tag: String) {
        var data = loadComponentVersions()
        data[key] = tag
        var out: [String: String] = [:]
        for c in ComponentDef.all { out[c.key] = data[c.key] ?? c.defaultValue }
        Paths.writeJSON(p("components.json"), out)
    }

    func pr54Enabled() -> Bool {
        (Paths.readJSON(p("local_patches.json"))?["pr54"] as? Bool) ?? true
    }

    func savePr54(_ enabled: Bool) {
        Paths.writeJSON(p("local_patches.json"), ["pr54": enabled])
    }

    func applyPr54(_ enabled: Bool) throws {
        let base = p("patches/pr54/" + (enabled ? "patched" : "upstream"))
        guard fm.fileExists(atPath: base) else { throw NSError(domain: "panel", code: 1, userInfo: [NSLocalizedDescriptionKey: "Каталог патча не найден: \(base)"]) }
        for rel in PR54_FILES {
            let src = base + "/" + rel, dst = p("web/site/" + rel)
            guard fm.fileExists(atPath: src) else { throw NSError(domain: "panel", code: 2, userInfo: [NSLocalizedDescriptionKey: "Файл патча не найден: \(src)"]) }
            Paths.ensureDir((dst as NSString).deletingLastPathComponent)
            if fm.fileExists(atPath: dst) { try fm.removeItem(atPath: dst) }
            try fm.copyItem(atPath: src, toPath: dst)
        }
        savePr54(enabled)
    }

    // ---------------------------------------------------------------- GitHub releases
    func assetName(_ comp: ComponentDef, tag: String) -> String? {
        if !comp.asset.isEmpty { return comp.asset }
        if !comp.assetTemplate.isEmpty {
            let ver = tag.hasPrefix("v") ? String(tag.dropFirst()) : tag
            return comp.assetTemplate.replacingOccurrences(of: "{ver}", with: ver)
        }
        return nil
    }

    func fetchJSON(_ url: String, timeout: Double = 25) -> Any? {
        let r = Shell.run("/usr/bin/curl", ["-fsSL", "-m", "\(Int(timeout))", "-H", "User-Agent: PS5-Jailbreak-Installer", "-H", "Accept: application/vnd.github+json", url], timeout: timeout + 5)
        guard r.code == 0, let data = r.out.data(using: .utf8) else { return nil }
        return try? JSONSerialization.jsonObject(with: data)
    }

    func fetchReleasesAPI(_ comp: ComponentDef) -> [[String: Any]]? {
        let url = "https://api.github.com/repos/\(comp.repo)/releases?per_page=30"
        guard let arr = fetchJSON(url) as? [[String: Any]] else { return nil }
        var out: [[String: Any]] = []
        for rel in arr {
            guard let tag = rel["tag_name"] as? String, !tag.isEmpty, (rel["draft"] as? Bool) != true else { continue }
            guard let name = assetName(comp, tag: tag) else { continue }
            let assets = rel["assets"] as? [[String: Any]] ?? []
            guard let asset = assets.first(where: { ($0["name"] as? String) == name }) else { continue }
            out.append([
                "tag": tag,
                "asset_name": asset["name"] as? String ?? name,
                "asset_url": asset["browser_download_url"] as? String ?? "",
                "size": asset["size"] as? Int ?? 0,
                "name": rel["name"] as? String ?? tag,
                "body": rel["body"] as? String ?? "",
                "html_url": rel["html_url"] as? String ?? "",
                "published_at": rel["published_at"] as? String ?? "",
            ])
        }
        return out
    }

    func fetchReleasesAtom(_ comp: ComponentDef) -> [[String: Any]]? {
        let url = "https://github.com/\(comp.repo)/releases.atom"
        let r = Shell.run("/usr/bin/curl", ["-fsSL", "-m", "25", "-H", "User-Agent: PS5-Jailbreak-Installer", "-H", "Accept: application/atom+xml", url], timeout: 30)
        guard r.code == 0, let data = r.out.data(using: .utf8) else { return nil }
        let parser = AtomParser()
        let xml = XMLParser(data: data)
        xml.delegate = parser
        xml.parse()
        var out: [[String: Any]] = []
        for e in parser.entries {
            guard let tag = e["tag"], !tag.isEmpty, let name = assetName(comp, tag: tag) else { continue }
            let enc = tag.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? tag
            let encName = name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name
            out.append([
                "tag": tag,
                "asset_name": name,
                "asset_url": "https://github.com/\(comp.repo)/releases/download/\(enc)/\(encName)",
                "size": 0,
                "name": tag,
                "body": e["body"] ?? "",
                "html_url": e["href"] ?? "https://github.com/\(comp.repo)/releases",
                "published_at": e["published"] ?? "",
            ])
        }
        return out.isEmpty ? nil : out
    }

    func loadReleaseCache() -> [String: Any] { Paths.readJSON(configDir + "/releases-cache.json") ?? [:] }

    func saveReleaseCache(_ data: [String: Any]) { Paths.writeJSON(configDir + "/releases-cache.json", data) }

    func fetchComponentReleases(_ comp: ComponentDef) -> [[String: Any]]? {
        var cache = loadReleaseCache()
        var apiError: String? = nil
        if let rels = fetchReleasesAPI(comp) {
            if !rels.isEmpty {
                cache[comp.key] = rels
                saveReleaseCache(cache)
                return rels
            }
            return []
        } else {
            apiError = "GitHub API недоступен"
        }
        if let rels = fetchReleasesAtom(comp) {
            cache[comp.key] = rels
            saveReleaseCache(cache)
            return rels
        }
        if let cached = cache[comp.key] as? [[String: Any]], !cached.isEmpty { return cached }
        _ = apiError
        return nil
    }

    func fetchAllReleases() {
        if componentsReleasesBusy { return }
        componentsReleasesBusy = true
        componentsStatus = "Загрузка версий с GitHub…"
        emit?("updates", ["status": componentsStatus, "busy": true])
        work.async {
            for (idx, comp) in ComponentDef.all.enumerated() {
                if let rels = self.fetchComponentReleases(comp) {
                    DispatchQueue.main.async {
                        self.releases[comp.key] = rels
                        self.emit?("releases", ["key": comp.key, "releases": rels, "index": idx])
                    }
                    self.log("\(comp.name): найдено версий \(rels.count)")
                } else {
                    self.log("\(comp.name): ошибка GitHub — не удалось получить список версий")
                }
            }
            DispatchQueue.main.async {
                self.componentsReleasesBusy = false
                self.componentsStatus = "Версии загружены. Можно выбирать и устанавливать."
                self.emit?("updates", ["status": self.componentsStatus, "busy": false])
            }
        }
    }

    // ---------------------------------------------------------------- download / install
    func downloadComponent(_ url: String, to target: String, timeout: Double = 600) -> Int? {
        Paths.ensureDir((target as NSString).deletingLastPathComponent)
        let tmp = target + ".download"
        let r = Shell.run("/usr/bin/curl", ["-fsSL", "-m", "\(Int(timeout))", "-o", tmp, url], timeout: timeout + 5)
        if r.code != 0 {
            try? fm.removeItem(atPath: tmp)
            log("ОШИБКА загрузки: \(r.out)")
            return nil
        }
        let size = ((try? fm.attributesOfItem(atPath: tmp))?[.size] as? Int) ?? 0
        if fm.fileExists(atPath: target) { try? fm.removeItem(atPath: target) }
        do { try fm.moveItem(atPath: tmp, toPath: target) } catch { log("ОШИБКА: \(error.localizedDescription)"); return nil }
        return size
    }

    func installComponent(_ key: String, tag: String) {
        guard let comp = ComponentDef.all.first(where: { $0.key == key }) else { return }
        if busy { return }
        guard let rel = (releases[key] ?? []).first(where: { ($0["tag"] as? String) == tag }), let url = rel["asset_url"] as? String else {
            log("Компоненты: сначала выберите версию из списка.")
            return
        }
        if comp.localOnly {
            log("\(comp.name): версия уже входит в бандл с патчем 14.40/14.42. Обновление с upstream отключено.")
            return
        }
        if mode == "native" && key == "ps5upload" {
            log("PS5Upload: в native-режиме движок обновляется вместе с новым бандлом. Отдельное обновление helper доступно в Docker-режиме.")
            return
        }
        startTask("Установка \(comp.name) \(tag)") {
            let target = self.p(comp.target)
            self.log("Скачивание \(comp.name) \(tag)…")
            guard let size = self.downloadComponent(url, to: target) else { return }
            self.log("Сохранено \(comp.target.split(separator: "/").last ?? "") (\(size) байт)")
            self.saveComponentVersion(key: key, tag: tag)
            var msg = "\(comp.name) \(tag) установлен. \(comp.note)"
            let inst = self.active
            if inst.kind == "remote" {
                self.log("Синхронизация компонента с удалённым сервером…")
                do {
                    try self.remoteUpload(inst, local: target, rel: comp.target)
                    if key == "payloadmanager" { try self.remoteUpload(inst, local: self.p("web/site/src/main.js"), rel: "web/site/src/main.js") }
                    var versions: [String: String] = self.remoteComponentVersions(inst) ?? [:]
                    versions[key] = tag
                    try self.remoteWrite(inst, rel: "components.json", text: (try JSONSerialization.data(withJSONObject: versions, options: [.prettyPrinted, .sortedKeys])).utf8String + "\n")
                    if comp.envTag {
                        try self.remoteUpdateEnvTag(inst, tag: tag)
                        self.log("Перезапуск PS5Upload на удалённом сервере…")
                        let rc = self.remoteCompose(inst, args: ["up", "-d", "ps5upload"])
                        if rc != 0 { self.log("ОШИБКА: не удалось обновить PS5Upload на сервере") }
                    }
                    msg += " Синхронизировано с удалённым сервером."
                } catch {
                    self.log("ОШИБКА синхронизации с сервером: \(error.localizedDescription)")
                }
            } else if comp.envTag && self.mode != "native" {
                var ver = tag
                if ver.hasPrefix("v") { ver.removeFirst() }
                self.setEnvValue("PS5UPLOAD_TAG", ver)
                let (ok, _) = self.dockerReady()
                if ok, let pref = self.composePrefix().0 {
                    self.log("Обновление контейнера PS5Upload…")
                    let rc = self.runStreaming(pref + ["-p", "ps5-jailbreak", "-f", self.p("docker-compose.user.yml"), "up", "-d", "ps5upload"])
                    msg += rc == 0 ? " Движок PS5Upload перезапущен." : " Не удалось перезапустить PS5Upload."
                } else {
                    msg += " Docker сейчас недоступен; движок подхватит версию при следующем запуске."
                }
            }
            self.log(msg)
            self.emit?("component_installed", ["key": key, "tag": tag])
        }
    }

    func setEnvValue(_ key: String, _ value: String) {
        let path = p(".env")
        guard var text = try? String(contentsOfFile: path, encoding: .utf8) else { return }
        var lines = text.components(separatedBy: "\n")
        var found = false
        for (i, line) in lines.enumerated() where line.hasPrefix(key + "=") {
            lines[i] = "\(key)=\(value)"; found = true
        }
        if !found { lines.append("\(key)=\(value)") }
        text = lines.joined(separator: "\n")
        try? text.write(toFile: path, atomically: true, encoding: .utf8)
    }

    func applyPr54FromPanel(_ enabled: Bool) {
        startTask("ElNino WebKit-страница") {
            do {
                try self.applyPr54(enabled)
                self.log("ElNino WebKit-страница: применён вариант \(enabled ? "PR #54 (локальный)" : "upstream")")
                let inst = self.active
                if inst.kind == "remote" {
                    for rel in PR54_FILES { try? self.remoteUpload(inst, local: self.p("web/site/" + rel), rel: "web/site/" + rel) }
                    try? self.remoteUpload(inst, local: self.p("local_patches.json"), rel: "local_patches.json")
                }
                self.emit?("pr54", ["enabled": enabled])
            } catch {
                self.log("ОШИБКА: \(error.localizedDescription)")
            }
        }
    }
}

extension Data {
    var utf8String: String { String(data: self, encoding: .utf8) ?? "" }
}

/// Tiny Atom feed reader for the GitHub releases fallback (no API).
final class AtomParser: NSObject, XMLParserDelegate {
    var entries: [[String: String]] = []
    private var current: [String: String] = [:]
    private var text = ""
    private var inEntry = false
    private var inLink = false

    func parser(_ parser: XMLParser, didStartElement elementName: String, namespaceURI: String?, qualifiedName qName: String?, attributes attributeDict: [String: String] = [:]) {
        text = ""
        if elementName == "entry" { inEntry = true; current = [:] }
        if elementName == "link" && inEntry && (attributeDict["rel"] == nil || attributeDict["rel"] == "alternate") {
            if current["href"] == nil { current["href"] = attributeDict["href"] }
        }
        if elementName == "content" || elementName == "summary" { inLink = true }
    }

    func parser(_ parser: XMLParser, foundCharacters string: String) { text += string }

    func parser(_ parser: XMLParser, didEndElement elementName: String, namespaceURI: String?, qualifiedName qName: String?) {
        guard inEntry else { return }
        switch elementName {
        case "entry":
            let href = current["href"] ?? ""
            if let last = href.split(separator: "/").last, href.contains("/releases/tag/") { current["tag"] = String(last) }
            if current["tag"] == nil { current["tag"] = current["title"] }
            entries.append(current); inEntry = false
        case "id":
            let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
            if let tagPart = t.split(separator: "/").last, t.contains("/releases/tag/") { current["tag"] = String(tagPart) }
        case "title": current["title"] = text.trimmingCharacters(in: .whitespacesAndNewlines)
        case "updated": if current["published"] == nil { current["published"] = text.trimmingCharacters(in: .whitespacesAndNewlines) }
        case "published": current["published"] = text.trimmingCharacters(in: .whitespacesAndNewlines)
        case "content", "summary":
            let plain = text.replacingOccurrences(of: "<[^>]+>", with: " ", options: .regularExpression)
            current["body"] = plain.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines)
            inLink = false
        default: break
        }
    }
}
