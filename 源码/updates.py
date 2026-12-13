"""Background update checks against the project's public GitHub Releases."""
import copy
import hashlib
import hmac
import json
import os
import re
import tempfile
import threading
import time
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


REPOSITORY = "ydqbz/infinite-token"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
API = f"https://api.github.com/repos/{REPOSITORY}/releases"
CDN_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
MAX_ZIP_SIZE = 128 * 1024 * 1024
VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
DIGEST_RE = re.compile(r"sha256:([0-9a-f]{64})")


class UpdateError(ValueError):
    """An error safe to display in the update UI."""


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        source = urlsplit(req.full_url)
        target = urlsplit(newurl)
        latest_redirect = (req.full_url == RELEASES + "/latest"
                           and newurl.startswith(RELEASES + "/tag/v")
                           and VERSION_RE.fullmatch(newurl[len(RELEASES + "/tag/v"):]))
        if latest_redirect:
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        if (source.hostname not in {"github.com", *CDN_HOSTS}
                or target.scheme != "https" or target.hostname not in CDN_HOSTS
                or target.username is not None or target.password is not None
                or target.port not in (None, 443)):
            raise UpdateError("更新请求被重定向到非发行附件地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def version_key(version):
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise UpdateError("版本号格式无效。")
    return tuple(map(int, match.groups()))


def read_limited(response, limit):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("服务器响应超过大小限制。")
    return data


def package_for(version, assets):
    filename = f"Infinite-Token-v{version}-Windows-x64.zip"
    expected = {filename, "SHA256SUMS.txt"}
    found = {}
    for asset in assets:
        name = asset.get("name")
        if name not in expected:
            continue
        base = f"{RELEASES}/download/v{version}/"
        if (name in found or asset.get("state") != "uploaded"
                or asset.get("browser_download_url") != base + name):
            return None
        found[name] = asset
    if len(found) != 2:
        return None
    archive = found[filename]
    digest = DIGEST_RE.fullmatch(archive.get("digest") or "")
    length = archive.get("size")
    if not digest or type(length) != int or not 0 < length <= MAX_ZIP_SIZE:
        return None
    return dict(name=filename, size=length, sha256=digest[1], url=archive["browser_download_url"],
                sums=found["SHA256SUMS.txt"]["browser_download_url"])


def check_manifest(content, filename, expected):
    matches = []
    for line in content.decode("utf-8-sig").splitlines():
        parts = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?([^/\\]+)", line.strip())
        if parts and parts[2] == filename:
            matches.append(parts[1].lower())
    if matches != [expected]:
        raise UpdateError("发行包与官方SHA-256校验清单不一致。")


class ReleasePage(HTMLParser):
    """Read notes inside GitHub's release sections, never render release HTML."""
    def __init__(self):
        super().__init__()
        self.entries = {}
        self.active = None
        self.body_depth = 0
        self.next_page = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "next" in (attrs.get("rel") or "").split():
            self.next_page = True
        if tag == "section":
            tagname = (attrs.get("data-release-anchor") or "").removeprefix("release-")
            if tagname.startswith("v") and VERSION_RE.fullmatch(tagname[1:]):
                self.active = {"tag_name": tagname, "body": "", "prerelease": False}
                self.entries[tagname] = self.active
        if self.active is not None:
            if tag == "div" and (self.body_depth or attrs.get("data-test-selector") == "body-content"):
                self.body_depth += 1
            if self.body_depth and tag in ("p", "li", "br", "h1", "h2", "h3"):
                self.active["body"] += "\n"

    def handle_endtag(self, tag):
        if tag == "div" and self.body_depth:
            self.body_depth -= 1
        elif tag == "section" and not self.body_depth:
            self.active = None

    def handle_data(self, data):
        if self.active is not None:
            if self.body_depth:
                self.active["body"] += data
            elif data.strip().lower() in ("pre-release", "prerelease"):
                self.active["prerelease"] = True


def web_package(markup, version):
    filename = f"Infinite-Token-v{version}-Windows-x64.zip"
    base = f"/{REPOSITORY}/releases/download/v{version}/"
    if f'href="{base}SHA256SUMS.txt"' not in markup:
        return None
    for row in markup.split("</li>"):
        if f'href="{base}{filename}"' in row:
            hashes = set(re.findall(r"sha256:([0-9a-f]{64})\b", row))
            if len(hashes) == 1:
                return dict(name=filename, size=0, sha256=hashes.pop(),
                            url="https://github.com"+base+filename,
                            sums="https://github.com"+base+"SHA256SUMS.txt")
    return None


class UpdateManager:
    def __init__(self, directory, current_version, on_ready=None):
        self.current = current_version.removeprefix("v")
        # A locally installed preview should still see its matching stable
        # release. Remote tags and packages continue to require a stable x.y.z.
        self.current_key = version_key(self.current.removesuffix("-preview"))
        if self.current.endswith("-preview"):
            major, minor, patch = self.current_key
            self.current_key = major, minor, patch - 1
        self.directory = Path(directory)
        self.preference_file = self.directory / "update-reminders.json"
        self.on_ready = on_ready
        self.lock = threading.RLock()
        self.opener = build_opener(ReleaseRedirect())
        self.package = None
        self.state = dict(phase="idle", currentVersion=self.current, latestVersion="",
                          notes=[], showPrompt=False, downloadedBytes=0, totalBytes=0,
                          error="", canInstall=False)
        try:
            prefs = json.loads(self.preference_file.read_text("utf-8"))
        except (OSError, UnicodeError, ValueError):
            prefs = {}
        self.prefs = prefs if isinstance(prefs, dict) else {}

    def status(self):
        with self.lock:
            return copy.deepcopy(self.state)

    def installed_notes(self):
        """Only display a downloaded release's notes once that executable is running."""
        try:
            saved = json.loads((self.directory / "更新说明" / (self.current + ".json")).read_text("utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(saved, dict) or saved.get("version") != self.current:
            return []
        notes = saved.get("notes")
        if not isinstance(notes, list):
            return []
        return [item for item in notes if isinstance(item, dict)
                and isinstance(item.get("version"), str) and isinstance(item.get("body"), str)
                and item["body"].strip()]

    def _open(self, url):
        headers = {"User-Agent": "Infinite-Token-Updater/" + self.current}
        if url.startswith(API):
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        return self.opener.open(Request(url, headers=headers), timeout=25)

    def _releases(self):
        newer = {}
        for page in range(1, 101):
            with closing(self._open(f"{API}?per_page=30&page={page}")) as response:
                batch = json.loads(read_limited(response, 16 * 1024 * 1024))
                links = response.headers.get("Link", "")
            if not isinstance(batch, list):
                raise UpdateError("无法识别GitHub的发行版本列表。")
            for item in batch:
                tag = item.get("tag_name", "")
                if (item.get("draft") or item.get("prerelease") or not tag.startswith("v")
                        or not VERSION_RE.fullmatch(tag[1:])):
                    continue
                key = version_key(tag[1:])
                if key > self.current_key:
                    newer[key] = item
            if 'rel="next"' not in links:
                break
        else:
            raise UpdateError("发行列表过长，未能完整读取。")
        return [newer[key] for key in sorted(newer, reverse=True)]

    def _web_releases(self):
        # /latest excludes drafts and prereleases even when their tag looks stable.
        with closing(self._open(RELEASES + "/latest")) as response:
            latest_url = response.geturl()
        prefix = RELEASES + "/tag/v"
        if not latest_url.startswith(prefix):
            raise UpdateError("未找到GitHub正式版标签。")
        version = latest_url[len(prefix):]
        newest = version_key(version)
        if newest <= self.current_key:
            return [], None
        entries = {}
        for number in range(1, 101):
            page = ReleasePage()
            with closing(self._open(f"{RELEASES}?page={number}")) as response:
                page.feed(read_limited(response, 12 * 1024 * 1024).decode("utf-8"))
            for tag, item in page.entries.items():
                key = version_key(tag[1:])
                if self.current_key < key <= newest and not item["prerelease"]:
                    entries[key] = item
            if not page.next_page:
                break
        else:
            raise UpdateError("发行列表过长，未能完整读取。")
        if newest not in entries:
            raise UpdateError("GitHub发行列表暂未同步，请稍后重试。")
        with closing(self._open(RELEASES + "/expanded_assets/v" + version)) as response:
            pkg = web_package(read_limited(response, 4 * 1024 * 1024).decode("utf-8"), version)
        return [entries[k] for k in sorted(entries, reverse=True)], pkg

    def _background(self, worker, *args):
        def run():
            try:
                worker(*args)
            except Exception as exc:
                if isinstance(exc, UpdateError):
                    message = str(exc)
                elif isinstance(exc, HTTPError):
                    message = f"GitHub返回HTTP {exc.code}，请稍后重试。"
                elif isinstance(exc, (URLError, TimeoutError, ConnectionError)):
                    message = "连接更新服务器失败，请检查网络后重试。"
                else:
                    message = "更新未完成，请检查网络、可用磁盘空间和目录写入权限后重试。"
                with self.lock:
                    self.state.update(phase="error", error=message, showPrompt=False)
        threading.Thread(target=run, name="release-update", daemon=True).start()

    def check(self, manual=False):
        with self.lock:
            if self.state["phase"] == "checking":
                self.manual_check |= bool(manual)
            elif self.state["phase"] not in ("downloading", "installing"):
                self.manual_check = bool(manual)
                self.package = None
                self.state.update(phase="checking", error="", notes=[], showPrompt=False,
                                  latestVersion="", downloadedBytes=0, totalBytes=0, canInstall=False)
                self._background(self._check)
            return self.status()

    def _check(self):
        try:
            releases = self._releases()
            pkg = (package_for(releases[0]["tag_name"][1:], releases[0].get("assets") or [])
                   if releases else None)
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            releases, pkg = self._web_releases()
        with self.lock:
            if not releases:
                self.state.update(phase="current", latestVersion=self.current)
                return
            latest = releases[0]
            version = latest["tag_name"][1:]
            notes = [{"version": item["tag_name"][1:], "body": item.get("body") or "",
                      "url": RELEASES + "/tag/" + item["tag_name"]} for item in releases]
            self.package = pkg
            until = self.prefs.get("until", 0)
            snoozed = (self.prefs.get("later") == version and type(until) in (int, float)
                       and time.time() < until)
            prompt = self.manual_check or (self.prefs.get("skip") != version and not snoozed)
            self.state.update(phase="available", latestVersion=version, notes=notes,
                              showPrompt=prompt, totalBytes=self.package["size"] if self.package else 0,
                              canInstall=bool(self.package and self.on_ready))

    def dismiss(self, action):
        if action not in ("skip", "later"):
            raise UpdateError("未知的更新提醒选项。")
        with self.lock:
            if self.state["phase"] != "available":
                return self.status()
            version = self.state["latestVersion"]
            prefs = dict(self.prefs)
            if action == "skip":
                prefs["skip"] = version
            else:
                prefs.update(later=version, until=time.time() + 24 * 3600)
            self.directory.mkdir(parents=True, exist_ok=True)
            temp = self.preference_file.with_suffix(".tmp")
            with temp.open("w", encoding="utf-8") as stream:
                json.dump(prefs, stream)
            os.replace(temp, self.preference_file)
            self.prefs = prefs
            self.state["showPrompt"] = False
            return self.status()

    def download(self):
        with self.lock:
            if self.state["phase"] in ("downloading", "installing"):
                return self.status()
            if self.state["phase"] not in ("available", "error") or not self.package or not self.on_ready:
                raise UpdateError("当前没有可自动安装的已核验发行包。")
            self.state.update(phase="downloading", error="", downloadedBytes=0, showPrompt=False)
            self._background(self._download, self.package, self.state["latestVersion"])
            return self.status()

    def _download(self, pkg, version):
        with closing(self._open(pkg["sums"])) as response:
            check_manifest(read_limited(response, 16 * 1024), pkg["name"], pkg["sha256"])
        cache = self.directory / "更新缓存"
        cache.mkdir(parents=True, exist_ok=True)
        sha = hashlib.sha256()
        total = 0
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=cache, suffix=".part", delete=False) as output:
                temp = Path(output.name)
                with closing(self._open(pkg["url"])) as response:
                    length = pkg["size"]
                    if not length and response.headers.get("Content-Length"):
                        length = int(response.headers["Content-Length"])
                        if not 0 < length <= MAX_ZIP_SIZE:
                            raise UpdateError("发行文件大小无效。")
                        with self.lock:
                            self.state["totalBytes"] = length
                    while chunk := response.read(256 * 1024):
                        total += len(chunk)
                        if total > (length or MAX_ZIP_SIZE):
                            raise UpdateError("下载文件大小超过发行记录。")
                        output.write(chunk)
                        sha.update(chunk)
                        with self.lock:
                            self.state["downloadedBytes"] = total
            if not total or (length and total != length) or not hmac.compare_digest(sha.hexdigest(), pkg["sha256"]):
                raise UpdateError("下载文件未通过SHA-256完整性检查，请重新下载。")
            archive = cache / pkg["name"]
            os.replace(temp, archive)
            # Keep the notes offline across updater restart, including any skipped releases.
            notes_file = self.directory / "更新说明" / (version + ".json")
            notes_file.parent.mkdir(exist_ok=True)
            staging = notes_file.with_suffix(".tmp")
            staging.write_text(json.dumps({"version": version, "notes": self.status()["notes"]},
                                          ensure_ascii=False), encoding="utf-8")
            os.replace(staging, notes_file)
            self.on_ready(archive, version, pkg["sha256"])
            with self.lock:
                self.state["phase"] = "installing"
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
