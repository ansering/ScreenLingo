"""Operate an unpacked MV3 extension through Chromium's real toolbar on a local test page."""

import json
import time
from contextlib import contextmanager
from itertools import count
from pathlib import Path


@contextmanager
def open_browser(pw, channel, extension_dir):
    """Use a new temporary profile and CDP pipe, with no listening debug port."""
    context = pw.chromium.launch_persistent_context(
        "",
        channel=channel,
        headless=True,
        ignore_default_args=["--disable-extensions"],
        args=["--mute-audio", "--enable-unsafe-extension-debugging",
              "--disable-background-networking"],
    )
    try:
        cdp = context.browser.new_browser_cdp_session()
        extension = cdp.send("Extensions.loadUnpacked", {"path": str(Path(extension_dir).resolve())})
        yield context.pages[0], extension["id"]
    finally:
        context.close()


def wait_until(page, condition, detail, timeout_ms=5000):
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        # Let Playwright deliver queued CDP events while waiting for the popup.
        page.wait_for_timeout(20)
    raise TimeoutError(detail)


class Popup:
    """Chromium toolbar popups are CDP page targets outside Playwright context.pages."""

    def __init__(self, page, extension_id, filename="popup.html"):
        self.page = page
        self.cdp = page.context.browser.new_browser_cdp_session()
        self.sequence = count(1)
        self.responses = {}
        tabs = self.cdp.send("Target.getTargets", {"filter": [{"type": "tab"}]})["targetInfos"]
        tab = next(t for t in tabs if t["url"] == page.url and t["embedderData"]["tabActive"])
        self.cdp.send("Extensions.triggerAction", {"id": extension_id, "targetId": tab["targetId"]})
        url = f"chrome-extension://{extension_id}/{filename}"

        def find_popup():
            targets = self.cdp.send("Target.getTargets")["targetInfos"]
            return next((t["targetId"] for t in targets if t["url"] == url), None)

        self.target_id = wait_until(page, find_popup, f"Missing toolbar popup {url}")
        self.session_id = self.cdp.send("Target.attachToTarget", {"targetId": self.target_id})["sessionId"]
        self.cdp.on("Target.receivedMessageFromTarget", self._receive)
        self.wait_for("document.readyState === 'complete'")

    def _receive(self, event):
        if event["sessionId"] == self.session_id:
            message = json.loads(event["message"])
            if "id" in message:
                self.responses[message["id"]] = message

    def _call(self, method, **params):
        serial = next(self.sequence)
        self.cdp.send("Target.sendMessageToTarget", {
            "sessionId": self.session_id,
            "message": json.dumps({"id": serial, "method": method, "params": params}),
        })
        wait_until(self.page, lambda: serial in self.responses, method)
        message = self.responses.pop(serial)
        if "error" in message:
            raise AssertionError(message["error"])
        return message["result"]

    def evaluate(self, expression):
        reply = self._call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in reply:
            raise AssertionError(reply["exceptionDetails"])
        return reply["result"].get("value")

    def wait_for(self, expression, timeout_ms=5000):
        return wait_until(self.page, lambda: self.evaluate(expression), expression, timeout_ms)

    def click(self, selector):
        el = f"document.querySelector({json.dumps(selector)})"
        self.wait_for(f"{el} && !{el}.disabled && {el}.getClientRects().length")
        x, y = self.evaluate(f"""(() => {{
            const el = {el};
            el.scrollIntoView({{block:'center'}});
            const r = el.getBoundingClientRect();
            return [r.x + r.width/2, r.y + r.height/2];
        }})()""")
        for kind in ["mousePressed", "mouseReleased"]:
            self._call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def select(self, selector, value):
        if selector == "#display":
            self.click(f'#display input[value="{value}"]')
            self.wait_for(f'document.querySelector("#display").elements.mode.value === {json.dumps(value)}')
            return
        element = f"document.querySelector({json.dumps(selector)})"
        self.wait_for(f"!{element}.disabled && Array.from({element}.options).some("
                      f"o => o.value === {json.dumps(value)} && !o.disabled)")
        self.evaluate(f"""(() => {{
            const el = {element};
            el.value = {json.dumps(value)};
            el.dispatchEvent(new Event('input', {{bubbles:true}}));
            el.dispatchEvent(new Event('change', {{bubbles:true}}));
        }})()""")

    def upload(self, selector, path):
        root = self._call("DOM.getDocument")["root"]["nodeId"]
        node = self._call("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
        self._call("DOM.setFileInputFiles", nodeId=node, files=[str(Path(path).resolve())])

    def close(self):
        self.cdp.send("Target.closeTarget", {"targetId": self.target_id})
        # Closing is asynchronous. A new toolbar click must target the next popup.
        wait_until(self.page, lambda: all(t["targetId"] != self.target_id
                   for t in self.cdp.send("Target.getTargets")["targetInfos"]), "Popup still open")
        self.cdp.detach()
