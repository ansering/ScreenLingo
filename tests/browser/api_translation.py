"""Exercise translation routing through the toolbar and a simulated Native Messaging host."""

from original import isolated
from regression import EXPECTED_ID, idle_track, main, open_browser, seek, toolbar, wait_until

A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PROVIDER = "document.querySelector('#provider').value"


def track_routes(page, popup, worker):
    seek(page, "lesson", 1.5)
    assert popup.evaluate(PROVIDER) == ""
    popup.select("#source", "track:0")
    popup.select("#display", "translated")
    popup.click("#start")
    page.wait_for_function("currentCue(lesson) === 'zh-Hans / 952'")
    assert worker.evaluate("!qaHost.opens.at(-1).provider && !qaHost.apiCalls.length")

    # Keep the track, language pair and playhead unchanged across both switches.
    popup.select("#provider", A)
    popup.click("#start")
    page.wait_for_function("id => currentCue(lesson) === id + ' zh-Hans / 952'", arg=A)
    popup.select("#provider", "")
    assert popup.evaluate("document.querySelector('#mode').hasAttribute('data-api')")
    assert "a.invalid" in popup.evaluate("document.querySelector('#providerNote').textContent")
    worker.evaluate("qaHost.holdTranslation = true")
    popup.select("#provider", B)
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.apiCalls.at(-1)") == B, "No request for B")
    assert page.evaluate("!currentCue(lesson)"), "Old translation visible while waiting for B"
    worker.evaluate("qaHost.holdTranslation = false; qaHost.deliver()")
    page.wait_for_function("id => currentCue(lesson) === id + ' zh-Hans / 952'", arg=B)
    assert worker.evaluate("qaHost.opens.map(m => m.provider || '')") == ["", A, B]
    popup.click("#stop")
    idle_track(page, "lesson")
    print("PASS  same track, local then A then B, no stale translation during switch")


def direct_and_warm(page, popup, worker):
    assert popup.evaluate(PROVIDER) == B
    popup.select("#source", "track:0")
    counts = "[qaHost.opens.length, qaHost.requests.length]"
    before = worker.evaluate(counts)
    for target, display in [("en", "both"), ("zh-Hans", "original")]:
        popup.select("#targetLang", target)
        popup.select("#display", display)
        popup.click("#start")
        popup.wait_for("document.querySelector('#status').textContent.includes('直接显示原轨')")
        assert page.evaluate("lesson.textTracks[0].mode === 'showing' && lesson.textTracks[0].activeCues.length")
        popup.click("#stop")
        popup.wait_for("document.querySelector('#stop').disabled")
    assert worker.evaluate(counts) == before

    calls = worker.evaluate("qaHost.apiCalls.length")
    popup.click("#warm")
    wait_until(page, lambda: worker.evaluate("qaHost.opens.at(-1).mode === 'live'"), "No warm-up")
    warm = worker.evaluate("qaHost.opens.at(-1)")
    assert warm["sourceLang"] == warm["targetLang"] == "en" and "provider" not in warm, warm
    assert worker.evaluate("qaHost.audio.at(-1).blocks") == 0
    assert worker.evaluate("qaHost.apiCalls.length") == calls
    # With small already warm, the Japanese model needs its own speech-only load.
    popup.select("#source", "live")
    popup.select("#sourceLang", "ja")
    popup.select("#speechModel", "kotoba")
    popup.select("#display", "both")
    assert popup.evaluate("document.querySelector('#delaySeconds').textContent") == "12"
    popup.click("#sentenceTranslation")
    assert popup.evaluate("document.querySelector('#delaySeconds').textContent") == "5"
    popup.wait_for("!document.querySelector('#warm').disabled")
    popup.click("#warm")
    wait_until(page, lambda: worker.evaluate("qaHost.opens.at(-1).kotoba"), "No Kotoba warm-up")
    warm = worker.evaluate("qaHost.opens.at(-1)")
    assert warm["sourceLang"] == warm["targetLang"] == "ja" and "provider" not in warm, warm
    assert worker.evaluate("qaHost.apiCalls.length") == calls
    popup.wait_for("document.querySelector('#model').textContent.includes('听写已预热')")
    assert popup.evaluate("document.querySelector('#warm').disabled")
    print("PASS  saved B, direct tracks, speech-only warm-up for small and Kotoba")


