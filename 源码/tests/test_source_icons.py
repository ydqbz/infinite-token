import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


class SourceIconTests(unittest.TestCase):
    def test_builtin_icons_are_packaged_with_the_web_client(self):
        assets = Path(__file__).resolve().parents[1] / "web" / "assets"
        icons = json.loads((assets / "source-icons.json").read_text(encoding="utf-8"))
        expected = {
            "Codex", "Claude Code", "Antigravity", "Cursor", "VS Code Chat",
            "TRAE CN", "DeepSeek Harness", "ChatGPT", "Claude桌面", "Gemini桌面",
            "Kimi", "豆包", "GitHub Copilot CLI", "外部用量",
        }
        self.assertFalse(expected.difference(icons), expected.difference(icons))
        for source, filename in icons.items():
            with self.subTest(source=source):
                self.assertRegex(filename, r"^[a-z0-9-]+\.(?:svg|png)$")
                icon = assets / filename
                if icon.suffix == ".png":
                    self.assertEqual(icon.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                else:
                    self.assertEqual(ET.parse(icon).getroot().tag, "{http://www.w3.org/2000/svg}svg")
