import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "index.html"


def _script() -> str:
    html = PAGE.read_text(encoding="utf-8")
    match = re.search(r"<script>(.*?)</script>", html, re.S)
    assert match is not None
    return match.group(1)


def _run_node(source: str) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    proc = subprocess.run(
        [node, "-e", source], capture_output=True, text=True, timeout=10
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_copy_script_tolerates_missing_button() -> None:
    """#1001: missing [data-copy] must not throw at load."""
    script = _script()
    probe = """
global.document = { querySelector: () => null, getElementById: () => null };
let loadThrew = null;
try { __SCRIPT__ } catch (e) { loadThrew = String(e); }
console.log(JSON.stringify({ loadThrew }));
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    assert json.loads(out)["loadThrew"] is None


def test_copy_handler_tolerates_missing_cmd() -> None:
    """#1001: missing #cmd must not throw in the click handler."""
    script = _script()
    probe = """
const listeners = {};
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
global.document = { querySelector: () => button, getElementById: () => null,
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() {}, focus: function() {} }),
  createRange: () => ({ selectNodeContents: function(n) { this.node = n; } }),
  body: { appendChild: function() {}, removeChild: function() {} } };
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: (t) => Promise.resolve() } }, configurable: true });
global.window = { getSelection: () => ({ removeAllRanges: function() {}, addRange: function() {} }) };
__SCRIPT__
let clickThrew = null;
try { listeners['click']({ currentTarget: button }); } catch (e) { clickThrew = String(e); }
console.log(JSON.stringify({ clickThrew, text: button.textContent }));
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["clickThrew"] is None
    assert data["text"] == "Copy"


def test_quick_start_copy_fallback_selects_text_when_clipboard_api_fails():
    """Regression #613: without navigator.clipboard (insecure origin)
    or on denial, the handler only swapped the button text to
    "Press Ctrl+C" but selected nothing — so Ctrl+C copied nothing
    and the page's main conversion path dead-ended. The fallback
    must select the #cmd contents before showing the hint."""
    script = _script()
    probe = """
const listeners = {};
const code = { innerText: 'cmd-text' };
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : null),
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() { global.__selectedValue = this.value; }, focus: function() {} }),
  createRange: () => { throw new Error('Range unavailable'); },
  body: { appendChild: function() { global.__appended = true; }, removeChild: function() { global.__removed = true; } },
};
global.document.execCommand = () => false;
Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });  // insecure context: no clipboard API
const __selection = { range: null, removeAllRanges: function() { this.range = null; }, addRange: function(r) { this.range = r; } };
global.window = { getSelection: () => __selection };
__SCRIPT__
listeners['click']({ currentTarget: button });
setTimeout(() => {
  console.log(JSON.stringify({ text: button.textContent, selectedValue: global.__selectedValue || null, appended: !!global.__appended, removed: !!global.__removed }));
  process.exit(0);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert (
        data["text"] == "Press Ctrl+C/Cmd+C"
    )  # execCommand refused: nothing copied yet, selection is live for Ctrl+C
    assert data["selectedValue"] == "cmd-text"
    assert data["appended"] is True
    assert data["removed"] is False  # kept mounted so Ctrl+C copies from it


def test_quick_start_copy_uses_clipboard_api_when_available():
    """The happy path still uses navigator.clipboard and shows Copied."""
    script = _script()
    probe = """
const listeners = {};
const code = { innerText: 'cmd-text' };
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : null),
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() {}, focus: function() {} }),
  createRange: () => ({ selectNodeContents: function(n) { this.node = n; } }),
  body: { appendChild: function() {}, removeChild: function() {} },
};
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: (t) => { global.__copied = t; return Promise.resolve(); } } }, configurable: true });
const __selection = { range: null, removeAllRanges: function() { this.range = null; }, addRange: function(r) { this.range = r; } };
global.window = { getSelection: () => __selection };
__SCRIPT__
listeners['click']({ currentTarget: button });
setTimeout(() => {
  console.log(JSON.stringify({ text: button.textContent, copied: global.__copied || null }));
  process.exit(0);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["text"] == "Copied"
    assert data["copied"] == "cmd-text"


def test_quick_start_copy_fallback_textarea_is_readonly_and_cleaned_up() -> None:
    """Regression #1614: the kept fallback textarea was a bare editable
    control (in the tab order, focusable, typing overwrote the command)
    and a later clipboard-API success never removed it or returned
    focus to the button. It must be readOnly/tabIndex=-1 and the
    clipboard-success path must unmount any leftover #copy-ta."""
    script = _script()
    probe = """
const listeners = {};
const button = { textContent: 'Copy', focused: false, addEventListener: (ev, fn) => { listeners[ev] = fn; }, focus() { this.focused = true; } };
const code = { innerText: 'cmd-text' };
let clipboardOk = false;
const created = [];
const removed = [];
const body = {
  appendChild: function(el) { el.parentNode = body; global.__mounted = el; },
  removeChild: function(el) { removed.push(el); el.parentNode = null; global.__mounted = null; },
};
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : (id === 'copy-ta' ? (global.__mounted || null) : null)),
  createElement: (tag) => {
    const el = { tagName: tag, value: '', style: {}, parentNode: null, attrs: {}, select: function() {}, focus: function() {},
      setAttribute: function(k, v) { this.attrs[k] = String(v); },
      getAttribute: function(k) { return this.attrs[k]; } };
    created.push(el);
    return el;
  },
  createRange: () => { throw new Error('Range unavailable'); },
  body,
};
global.document.execCommand = () => false;
Object.defineProperty(globalThis, 'navigator', { value: {
  clipboard: { writeText: () => (clipboardOk ? Promise.resolve() : Promise.reject(new Error('denied'))) },
}, configurable: true });
global.window = { getSelection: () => ({ removeAllRanges: function() {}, addRange: function() {} }) };
__SCRIPT__
listeners['click']({ currentTarget: button });
setTimeout(() => {
  const ta = global.__mounted;
  const first = {
    mounted: !!ta,
    readOnly: ta && ta.readOnly,
    tabIndex: ta && ta.tabIndex,
    ariaHidden: ta && ta.getAttribute ? ta.getAttribute('aria-hidden') : undefined,
    label: button.textContent,
  };
  clipboardOk = true;
  listeners['click']({ currentTarget: button });
  setTimeout(() => {
    console.log(JSON.stringify({
      first,
      after: {
        mountedAfterSuccess: !!global.__mounted,
        removedCount: removed.length,
        buttonFocused: button.focused,
        label: button.textContent,
      },
    }));
    process.exit(0);
  }, 10);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["first"]["mounted"] is True
    assert data["first"]["readOnly"] is True
    assert data["first"]["tabIndex"] == -1
    assert data["first"]["ariaHidden"] == "true"
    assert data["first"]["label"] == "Press Ctrl+C/Cmd+C"
    assert data["after"]["mountedAfterSuccess"] is False
    assert data["after"]["removedCount"] >= 1
    assert data["after"]["buttonFocused"] is True
    assert data["after"]["label"] == "Copied"


def test_quick_start_copy_range_selection_shows_ctrl_c_hint():
    """Primary fallback path: Range selection succeeds, so the hint
    must appear (and the textarea legacy path must not run)."""
    script = _script()
    probe = """
const listeners = {};
const code = { innerText: 'cmd-text' };
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : null),
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() { global.__selectedValue = this.value; }, focus: function() {} }),
  createRange: () => ({ selectNodeContents: function(n) { this.node = n; } }),
  body: { appendChild: function() { global.__appended = true; }, removeChild: function() {} },
};
Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
const __selection = { range: null, removeAllRanges: function() { this.range = null; }, addRange: function(r) { this.range = r; } };
global.window = { getSelection: () => __selection };
__SCRIPT__
listeners['click']({ currentTarget: button });
setTimeout(() => {
  console.log(JSON.stringify({ text: button.textContent, appended: !!global.__appended, rangeOnCode: (__selection.range || {}).node === code }));
  process.exit(0);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["text"] == "Press Ctrl+C/Cmd+C"
    assert data["rangeOnCode"] is True
    assert data["appended"] is False  # primary path; no textarea created


def test_mobile_nav_links_stay_visible_at_small_widths() -> None:
    """Regression #884: at ≤860px the in-page nav links (#why/#how/
    #start) were `display:none` — removed from tab order and the AT —
    leaving only the GitHub link in the Primary landmark and no
    menu/disclosure replacement. The section links must stay visible
    at small widths (the header wraps instead)."""
    html = PAGE.read_text(encoding="utf-8")
    mobile = re.search(r"@media \(max-width:860px\)\{(.*?)\n\}", html, re.S)
    assert mobile is not None
    block = re.sub(r"/\*.*?\*/", "", mobile.group(1), flags=re.S)
    assert "display:none" not in block.replace(" ", "")
    # The header must be allowed to wrap so links + brand coexist.
    # Scope wrap to the header.top rule itself — other rules also use
    # flex-wrap:wrap and satisfied the old global substring check (#1548).
    header_rule = re.search(r"header\.top\{([^}]*)\}", html)
    assert header_rule is not None
    assert "display:flex" in header_rule.group(1).replace(" ", "")
    assert "flex-wrap:wrap" in header_rule.group(1).replace(" ", "")
    # The three section links live in the Primary nav and their anchor
    # targets must actually exist in the page (#1548).
    for anchor in ('href="#why"', 'href="#how"', 'href="#start"'):
        assert anchor in html
    for target in ('id="why"', 'id="how"', 'id="start"', 'id="top"'):
        assert target in html


def test_copy_fallback_failure_shows_failure_label() -> None:
    """Regression #881: if Range selection throws AND the textarea
    fallback throws (e.g. appendChild blocked), selectCmd() returns
    false and the caller only reset for true/'kept' — the button
    stayed "Copy" with no feedback. The false return must show the
    same failure label/reset as the catch path."""
    script = _script()
    probe = """
const listeners = {};
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
const code = { innerText: 'cmd-text' };
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : null),
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() {}, focus: function() {} }),
  createRange: () => { throw new Error('range blowup'); },
  body: { appendChild: function() { throw new Error('appendChild blocked'); }, removeChild: function() {} } };
global.document.execCommand = () => false;
Object.defineProperty(globalThis, 'navigator', { value: {}, configurable: true });
global.window = { getSelection: () => { throw new Error('no selection'); } };
__SCRIPT__
let clickThrew = null;
try { listeners['click']({ currentTarget: button }); } catch (e) { clickThrew = String(e); }
setTimeout(() => {
  console.log(JSON.stringify({ text: button.textContent, threw: clickThrew }));
  process.exit(0);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["threw"] is None
    assert data["text"] == "Press Ctrl+C/Cmd+C"


def test_copy_sync_clipboard_throw_routes_to_selection_fallback() -> None:
    """Regression #881: a synchronous throw from
    navigator.clipboard.writeText must route into the same .catch
    selection fallback instead of propagating out of the handler
    (skipping the fallback entirely, label stuck on "Copy")."""
    script = _script()
    probe = """
const listeners = {};
const button = { textContent: 'Copy', addEventListener: (ev, fn) => { listeners[ev] = fn; } };
const code = { innerText: 'cmd-text' };
global.document = {
  querySelector: () => button,
  getElementById: (id) => (id === 'cmd' ? code : null),
  createElement: (tag) => ({ tagName: tag, value: '', style: {}, select: function() {}, focus: function() {} }),
  createRange: () => { throw new Error('range blowup'); },
  body: { appendChild: function() {}, removeChild: function() {} } };
global.document.execCommand = () => false;
const __ta = { value: '', style: {}, parentNode: null, select: function() {}, focus: function() {} };
global.document.getElementById = (id) => (id === 'cmd' ? code : (id === 'copy-ta' ? __ta : null));
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: () => { throw new Error('sync clipboard blowup'); } } }, configurable: true });
global.window = { getSelection: () => ({ removeAllRanges: function() {}, addRange: function() {} }) };
__SCRIPT__
let clickThrew = null;
try { listeners['click']({ currentTarget: button }); } catch (e) { clickThrew = String(e); }
setTimeout(() => {
  console.log(JSON.stringify({ text: button.textContent, threw: clickThrew, taValue: __ta.value }));
  process.exit(0);
}, 10);
"""
    out = _run_node(probe.replace("__SCRIPT__", script))
    data = json.loads(out)
    assert data["threw"] is None
    assert data["text"] == "Press Ctrl+C/Cmd+C"
    assert data["taValue"] == "cmd-text"


def test_theme_color_meta_matches_light_and_dark_schemes_1560():
    """Regression #1560: the page ships a light default scheme with a
    dark media override, but declared only the dark theme-color, tinting
    mobile browser chrome wrong for light visitors. Both schemes must
    have a media-scoped theme-color matching their --bg token."""
    html = PAGE.read_text(encoding="utf-8")
    assert (
        '<meta name="theme-color" content="#f4f8fa" '
        'media="(prefers-color-scheme: light)">' in html
    )
    assert (
        '<meta name="theme-color" content="#050816" '
        'media="(prefers-color-scheme: dark)">' in html
    )
    assert '<meta name="theme-color" content="#050816">' not in html


def test_quick_start_terminal_clears_copy_button_on_small_widths():
    """Regression #1667: the Copy button (top:10px, ~28px tall) overlapped
    line 1 of the quick-start terminal below ~557px viewports. The small
    screen media block must pad the terminal pre to clear the button."""
    html = PAGE.read_text(encoding="utf-8")
    block = re.search(r"@media \(max-width:860px\)\{(.*?)\n\}", html, re.S)
    assert block is not None
    body = block.group(1)
    rule = re.search(r"\.term pre\{([^}]*)\}", body)
    assert rule is not None, "missing .term pre override in the <=860px block"
    pad = re.search(r"padding-top:\s*(\d+)px", rule.group(1))
    assert pad is not None
    # Copy button bottom edge is ~38px from the block top; line 1 must
    # start below it.
    assert int(pad.group(1)) >= 40


def test_hero_ships_responsive_webp_variants_with_png_fallback():
    """Regression #1668: the hero was a fixed 1200w/133KB PNG at every
    viewport. It must be a <picture> with 600w/1200w WebP sources and
    sizes, with the PNG kept as fallback (og:image stays on the PNG)."""
    html = PAGE.read_text(encoding="utf-8")
    root = PAGE.parent
    picture = re.search(
        r"<figure class=\"banner\">\s*<picture>(.*?)</picture>", html, re.S
    )
    assert picture is not None, "hero must be wrapped in <picture>"
    inner = picture.group(1)
    source = re.search(r"<source[^>]*>", inner)
    assert source is not None
    srcset = re.search(r'srcset="([^"]*)"', source.group(0)).group(1)
    assert "pascal-hero-600.webp 600w" in srcset
    assert "pascal-hero-1200.webp 1200w" in srcset
    assert 'sizes="' in source.group(0)
    assert 'src="assets/pascal-hero.png"' in inner

    # The referenced WebP files must exist, at the declared widths, and
    # be real WebP (RIFF....WEBP). Dimensions are read from the VP8
    # start code (width/height little-endian at bytes 26..30) or VP8X
    # canvas (bytes 24..30), with no image library dependency.
    def webp_size(data: bytes) -> tuple[int, int]:
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        chunk = data[12:16]
        if chunk == b"VP8 ":
            assert data[23:26] == b"\x9d\x01\x2a"
            return (
                int.from_bytes(data[26:28], "little") & 0x3FFF,
                int.from_bytes(data[28:30], "little") & 0x3FFF,
            )
        if chunk == b"VP8X":
            return (
                1 + int.from_bytes(data[24:27], "little"),
                1 + int.from_bytes(data[27:30], "little"),
            )
        raise AssertionError(f"unexpected WebP chunk {chunk!r}")

    for name, width in (
        ("pascal-hero-600.webp", 600),
        ("pascal-hero-1200.webp", 1200),
    ):
        path = root / "assets" / name
        assert path.exists(), name
        w, h = webp_size(path.read_bytes())
        assert (w, h) == (width, width // 2), (name, w, h)
    # og:image stays on the raster PNG for social crawlers.
    assert (
        'property="og:image" content="https://pascal.alexyy.com/assets/pascal-hero.png"'
        in html
    )
