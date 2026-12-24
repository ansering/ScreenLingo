"""Exercise the Japanese live model selector through the toolbar and simulated native port."""

from activation import LANGUAGE, SOURCE, stop_live
from original import isolated
from regression import EXPECTED_ID, main, open_browser, toolbar, wait_until

MODEL = "document.querySelector('#speechModel').value"
DELAY = "Number(document.querySelector('#delaySeconds').textContent)"
VISIBLE = "document.querySelector('#speechModel').getClientRects().length > 0"
SOFT = "document.querySelector('#softSpeech').checked"
SOFT_VISIBLE = "document.querySelector('#softSpeech').getClientRects().length > 0"


def request(page, popup, worker, button="#start"):
    before = worker.evaluate("qaHost.opens.length")
    popup.click(button)
    wait_until(page, lambda: worker.evaluate("qaHost.opens.length") > before,
               f"{button} did not open a new speech session")
    return worker.evaluate("qaHost.opens.at(-1)")


def visible_cue(page, worker):
    number = worker.evaluate("qaHost.audio.at(-1).number")
    page.locator("#sl-caption").filter(has_text=f"PCM-{number}").wait_for(timeout=17000)


def overlap_timing(worker):
    # The first reply in the real 08 excerpt had 150 ms of trailing context.
    lines = isolated(worker, """() => {
        const player = ScreenLingoLive.create(document.querySelector('#other'),
            {display:'original', offsetMs:0}, {});
        const visible = [];
        player.view = {caption: lines => visible.push(lines)};
        player.addCue({text:'うん',startMs:2940,endMs:3346});
        player.addCue({text:'そうだね',startMs:3196,endMs:5976});
        for (const time of [3.04, 3.21, 6.1]) {
            player.target = time;
            player.showCue();
        }
        return visible;
    }""")
    assert lines == [["うん"], ["そうだね"], []], lines
    print("PASS  short response followed by an overlapping cue on its own onset")


