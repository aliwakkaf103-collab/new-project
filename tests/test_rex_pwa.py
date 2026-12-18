import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app

NOW = 1_800_000_000.0
STATIC = Path(__file__).parents[1] / "rex" / "static"


class ShellParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.links = []
        self.live_regions = 0
        self.positive_tabindex = []
        self.label_depth = 0
        self.label_targets = set()
        self.unlabelled_inputs = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            self.ids.add(values["id"])
        if tag == "a":
            self.links.append(values)
        if "aria-live" in values:
            self.live_regions += 1
        if "tabindex" in values and int(values["tabindex"]) > 0:
            self.positive_tabindex.append(values["tabindex"])
        if tag == "label":
            self.label_depth += 1
            if values.get("for"):
                self.label_targets.add(values["for"])
        if (
            tag == "input" and values.get("type") != "hidden"
            and self.label_depth == 0 and not values.get("aria-label")
            and values.get("id") not in self.label_targets
        ):
            self.unlabelled_inputs.append(values)

    def handle_endtag(self, tag):
        if tag == "label":
            self.label_depth -= 1


def contrast(foreground: str, background: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        channels = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]

    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_manifest_and_shell_are_local_arabic_and_keyboard_reachable(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        manifest = client.get("/manifest.webmanifest").json()
        page = client.get("/").text
    assert manifest["lang"] == "ar" and manifest["dir"] == "rtl"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"].startswith("./") and manifest["scope"].startswith("./")
    assert all(icon["src"].startswith("./") for icon in manifest["icons"])
    assert "push" not in manifest
    parser = ShellParser()
    parser.feed(page)
    assert "main-content" in parser.ids
    assert any(link.get("href") == "#main-content" for link in parser.links)
    assert parser.live_regions >= 1
    assert not parser.positive_tabindex
    assert not parser.unlabelled_inputs


def test_warning_and_focus_colors_meet_accessible_contrast():
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    variables = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css))
    focus = re.search(r"outline:\s*3px solid\s*(#[0-9a-fA-F]{6})", css).group(1)
    for foreground, background in (
        (variables["muted"], variables["paper"]),
        (variables["muted"], variables["card"]),
        (variables["gold"], variables["paper"]),
        (variables["gold"], variables["card"]),
    ):
        assert contrast(foreground, background) >= 4.5
    for background in (variables["paper"], variables["card"]):
        assert contrast(focus, background) >= 3
    assert contrast("#ffffff", variables["green"]) >= 4.5
    assert contrast("#ffffff", variables["danger"]) >= 4.5


def test_service_worker_offline_navigation_and_api_bypass():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the service-worker contract check")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const listeners = {};
const stored = new Map();
const cache = {
  addAll: async (assets) => assets.forEach((asset) => stored.set(asset, {text: async () => 'cached shell', ok: true})),
  put: async (key, value) => stored.set(key, value),
};
global.self = {
  location: {origin: 'https://rex.test'},
  addEventListener: (name, callback) => { listeners[name] = callback; },
  skipWaiting: async () => {},
  clients: {claim: async () => {}},
};
global.caches = {
  open: async () => cache,
  keys: async () => [],
  delete: async () => true,
  match: async (key) => stored.get(key),
};
vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
  let installing;
  listeners.install({waitUntil: (promise) => { installing = promise; }});
  await installing;
  let apiHandled = false;
  listeners.fetch({
    request: {method: 'GET', url: 'https://rex.test/api/memories', mode: 'same-origin'},
    respondWith: () => { apiHandled = true; },
  });
  if (apiHandled) throw new Error('API request was intercepted');
  global.fetch = async () => { throw new Error('offline'); };
  let navigation;
  listeners.fetch({
    request: {method: 'GET', url: 'https://rex.test/', mode: 'navigate'},
    respondWith: (promise) => { navigation = promise; },
  });
  const response = await navigation;
  if (!response || await response.text() !== 'cached shell') throw new Error('offline shell missing');
  console.log('service-worker contract ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""
    result = subprocess.run(
        [node, "-e", harness, str(STATIC / "sw.js")],
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "service-worker contract ok" in result.stdout
