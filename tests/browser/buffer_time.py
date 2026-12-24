"""Exercise the actual range input, independent delays, playback restart and seeking."""
from activation import LIVE, stop_live
from regression import EXPECTED_ID, main, open_browser, toolbar, wait_until
from sentence_translation import DELAY

VISIBLE = "document.querySelector('#bufferSeconds').getClientRects().length > 0"


def change_with_keyboard(popup, key, code):
    popup.evaluate("document.querySelector('#bufferSeconds').focus()")
    for action in ("keyDown", "keyUp"):
        popup._call("Input.dispatchKeyEvent", type=action, key=key, code=key, windowsVirtualKeyCode=code)


def check_lag(page, number, seconds):
    page.locator("#sl-caption").filter(has_text=f"PCM-{number}").wait_for(timeout=(seconds + 7) * 1000)
    lag = page.evaluate(f"other.currentTime - Number({LIVE}.dataset.time)")
    assert abs(lag - seconds) < .5, (lag, seconds)
    print(f"PASS  PCM-{number} playback lag {lag:.3f} s for {seconds} s buffer")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.goto(url)
        page.wait_for_function("lesson.readyState>=2 && other.readyState>=2")
        page.evaluate("lesson.width=160;other.width=960")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        if channel == "msedge":
            page.wait_for_timeout(6000)
        popup = toolbar(page, eid)
        assert not popup.evaluate(VISIBLE)
        popup.select("#video", "1")
        popup.select("#source", "live")
        popup.select("#sourceLang", "ja")
        popup.select("#speechModel", "kotoba")
        assert popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 12
        popup.click("#slowBuffer")
        assert popup.evaluate(DELAY) == 20
        assert popup.evaluate("document.querySelector('#slowBuffer').getAttribute('aria-pressed') === 'true'")
        assert popup.evaluate("document.querySelector('#status').textContent.includes('开始同页听写')")
        popup.click("#sentenceTranslation")
        assert popup.evaluate(DELAY) == 6
        change_with_keyboard(popup, "ArrowRight", 39)
        assert popup.evaluate(DELAY) == 7
        popup.click("#sentenceTranslation")
        assert popup.evaluate(DELAY) == 20
        popup.select("#display", "original")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#display", "both")
        popup.select("#targetLang", "ja")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#targetLang", "zh-Hans")
        popup.select("#source", "mp4")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#source", "live")
        assert popup.evaluate(DELAY) == 20
        popup.click("#resetBuffer")
        assert popup.evaluate(DELAY) == 12
        change_with_keyboard(popup, "Home", 36)
        assert popup.evaluate(DELAY) == 8
        popup.click("#start")
        popup.close()
        check_lag(page, 1, 8)
        initial = worker.evaluate("qaHost.opens.at(-1)")
        assert initial["delayMs"] == 8000 and initial["sentenceTranslation"]

        popup = toolbar(page, eid)
        assert popup.evaluate(DELAY) == 8
        page.evaluate(f"window.previousView={LIVE}")
        popup.click("#slowBuffer")
        assert worker.evaluate("qaHost.opens.length") == 1
        assert popup.evaluate("document.querySelector('#status').textContent.includes('应用并听写')")
        popup.click("#start")
        popup.close()
        page.wait_for_function(f"{LIVE} && {LIVE} !== previousView")
        changed = worker.evaluate("qaHost.opens.at(-1)")
        assert changed["sessionId"] == initial["sessionId"] and changed["epoch"] > initial["epoch"]
        assert changed["delayMs"] == 20000 and changed["sentenceTranslation"]
        old, new = page.evaluate(f"[Number(previousView.dataset.time), Number({LIVE}.dataset.time)]")
        assert abs(old - new) < .15, (old, new)
        assert not page.locator("#sl-caption").text_content()
        print(f"PASS  buffering restarts at watched position {old:.3f}s -> {new:.3f}s on delay-only change")

        page.wait_for_function("!other.paused")
        page.locator("#sl-seek").click()
        wait_until(page, lambda: worker.evaluate("qaHost.opens.length === 3"), "No new epoch on seek")
        assert worker.evaluate("qaHost.opens.at(-1).delayMs") == 20000
        check_lag(page, 3, 20)
        stop_live(page, playing=False)

        page.reload()
        page.wait_for_function("other.readyState>=2")
        popup = toolbar(page, eid)
        popup.select("#video", "1")
        popup.select("#source", "live")
        assert popup.evaluate(DELAY) == 20
        popup.click("#sentenceTranslation")
        assert popup.evaluate(DELAY) == 6  # Earlier draft of seven seconds was never applied.
        change_with_keyboard(popup, "ArrowRight", 39)
        popup.click("#start")
        popup.close()
        check_lag(page, 4, 7)
        assert worker.evaluate("!qaHost.opens.at(-1).sentenceTranslation")
        stop_live(page, playing=False)
        page.reload()
        page.wait_for_function("other.readyState>=2")
        popup = toolbar(page, eid)
        popup.select("#source", "live")
        assert popup.evaluate(DELAY) == 7
        popup.click("#resetBuffer")
        assert popup.evaluate(DELAY) == 6
        popup.select("#speechModel", "small")
        assert popup.evaluate(DELAY) == 5
        popup.click("#sentenceTranslation")
        assert popup.evaluate(DELAY) == 20
        popup.close()
        print("PASS  separate quick and sentence preferences, restored default tracks model changes")


if __name__ == "__main__":
    main(run)