def japanese_live(page, eid, worker):
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#sourceLang", "ja")
    assert not popup.evaluate(VISIBLE) and not popup.evaluate(SOFT_VISIBLE)
    popup.select("#source", "live")
    assert popup.evaluate(VISIBLE) and popup.evaluate(MODEL) == "small"
    assert popup.evaluate(SOFT_VISIBLE) and not popup.evaluate(SOFT)
    assert popup.evaluate(DELAY) == 12
    popup.click("#sentenceTranslation")
    assert popup.evaluate(DELAY) == 5
    popup.select("#speechModel", "kotoba")
    assert popup.evaluate(DELAY) == 6
    # The additional Japanese model row used to push the start button off screen.
    assert popup.evaluate("""(() => {
        const start = document.querySelector('#start');
        const r = start.getBoundingClientRect();
        return r.bottom <= innerHeight && document.documentElement.scrollWidth <= innerWidth &&
            start.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
    })()""")
    popup.select("#display", "original")
    assert popup.evaluate(DELAY) == 5
    popup.select("#display", "both")
    assert popup.evaluate(DELAY) == 6
    warm = request(page, popup, worker, "#warm")
    assert warm["sourceLang"] == "ja" and warm["audioSource"] == "live" and warm["kotoba"] is True, warm
    assert worker.evaluate("qaHost.audio.at(-1).blocks") == 0
    popup.close()

    # With no active task this choice comes from the saved preference.
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.select("#sourceLang", "ja")
    assert popup.evaluate(VISIBLE) and popup.evaluate(MODEL) == "kotoba"
    assert popup.evaluate(DELAY) == 12
    popup.click("#sentenceTranslation")
    current = request(page, popup, worker)
    assert current["mode"] == "live" and current["audioSource"] == "live", current
    assert current["sourceLang"] == "ja" and current["kotoba"] is True, current
    assert "softSpeech" not in current
    popup.close()
    visible_cue(page, worker)

    popup = toolbar(page, eid)
    assert popup.evaluate(SOURCE) == "live" and popup.evaluate(LANGUAGE) == "ja"
    assert popup.evaluate(DELAY) == 6 and not current.get("sentenceTranslation")
    assert popup.evaluate(VISIBLE) and popup.evaluate(MODEL) == "kotoba"
    popup.click("#softSpeech")
    enhanced = request(page, popup, worker)
    assert enhanced["softSpeech"] and enhanced["kotoba"] and enhanced["epoch"] > current["epoch"]
    assert enhanced["sessionId"] == current["sessionId"] and popup.evaluate(DELAY) == 6
    popup.close()
    visible_cue(page, worker)
    popup = toolbar(page, eid)
    assert popup.evaluate(SOFT)
    # An unapplied preference must not replace the active task's settings.
    popup.click("#softSpeech")
    popup.select("#speechModel", "small")
    popup.close()
    popup = toolbar(page, eid)
    assert popup.evaluate(MODEL) == "kotoba"
    assert popup.evaluate(SOFT) and worker.evaluate("qaHost.opens.at(-1)") == enhanced
    popup.select("#speechModel", "small")
    assert popup.evaluate(DELAY) == 5
    changed = request(page, popup, worker)
    assert changed["sessionId"] == enhanced["sessionId"] and changed["epoch"] > enhanced["epoch"], changed
    assert changed["softSpeech"]
    assert changed["sourceLang"] == "ja" and changed["audioSource"] == "live" and "kotoba" not in changed
    popup.close()
    visible_cue(page, worker)
    stop_live(page, playing=False)
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    assert popup.evaluate(SOFT_VISIBLE) and popup.evaluate(SOFT)
    popup.select("#display", "original")
    original = request(page, popup, worker)
    assert original["originalOnly"] and original["softSpeech"]
    popup.close()
    visible_cue(page, worker)
    popup = toolbar(page, eid)
    popup.click("#softSpeech")
    normal = request(page, popup, worker)
    assert normal["epoch"] > original["epoch"] and "softSpeech" not in normal
    popup.close()
    visible_cue(page, worker)
    stop_live(page, playing=False)
    assert worker.evaluate("chrome.storage.local.get('softSpeech').then(r => r.softSpeech)") is False
    print("PASS  small and Kotoba, soft speech off by default, apply, persist, original only and disable")


def other_sources(page, eid, worker):
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    # Inspect each open before capture. Start every case with Kotoba selected
    # so hiding the selector alone cannot hide a stale flag sent to the host.
    worker.evaluate("qaHost.holdReady = true")
    for source, lang in [("live", "en"), ("live", "auto"), ("mp4", "ja")]:
        popup.select("#source", "live")
        popup.select("#sourceLang", "ja")
        popup.select("#speechModel", "kotoba")
        if not popup.evaluate(SOFT):
            popup.click("#softSpeech")
        if source == "live":
            popup.select("#sourceLang", lang)
        else:
            popup.select("#source", source)
        assert not popup.evaluate(VISIBLE) and not popup.evaluate(SOFT_VISIBLE), (source, lang)
        opened = request(page, popup, worker)
        assert opened["audioSource"] == source and opened["sourceLang"] == lang, opened
        assert "kotoba" not in opened and "softSpeech" not in opened, opened
        popup.click("#stop")
        popup.wait_for("document.querySelector('#stop').disabled")
        worker.evaluate("qaHost.deliver()")
    popup.close()
    print("PASS  English, automatic language detection and Japanese MP4 omit Kotoba")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.set_default_timeout(6000)
        page.goto(url)
        page.wait_for_function("other.readyState >= 2")
        page.evaluate("lesson.width = 320; other.width = 800")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        if channel == "msedge":
            page.wait_for_timeout(6000)  # Edge dismisses startup popups, see regression.py.
        japanese_live(page, eid, worker)
        overlap_timing(worker)
        other_sources(page, eid, worker)


if __name__ == "__main__":
    main(run)
