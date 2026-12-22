"""Web UI in a real browser: renders without errors, passes axe, matches its screenshots.

Update screenshots after an intended UI change: task e2e -- --update-screenshots
"""

import io
import shutil
import threading
from pathlib import Path

import pytest
from axe_playwright_python.sync_playwright import Axe
from PIL import Image, ImageChops
from werkzeug.serving import make_server

import web_config

ROOT = Path(__file__).resolve().parent.parent
SHOTS = Path(__file__).resolve().parent / "__screenshots__"
PAGES = {"home": "/", "remote": "/remote"}
VIEWPORTS = {"desktop": {"viewport": {"width": 1280, "height": 800}}, "mobile": "Pixel 7"}
MAX_DIFF_RATIO = 0.01


def _blank_frame() -> bytes:
    # A dark 64x32 panel at the server's 8x scale, so the preview has the same size every run
    buf = io.BytesIO()
    Image.new("RGB", (512, 256)).save(buf, format="PNG")
    return buf.getvalue()


BLANK_FRAME = _blank_frame()


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    config_file = tmp_path_factory.mktemp("config") / "config.json"
    shutil.copy(ROOT / "config" / "config.template.json", config_file)
    web_config.CONFIG_FILE = str(config_file)
    web_config.display_controller = None
    server = make_server("127.0.0.1", 0, web_config.app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def matches_screenshot(png: bytes, name: str, update: bool) -> None:
    path = SHOTS / name
    if update or not path.exists():
        assert update, f"no baseline screenshot {name}; create it with --update-screenshots"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(png)
        return
    actual_path = path.with_suffix(".actual.png")
    actual_path.write_bytes(png)
    expected, actual = Image.open(path).convert("RGB"), Image.open(actual_path).convert("RGB")
    assert expected.size == actual.size, f"{name}: size {actual.size}, expected {expected.size}"
    changed = sum(1 for px in ImageChops.difference(expected, actual).getdata() if px != (0, 0, 0))
    ratio = changed / (expected.width * expected.height)
    assert ratio <= MAX_DIFF_RATIO, f"{name}: {ratio:.2%} of pixels differ (see {actual_path.name})"
    actual_path.unlink()


@pytest.mark.parametrize("viewport", VIEWPORTS)
@pytest.mark.parametrize("page_name", PAGES)
def test_page(playwright, browser, base_url, page_name, viewport, request):
    options = VIEWPORTS[viewport]
    context = browser.new_context(**(playwright.devices[options] if isinstance(options, str) else options))
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # No panel in tests, so /api/preview.png is a 503; the page re-polls it ~3x/second and the
    # screenshot caught it loading or broken at random. Serve a fixed frame instead.
    page.route("**/api/preview.png*", lambda route: route.fulfill(content_type="image/png", body=BLANK_FRAME))
    page.goto(base_url + PAGES[page_name])  # not "networkidle": the dashboard polls the server
    if page_name == "home":
        page.wait_for_function("document.getElementById('livePreview').naturalWidth > 0")

    results = Axe().run(page, options={"runOnly": ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]})
    serious = [
        f"{v['id']}: {len(v['nodes'])} ({v['nodes'][0]['target']})"
        for v in results.response["violations"]
        if v["impact"] in ("serious", "critical")
    ]
    assert serious == []
    matches_screenshot(page.screenshot(), f"{page_name}-{viewport}.png", request.config.getoption("update_screenshots"))
    assert errors == []
    context.close()
