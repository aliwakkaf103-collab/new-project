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
        self.duplicate_ids = []
        self.links = []
        self.live_regions = 0
        self.positive_tabindex = []
        self.label_depth = 0
        self.label_targets = set()
        self.controls = []
        self.aria_labelledby = []
        self.buttons_without_type = []
        self.external_assets = []
        self.unlabelled_inputs = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            if values["id"] in self.ids:
                self.duplicate_ids.append(values["id"])
            self.ids.add(values["id"])
        if tag == "a":
            self.links.append(values)
        if "aria-live" in values:
            self.live_regions += 1
        if "aria-labelledby" in values:
            self.aria_labelledby.extend(values["aria-labelledby"].split())
        if "tabindex" in values and int(values["tabindex"]) > 0:
            self.positive_tabindex.append(values["tabindex"])
        if tag == "label":
            self.label_depth += 1
            if values.get("for"):
                self.label_targets.add(values["for"])
        if tag in {"input", "select", "textarea"}:
            self.controls.append((tag, values, self.label_depth))
        if tag == "button" and not values.get("type"):
            self.buttons_without_type.append(values)
        if tag in {"script", "img", "link"}:
            asset = values.get("src") or values.get("href") or ""
            if asset.startswith(("https://", "http://", "//")):
                self.external_assets.append(asset)
        if (
            tag == "input" and values.get("type") != "hidden"
            and self.label_depth == 0 and not values.get("aria-label")
            and values.get("id") not in self.label_targets
        ):
            self.unlabelled_inputs.append(values)

    def handle_endtag(self, tag):
        if tag == "label":
            self.label_depth -= 1

    def unlabelled_controls(self):
        result = []
        for tag, values, label_depth in self.controls:
            if tag == "input" and values.get("type") == "hidden":
                continue
            if (
                label_depth == 0 and not values.get("aria-label")
                and not values.get("aria-labelledby")
                and values.get("id") not in self.label_targets
            ):
                result.append((tag, values))
        return result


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
    assert not parser.unlabelled_controls()
    assert not parser.duplicate_ids
    assert not parser.buttons_without_type
    assert set(parser.aria_labelledby) <= parser.ids
    assert not parser.external_assets


def test_warning_and_focus_colors_meet_accessible_contrast():
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    # Each mode's colors are compared only against that mode's own
    # backgrounds: merging both :root blocks into one dict let the dark
    # values overwrite the light ones and paired the light focus color
    # with dark paper, which never occurs on screen.
    light_css, _, dark_css = css.partition("@media (prefers-color-scheme: dark)")
    modes = (
        # (variables, focus outline color) per mode
        (
            dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", light_css)),
            re.search(r"outline:\s*3px solid\s*(#[0-9a-fA-F]{6})", light_css).group(1),
        ),
        (
            dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", dark_css)),
            re.search(r"outline-color:\s*(#[0-9a-fA-F]{6})", dark_css).group(1),
        ),
    )
    for variables, focus in modes:
        for foreground, background in (
            (variables["muted"], variables["paper"]),
            (variables["muted"], variables["card"]),
            (variables["gold"], variables["paper"]),
            (variables["gold"], variables["card"]),
        ):
            assert contrast(foreground, background) >= 4.5
        for background in (variables["paper"], variables["card"]):
            assert contrast(focus, background) >= 3
    # Primary and warning/delete button text against its own background,
    # in each mode. Colors are read from the actual button rules (dark
    # overrides replace the light text color; backgrounds stay variable
    # driven), so a future palette change is checked, not assumed.
    def rule_color(css_part, selector, prop):
        match = re.search(
            re.escape(selector) + r"[^}]*\b" + prop + r":\s*([^;}]+)", css_part
        )
        return match.group(1).strip() if match else None

    def resolve(value, variables):
        var = re.fullmatch(r"var\(--([\w-]+)\)", value)
        if var:
            return variables[var.group(1)]
        return "#ffffff" if value == "#fff" else value

    for css_part, (variables, _focus) in zip((light_css, dark_css), modes):
        for selector in (".primary", ".danger"):
            background = resolve(
                rule_color(light_css, selector, "background"), variables
            )
            text = rule_color(css_part, selector, "color") or rule_color(
                light_css, selector, "color"
            )
            assert contrast(resolve(text, variables), background) >= 4.5
        hover = rule_color(css_part, ".primary:hover", "background")
        if hover:
            text = rule_color(css_part, ".primary", "color") or rule_color(
                light_css, ".primary", "color"
            )
            assert contrast(resolve(text, variables), resolve(hover, variables)) >= 4.5
    input_focus = re.search(r"input:focus, textarea:focus \{([^}]+)\}", css).group(1)
    assert "outline: 3px solid #7f5b00" in input_focus
    assert "outline: none" not in input_focus
    assert "main:focus { outline: none" not in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_service_worker_offline_navigation_and_api_bypass():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the service-worker contract check")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const listeners = {};
const origin = 'https://rex.test';
const keyOf = (key) => new URL(typeof key === 'string' ? key : key.url, origin + '/').href;
const stored = new Map();
const cache = {
  addAll: async (assets) => assets.forEach((asset) => stored.set(keyOf(asset), {text: async () => 'cached shell', ok: true})),
  put: async (key, value) => stored.set(keyOf(key), value),
  match: async (key) => stored.get(keyOf(key)),
};
global.self = {
  location: {origin},
  addEventListener: (name, callback) => { listeners[name] = callback; },
  skipWaiting: async () => {},
  clients: {claim: async () => {}},
};
global.caches = {
  open: async () => cache,
  keys: async () => [],
  delete: async () => true,
  match: async (key) => stored.get(keyOf(key)),
};
vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
  let installing;
  listeners.install({waitUntil: (promise) => { installing = promise; }});
  await installing;
  const ignoredRequests = [
    {method: 'GET', url: origin + '/api', mode: 'same-origin'},
    {method: 'GET', url: origin + '/api/memories', mode: 'same-origin'},
    {method: 'POST', url: origin + '/api/memories', mode: 'same-origin'},
    {method: 'GET', url: 'https://other.test/', mode: 'cors'},
  ];
  for (const request of ignoredRequests) {
    let handled = false;
    listeners.fetch({request, respondWith: () => { handled = true; }});
    if (handled) throw new Error('request was intercepted: ' + request.url);
  }
  global.fetch = async () => { throw new Error('offline'); };
  let navigation;
  listeners.fetch({
    request: {method: 'GET', url: origin + '/', mode: 'navigate'},
    respondWith: (promise) => { navigation = promise; },
  });
  const response = await navigation;
  if (!response || await response.text() !== 'cached shell') throw new Error('offline shell missing');
  let asset;
  listeners.fetch({
    request: {method: 'GET', url: origin + '/styles.css?v=20', mode: 'same-origin'},
    respondWith: (promise) => { asset = promise; },
  });
  const assetResponse = await asset;
  if (!assetResponse || await assetResponse.text() !== 'cached shell') throw new Error('offline asset missing');
  console.log('service-worker contract ok');
})().catch((error) => { console.error(error); process.exit(1); });
"""
    result = subprocess.run(
        [node, "-e", harness, str(STATIC / "sw.js")],
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "service-worker contract ok" in result.stdout