def live_routes(page, popup, worker, eid):
    page.evaluate("lesson.width = 320; other.width = 800")
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.select("#sourceLang", "en")
    popup.select("#display", "both")
    popup.click("#waitForCaptions")
    worker.evaluate("qaHost.holdCoverage = true")
    isolated(worker, """() => {
        const create = ScreenLingoLive.create;
        ScreenLingoLive.create = (...args) => {
            const live = create(...args);
            const restore = live.stop.bind(live);
            live.stop = async () => {
                await restore();
                if (globalThis.qaHoldRestore) await new Promise(r => globalThis.qaResumeRestore = r);
            };
            return live;
        };
    }""")
    popup.click("#start")
    popup.close()
    page.locator("#sl-wait").filter(has_text="等待字幕").wait_for(timeout=17000)
    assert page.evaluate("other.paused && other.muted")
    assert worker.evaluate("qaHost.opens.at(-1).provider") == B
    worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    page.locator("#sl-caption").filter(has_text=B).wait_for()
    assert page.evaluate("!other.paused")

    # Switching to original during paid translation must change the host session too.
    calls = worker.evaluate("qaHost.apiCalls.length")
    popup = toolbar(page, eid)
    assert popup.evaluate(PROVIDER) == B
    popup.select("#display", "original")
    popup.click("#start")
    popup.close()
    wait_until(page, lambda: worker.evaluate("qaHost.opens.at(-1).originalOnly === true"),
               "Original-only switch did not reach the host")
    speech = "PCM-" + str(worker.evaluate("qaHost.audio.at(-1).number"))
    page.locator("#sl-caption").filter(has_text=speech).wait_for(timeout=17000)
    assert page.locator("#sl-caption span").all_text_contents() == [speech]
    page.locator("#sl-play").click()
    page.wait_for_function("other.paused && document.querySelector('#screenlingo-live').hasAttribute('data-paused')")
    # Stop while switching back to paid bilingual playback and restoring the original playhead.
    opens = worker.evaluate("qaHost.opens.length")
    isolated(worker, "() => globalThis.qaHoldRestore = true")
    popup = toolbar(page, eid)
    popup.select("#display", "both")
    popup.click("#start")
    wait_until(page, lambda: isolated(worker, "() => !!globalThis.qaResumeRestore"), "No restore in progress")
    popup.click("#stop")
    popup.wait_for("document.querySelector('#stop').disabled")
    isolated(worker, "() => globalThis.qaResumeRestore()")
    popup.click("#refresh")
    popup.wait_for("document.querySelector('#status').textContent.includes('未发现字幕')")
    popup.close()
    assert page.evaluate("other.paused && !other.muted && !document.querySelector('#screenlingo-live')")
    assert worker.evaluate("qaHost.opens.length") == opens
    assert worker.evaluate("qaHost.apiCalls.length") == calls
    print("PASS  wait and resume, original only, stop wins during asynchronous service switch")


def api_failure(page, popup, worker, eid):
    popup.select("#video", "0")
    popup.select("#source", "track:0")
    popup.select("#display", "both")
    worker.evaluate("qaHost.apiError = 'API 429'; qaHost.holdTranslation = true")
    opens, requests, calls = worker.evaluate(
        "[qaHost.opens.length, qaHost.requests.length, qaHost.apiCalls.length]")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "Missing API call")
    popup.close()
    page.evaluate("lesson.dispatchEvent(new Event('seeking'))")
    worker.evaluate("qaHost.deliver()")
    page.locator("#screenlingo-api-error [role=alert]").filter(has_text="API 429").wait_for()
    page.evaluate("lesson.dispatchEvent(new Event('seeked'))")
    popup = toolbar(page, eid)
    popup.wait_for("document.querySelector('#status[data-error=true]')?.textContent.includes('API 429')")
    idle_track(page, "lesson")
    assert popup.evaluate(PROVIDER) == B
    assert worker.evaluate("n => qaHost.opens.slice(n).map(m => m.provider)", opens) == [B]
    assert worker.evaluate("qaHost.requests.length") == requests + 1
    assert worker.evaluate("n => qaHost.apiCalls.slice(n)", calls) == [B]
    popup.close()
    print("PASS  API error during seek visible with toolbar closed, no retry or provider switch")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.set_default_timeout(6000)
        page.goto(url)
        page.wait_for_function("lesson.textTracks[0].cues?.length === 34 && other.readyState >= 2")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        worker.evaluate("apiProfiles => chrome.storage.local.set({apiProfiles})", [
            {"id": A, "baseUrl": "https://a.invalid/v1", "model": "test"},
            {"id": B, "baseUrl": "https://b.invalid/v1", "model": "test"},
        ])
        if channel == "msedge":
            page.wait_for_timeout(6000)  # Edge dismisses startup popups, see regression.py.
        popup = toolbar(page, eid)
        track_routes(page, popup, worker)
        popup.close()
        popup = toolbar(page, eid)
        direct_and_warm(page, popup, worker)
        live_routes(page, popup, worker, eid)
        api_failure(page, toolbar(page, eid), worker, eid)


if __name__ == "__main__":
    main(run)
