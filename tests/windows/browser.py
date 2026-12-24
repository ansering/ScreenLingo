"""Browser acceptance with the actual packaged Windows helper and no registry writes."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright
from release import ROOT, ORIGIN, native, send, receive

sys.path.insert(0, str(ROOT / "tests/browser"))
from regression import PlayerFixture, fixture, toolbar, open_browser
from toolbar import wait_until


@contextmanager
def relay(app, work):
    # Only the native port is bridged. Keep all requests, replies and the real UI unchanged.
    with native(app) as proc:
        send(proc, type="models", action="inventory")
        inventory = receive(proc)
    extension = work / "extension"
    shutil.copytree(app / "extension", extension)
    platform = extension / "platform.js"
    with platform.open("a", encoding="utf8") as script:
        script.write("""
if (globalThis.document) {
  globalThis.qaRequests = [];
  Object.defineProperty(chrome.runtime, 'connectNative', {value: name => ({
    onMessage: {addListener(fn) {globalThis.qaReply = fn;}},
    onDisconnect: {addListener(fn) {}},
    postMessage(msg) {qaRequests.push([name, msg]);}
  })});
  Object.defineProperty(chrome.runtime, 'sendNativeMessage', {value: async (name, msg) => {
    if (name !== 'com.screenlingo.desktop' || msg.action !== 'inventory') throw Error('Unexpected message');
    return """ + json.dumps(inventory) + """;
  }});
}
""")
    with TemporaryDirectory(dir=work) as session:
        os.environ["TEMP"] = os.environ["TMP"] = session
        yield extension


def dispatch(page, proc, action):
    wait_until(page, lambda: page.evaluate("globalThis.qaRequests?.length > 0"), "No request for " + action)
    name, command = page.evaluate("qaRequests.shift()")
    assert name == "com.screenlingo.desktop" and command["action"] == action, command
    send(proc, **command)
    while True:
        result = receive(proc)
        page.evaluate("reply => qaReply(reply)", result)
        if result["type"] == "catalog" or action == "download":
            assert not result.get("error"), result.get("error")
            return


def run(pw, app, channel, extension, url, assets):
    with open_browser(pw, channel, extension) as (video, eid), native(app) as proc:
        assert f"chrome-extension://{eid}/" == ORIGIN
        ctx = video.context
        wait_until(video, lambda: any(p.url.endswith("/models.html") for p in ctx.pages),
                   "Initial management page did not open", timeout_ms=12000)
        center = next(p for p in ctx.pages if p.url.endswith("/models.html"))
        center.set_default_timeout(12000)
        errors = []
        center.on("pageerror", lambda e: errors.append(str(e)))
        dispatch(center, proc, "list")
        print("Center:", center.locator("#connection").text_content(), center.locator("#notice").text_content(),
              center.locator("#installed").text_content(), flush=True)
        assert "已连接" in center.locator("#connection").text_content()
        folder = Path(center.locator("#path").text_content())
        assert folder == app.parent / "本地用户数据/ScreenLingo/Models", folder
        center.set_viewport_size({"width":1340, "height":920})
        center.screenshot(path=app.parent / f"models-{channel}.png", full_page=True)
        center.set_viewport_size({"width":480, "height":720})
        assert center.evaluate("document.documentElement.scrollWidth <= innerWidth")
        center.set_viewport_size({"width":1260, "height":900})
        if assets:
            assert center.locator('#item-parakeet[data-state="ready"]').count() == 1
            center.locator("#item-parakeet .actions button").first.click()
            center.locator("#item-parakeet .preferred").wait_for()
            print("PASS  installed speech model, set preferred")
        else:
            assert center.locator('[data-state="empty"]').count() == 5
            assert not list(folder.glob("*"))
            center.locator("#item-small").get_by_role("button", name="导入").click()
            assert "silero_vad_v6.onnx" in center.locator("#files").text_content()
            center.locator("dialog button[value=cancel]").click()
            center.locator("#devices").click()
            dispatch(center, proc, "devices")
            names = center.locator("#backend option").all_text_contents()
            selected = center.locator("#backend option").last.get_attribute("value")
            print("Device menu:", names)
            center.select_option("#backend", selected)
            dispatch(center, proc, "backend")
            assert center.is_enabled("#backend")
            center.reload()
            dispatch(center, proc, "list")
            assert center.input_value("#backend") == selected
            center.select_option("#backend", "cpu")
            dispatch(center, proc, "backend")
            assert center.is_enabled("#backend")
            print("PASS  no automatic download, import details, saved device and responsive layout")
            center.locator("#item-small").get_by_role("button", name="下载").click()
            dispatch(center, proc, "download")
            center.locator("#item-small .pause").wait_for(timeout=30000)
            center.locator("#item-small .pause").click()
            dispatch(center, proc, "pause")
            center.locator('#item-small[data-state="paused"]').wait_for(timeout=40000)
            center.locator("#item-small").get_by_role("button", name="清除").click()
            center.locator("dialog button[value=cancel]").click()
            assert center.locator('#item-small[data-state="paused"]').count() == 1
            center.locator("#item-small").get_by_role("button", name="清除").click()
            center.locator("#approve").click()
            dispatch(center, proc, "remove")
            center.locator('#item-small[data-state="empty"]').wait_for()
            assert not list(folder.iterdir())
            print("PASS  explicit download, pause, cancel deletion, confirmed cleanup")

        with ctx.expect_page() as opened:
            center.locator('a[href="options.html#deepseek"]').click()
        options = opened.value
        wait_until(options, lambda: options.input_value("#model") == 'deepseek-flash', "DeepSeek preset")
        assert options.input_value("#baseUrl") == "https://api.deepseek.com"
        assert not options.input_value("#apiKey")
        options.screenshot(path=app.parent / f"api-{channel}.png", full_page=True)
        options.locator("#modelCenter").click()
        wait_until(center, lambda: center.evaluate("document.visibilityState === 'visible'"), "Return to existing center")
        assert len([p for p in ctx.pages if p.url.endswith("/models.html")]) == 1
        assert center.evaluate("qaRequests.length") == 0
        options.close()
        assert not errors, errors
        print("PASS  DeepSeek form with no credentials, no calls to any provider")
        center.close()
        video.goto(url)
        video.wait_for_function("lesson.readyState >= 2 && other.readyState >= 2")
        popup = toolbar(video, eid)
        assert popup.evaluate("!document.querySelector('#models').hidden")
        popup.select("#source", "live")
        popup.select("#sourceLang", "ja")
        if assets:
            assert popup.evaluate("document.querySelector('#speechModel').value") == "parakeet"
        else:
            popup.click("#start")
            popup.wait_for("document.querySelector('#status').textContent.includes('模型管理')")
        assert popup.evaluate("document.documentElement.scrollWidth <= innerWidth")
        popup.click("#models")
        wait_until(video, lambda: any(p.url.endswith("/models.html") for p in ctx.pages), "Toolbar link")
        new = next(p for p in ctx.pages if p.url.endswith("/models.html"))
        dispatch(new, proc, "list")
        new.locator("#item-small").wait_for()
        print("PASS  real toolbar, model availability and reopening the management page")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--channel", default="chrome", choices=["chrome","msedge"])
    parser.add_argument("--installed", action="store_true")
    args = parser.parse_args()
    app = args.app.resolve()
    with TemporaryDirectory(dir=app.parent) as private:
        work = Path(private)
        with relay(app, work) as ext, fixture(PlayerFixture) as url, sync_playwright() as pw:
            run(pw, app, args.channel, ext, url, args.installed)


if __name__ == "__main__":
    main()
