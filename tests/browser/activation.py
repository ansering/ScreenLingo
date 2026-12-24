"""Independent checks for live startup, slow translations and persisted preferences."""

from regression import EXPECTED_ID, audio_contexts, main, open_browser, toolbar, wait_until

LIVE = "document.querySelector('#screenlingo-live')"
CHECKED = "document.querySelector('#waitForCaptions').checked"
SOURCE = "document.querySelector('#source').value"
LANGUAGE = "document.querySelector('#sourceLang').value"


def inspect(cdp, expression):
    # Playwright's ordinary page.evaluate can itself activate a page.
    result = cdp.send("Runtime.evaluate", {
        "expression": expression, "returnByValue": True, "userGesture": False,
    })
    assert "exceptionDetails" not in result, result
    return result["result"].get("value")


def cold_start(page, eid, worker, cdp, states):
    wait_until(page, lambda: inspect(cdp, "other.readyState >= 2"), "MP4 not ready")
    inspect(cdp, """{
        window.clicks = 0;
        window.pauses = 0;
        document.addEventListener('pointerdown', () => clicks++);
        other.addEventListener('pause', () => pauses++);
    }""")
    assert not inspect(cdp, "navigator.userActivation.hasBeenActive")
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.select("#sourceLang", "en")
    popup.click("#sentenceTranslation")  # Deliberately release the first reply after five seconds.
    assert not popup.evaluate(CHECKED)
    assert inspect(cdp, "!navigator.userActivation.hasBeenActive && other.paused && !other.muted")
    assert not states and worker.evaluate("qaHost.connections") == 0
    worker.evaluate("qaHost.holdCoverage = true")
    popup.click("#start")
    popup.close()
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "No speech detected", 15000)
    # Exceed the five-second buffer but deliver while the first phrase is still audible.
    page.wait_for_timeout(5500)
    delay = worker.evaluate("Date.now() - qaHost.audio.at(-1).detected")
    assert delay > 5000
    assert inspect(cdp, "clicks === 0 && pauses === 0 && !other.paused")
    assert "running" in states.values()
    watch = inspect(cdp, f"Number({LIVE}.dataset.time)")
    assert 0.952 < watch < 2.794, watch
    assert not inspect(cdp, f"{LIVE}.shadowRoot.querySelector('#sl-wait').textContent")
    worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    wait_until(page, lambda: inspect(cdp, f"{LIVE}.shadowRoot.querySelector('#sl-caption').textContent"
                                     ".includes('PCM-1')"), "Missing delayed first cue")
    assert inspect(cdp, f"""(() => {{
        const root = {LIVE}.shadowRoot;
        window.firstImage = root.querySelector('canvas').toDataURL();
        return clicks === 0 && !root.querySelector('#sl-state').textContent;
    }})()""")
    wait_until(page, lambda: inspect(cdp, f"Number({LIVE}.dataset.time) > 3"), "Picture stopped")
    assert inspect(cdp, f"""(() => {{
        const root = {LIVE}.shadowRoot;
        return root.querySelector('canvas').toDataURL() !== firstImage &&
               !root.querySelector('#sl-caption').textContent && !pauses && !clicks;
    }})()""")
    print(f"PASS  cold page, no capture before start, no page click, {delay}ms late result, continuous A/V")


def apply_wait(page, eid, worker, enabled):
    popup = toolbar(page, eid)
    assert popup.evaluate(SOURCE) == "live" and popup.evaluate(CHECKED) != enabled
    before = worker.evaluate("qaHost.opens.at(-1)")
    page.evaluate(f"window.previousView = {LIVE}")
    popup.click("#waitForCaptions")
    popup.click("#start")
    error = "document.querySelector('#status').dataset.error === 'true'"
    wait_until(page, lambda: worker.evaluate("qaHost.opens.at(-1).epoch") != before["epoch"]
               or popup.evaluate(error), "Live settings did not restart")
    assert not popup.evaluate(error), popup.evaluate("document.querySelector('#status').textContent")
    after = worker.evaluate("qaHost.opens.at(-1)")
    assert after["sessionId"] == before["sessionId"] and after["waitForCaptions"] == enabled, after
    popup.close()
    page.wait_for_function(f"{LIVE} && {LIVE} !== previousView")
    old, new = page.evaluate(f"[Number(previousView.dataset.time), Number({LIVE}.dataset.time)]")
    assert abs(old - new) < 0.15, (old, new)
    popup = toolbar(page, eid)
    assert popup.evaluate(SOURCE) == "live" and popup.evaluate(CHECKED) == enabled
    popup.close()
    number = worker.evaluate("qaHost.audio.at(-1).number")
    page.locator("#sl-caption").filter(has_text=f"PCM-{number}").wait_for(timeout=17000)
    lag = page.evaluate(f"other.currentTime - Number({LIVE}.dataset.time)")
    assert 4.5 < lag < 5.5 and page.evaluate("other.muted && !other.paused"), lag
    print(f"PASS  applied wait={enabled}, restarted at {old:.3f}s -> {new:.3f}s, reopened, new cue")


def stop_live(page, playing):
    page.locator("#sl-stop").click()
    page.wait_for_function(f"!{LIVE} && !other.seeking && !other.muted")
    page.wait_for_function("!other.paused" if playing else "other.paused")


def start_playing(page, eid, worker):
    page.reload()
    page.locator("#other").click()
    page.wait_for_function("!other.paused && other.currentTime > 0")
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    assert popup.evaluate(CHECKED)
    popup.click("#start")
    popup.close()
    page.locator("#sl-caption span").first.wait_for(timeout=17000)
    assert worker.evaluate("qaHost.opens.at(-1).waitForCaptions === true")
    assert page.evaluate("!other.paused && other.muted")
    print("PASS  clicked native video play first, saved wait enabled, delayed captions visible")


def manual_track(page, eid, worker):
    page.evaluate("other.pause(); lesson.currentTime = 1.5")
    popup = toolbar(page, eid)
    popup.select("#video", "0")
    assert popup.evaluate(LANGUAGE) == "en"
    popup.select("#source", "track:1")
    assert "中文" in popup.evaluate("document.querySelector('#trackHint').innerText")
    requests = worker.evaluate("[qaHost.opens.length, qaHost.requests.length]")
    popup.click("#start")
    page.wait_for_function("chinese.mode === 'showing' && chinese.activeCues.length")
    assert page.evaluate("modes(lesson)") == ["hidden", "showing"]
    assert worker.evaluate("[qaHost.opens.length, qaHost.requests.length]") == requests
    popup.click("#stop")
    popup.close()
    popup = toolbar(page, eid)
    for source in ["file", "live"]:
        popup.select("#source", source)
        assert popup.evaluate(LANGUAGE) == "en"
    assert not popup.evaluate(CHECKED)
    popup.close()
    print("PASS  picked Chinese track directly, English preference intact for file/live, wait saved off")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        print(f"{channel} {page.context.browser.version} · simulated native port")
        assert eid == EXPECTED_ID
        cdp = page.context.new_cdp_session(page)
        states = audio_contexts(page)
        page.set_default_timeout(6000)
        page.goto(url)
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        cold_start(page, eid, worker, cdp, states)
        apply_wait(page, eid, worker, True)
        stop_live(page, playing=False)
        start_playing(page, eid, worker)
        apply_wait(page, eid, worker, False)
        stop_live(page, playing=True)
        manual_track(page, eid, worker)


if __name__ == "__main__":
    main(run)
