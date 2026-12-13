import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from updates import API, RELEASES, ReleaseRedirect, UpdateError, UpdateManager, package_for, web_package


DATA = b"portable test archive contents"
DIGEST = hashlib.sha256(DATA).hexdigest()


def release(version, **extra):
    name = f"Infinite-Token-v{version}-Windows-x64.zip"
    base = f"{RELEASES}/download/v{version}/"
    return {"tag_name": "v"+version, "body": "Change notes for "+version, "assets": [
        {"name": name, "size": len(DATA), "digest": "sha256:"+DIGEST, "state": "uploaded",
         "browser_download_url": base+name},
        {"name": "SHA256SUMS.txt", "state": "uploaded", "browser_download_url": base+"SHA256SUMS.txt"}],
        **extra}


class Response(io.BytesIO):
    def __init__(self, body, headers=None, url=""):
        super().__init__(body)
        self.headers = headers or {}
        self.url = url

    def geturl(self):
        return self.url


def settle(manager):
    end = time.monotonic() + 4
    while time.monotonic() < end:
        state = manager.status()
        if state["phase"] not in ("checking", "downloading"):
            return state
        time.sleep(.004)
    raise AssertionError("background operation did not finish")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.handoffs = []
        self.manager = self.manager_for()
        self.releases = [release("1.3.0"), release("1.11.0"), release("1.2.0"),
                         release("1.13.0", draft=True), release("1.12.0", prerelease=True),
                         release("1.14.0-beta"), release("01.20.0")]
        self.bytes = DATA
        self.manifest = f"{DIGEST}  Infinite-Token-v1.11.0-Windows-x64.zip\n".encode()

    def test_local_preview_receives_matching_stable_release(self):
        preview = UpdateManager(self.directory, "1.5.0-preview", None)
        preview._open = self.open
        self.releases = [release("1.4.3"), release("1.5.0-preview"), release("1.6.0", prerelease=True)]
        self.assertEqual(preview._releases(), [])
        stable = release("1.5.0")
        self.releases.append(stable)
        self.assertEqual(preview._releases(), [stable])
        self.assertEqual(preview.status()["currentVersion"], "1.5.0-preview")

    def manager_for(self):
        def ready(path, version, sha):
            self.handoffs.append((path, version, sha))
        manager = UpdateManager(self.directory, "1.2.0", ready)
        manager._open = self.open
        return manager

    def open(self, url):
        if url.startswith(API):
            return Response(json.dumps(self.releases).encode())
        if url.endswith("SHA256SUMS.txt"):
            return Response(self.manifest)
        if url.endswith(".zip"):
            return Response(self.bytes)
        raise AssertionError("unexpected request")

    def check(self, manual=False):
        self.manager.check(manual)
        return settle(self.manager)

    def test_stable_version_order_history_and_current(self):
        state = self.check()
        self.assertEqual([r["version"] for r in state["notes"]], ["1.11.0", "1.3.0"])
        self.assertTrue(state["canInstall"] and state["showPrompt"])
        self.releases = [release("1.0.0")]
        self.assertEqual(self.check()["phase"], "current")
        with self.assertRaises(UpdateError):
            self.manager.download()

    def test_pagination_does_not_follow_supplied_external_links(self):
        urls = []
        def paged(url):
            urls.append(url)
            if url.endswith("page=1"):
                return Response(json.dumps([release("1.3.0")]).encode(),
                                {"Link": '<https://example.invalid/next>; rel="next"'})
            return Response(json.dumps([release("1.4.0")]).encode())
        self.manager._open = paged
        self.assertEqual(self.check()["latestVersion"], "1.4.0")
        self.assertEqual(urls,[API+"?per_page=30&page=1", API+"?per_page=30&page=2"])

    def test_skip_survives_restart_and_manual_override(self):
        self.check()
        self.manager.dismiss("skip")
        self.manager = self.manager_for()
        self.assertFalse(self.check()["showPrompt"])
        self.assertTrue(self.check(True)["showPrompt"])
        self.releases.append(release("2.0.0"))
        self.assertTrue(self.check()["showPrompt"])

    def test_snooze_expires(self):
        self.check()
        with patch("updates.time.time", return_value=1000):
            self.manager.dismiss("later")
            self.assertFalse(self.check()["showPrompt"])
        self.manager = self.manager_for()
        with patch("updates.time.time", return_value=1000+86401):
            self.assertTrue(self.check()["showPrompt"])

    def test_download_handoff(self):
        self.check()
        self.manager.download()
        state = settle(self.manager)
        self.assertEqual(state["phase"], "installing")
        path, version, sha = self.handoffs[0]
        self.assertEqual((path.read_bytes(), version, sha), (DATA, "1.11.0", DIGEST))
        self.assertEqual(state["downloadedBytes"], state["totalBytes"])
        self.assertEqual(self.manager.installed_notes(), [])
        restarted = UpdateManager(self.directory, version)
        self.assertEqual(restarted.installed_notes(), state["notes"])

    def test_corrupt_file_cleanup_and_retry(self):
        self.check()
        self.bytes = b"!"*len(DATA)
        self.manager.download()
        self.assertEqual(settle(self.manager)["phase"], "error")
        self.assertFalse(self.handoffs)
        self.assertEqual(list((self.directory/"更新缓存").iterdir()), [])
        self.bytes = DATA
        self.manager.download()
        self.assertEqual(settle(self.manager)["phase"], "installing")

    def test_wrong_manifest_and_oversized_download(self):
        self.check()
        self.manifest = self.manifest.replace(DIGEST.encode(), b"0"*64)
        self.manager.download()
        self.assertIn("校验清单", settle(self.manager)["error"])
        self.manifest = self.manifest.replace(b"0"*64, DIGEST.encode())
        self.bytes += b"+"
        self.manager.download()
        self.assertIn("超过", settle(self.manager)["error"])
        self.assertFalse(self.handoffs)

    def test_redirect_and_asset_pinning(self):
        assets = release("1.7.0")["assets"]
        assets[0]["browser_download_url"] += "?download=bogus"
        self.assertIsNone(package_for("1.7.0", assets))
        redirect = ReleaseRedirect()
        request = Request(RELEASES+"/download/v1.3.0/SHA256SUMS.txt")
        for target in ("https://example.org/asset", "http://objects.githubusercontent.com/foo",
                       "https://example.org@objects.githubusercontent.com/file"):
            with self.assertRaises(UpdateError):
                redirect.redirect_request(request, None, 302, "", {}, target)

    def test_offline_and_source_mode(self):
        def offline(_):
            raise URLError("offline")
        self.manager._open = offline
        self.assertEqual(self.check()["phase"], "error")
        self.manager = UpdateManager(self.directory, "1.2.0")
        self.manager._open = self.open
        self.assertFalse(self.check()["canInstall"])

    def test_simultaneous_download_and_check_only_install_once(self):
        wait = threading.Event()
        passed = threading.Event()
        self.check()
        def slow(url):
            if url.endswith(".zip"):
                passed.set()
                wait.wait(2)
            return self.open(url)
        self.manager._open = slow
        self.manager.download()
        self.assertTrue(passed.wait(2))
        self.assertEqual(self.manager.check(True)["phase"], "downloading")
        self.assertEqual(self.manager.download()["phase"], "downloading")
        wait.set()
        self.assertEqual(settle(self.manager)["phase"], "installing")
        self.assertEqual(len(self.handoffs), 1)

    def test_website_rate_limit_fallback_with_checksum(self):
        version = "1.11.0"
        name = f"Infinite-Token-v{version}-Windows-x64.zip"
        base = "/ydqbz/infinite-token/releases/download/v"+version+"/"
        markup = (f'<li><a href="{base+name}">zip</a> sha256:{DIGEST}</li>'
                  f'<li><a href="{base}SHA256SUMS.txt">hash</a></li>')
        page = ('<section data-release-anchor="release-v1.11.0"><div data-test-selector="body-content">'
                '<p>Official update</p></div></section><section data-release-anchor="release-v1.7.0">'
                'Pre-release</section><section data-release-anchor="release-v1.5.0">'
                '<div data-test-selector="body-content">Older update</div></section>')
        def website(url):
            if url.startswith(API):
                raise HTTPError(url, 403, "limited", {}, None)
            if url.endswith("/latest"):
                return Response(b"", url=RELEASES+"/tag/v"+version)
            if "?page=1" in url:
                return Response(page.encode())
            if "/expanded_assets/" in url:
                return Response(markup.encode())
            return self.open(url)
        self.manager._open = website
        state = self.check()
        self.assertEqual([n["version"] for n in state["notes"]], ["1.11.0", "1.5.0"])
        self.assertTrue(state["canInstall"])
        self.assertIsNone(web_package(markup.replace(DIGEST, "unknown"), version))
        self.manager.download()
        self.assertEqual(settle(self.manager)["phase"], "installing")
