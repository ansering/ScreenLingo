"""Reproduce the two live picture limits without overloading the machine or running an ASR model."""

from activation import LIVE
from original import isolated
from regression import EXPECTED_ID, main, open_browser, toolbar, wait_until


def check(page, eid, worker, queued, size, reasons, *, after_caption=False, keep_open=False):
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.select("#sourceLang", "ja")
    assert popup.evaluate("document.querySelector('#speechModel').value === 'parakeet'")
    if not popup.evaluate("document.querySelector('#softSpeech').checked"):
        popup.click("#softSpeech")
    popup.evaluate("""(() => {
        const slider = document.querySelector('#bufferSeconds');
        slider.value = slider.min;
        slider.dispatchEvent(new Event('input', {bubbles:true}));
    })()""")
    assert popup.evaluate("document.querySelector('#delaySeconds').textContent") == "8"
    before = worker.evaluate("qaHost.opens.length")
    popup.click("#start")
    if not keep_open:
        popup.close()
    page.wait_for_function(f"{LIVE} && other.muted && !other.paused")
    if after_caption:
        page.locator("#sl-caption").filter(has_text="PCM-").wait_for(timeout=15000)
    else:
        wait_until(page, lambda: worker.evaluate("qaHost.audio.at(-1).blocks >= 2"), "No captured audio")

    # Read the actual queue until the selected capture. Inject that single sample
    # at submission time so painting cannot consume the simulated packet bytes first.
    isolated(worker, """() => {
        const player = globalThis.qaPlayer;
        const buffer = player.buffer;
        Object.defineProperty(buffer.encoder, 'encodeQueueSize', {get() {
            globalThis.qaStopSample = {watched:player.watched, submitted:buffer.count};
            buffer.bytes = %d;
            return %d;
        }});
    }""" % (size, queued))
    page.wait_for_function(f"!{LIVE} && !other.muted && !other.seeking && !other.paused")
    sample = isolated(worker, "() => qaStopSample")
    assert abs(page.evaluate("other.currentTime") - sample["watched"]) < 0.6, sample
    assert page.evaluate("other.volume === .37 && other.playbackRate === 1")
    assert isolated(worker, "() => qaPlayer.stopped && !qaPlayer.buffer && qaPlayer.ctx.state === 'closed'")
    assert worker.evaluate("qaHost.opens.length") == before + 1
    if keep_open:
        popup.wait_for("document.querySelector('#status').dataset.error === 'true'")
    else:
        popup = toolbar(page, eid)
    output = popup.evaluate("""(() => {
        const status = document.querySelector('#status');
        const start = document.querySelector('#start');
        return {
            text:status.textContent, error:status.dataset.error, ready:!start.disabled,
            fits:status.getBoundingClientRect().top >= 0 && start.getBoundingClientRect().bottom <= innerHeight &&
                 document.documentElement.scrollWidth <= innerWidth
        };
    })()""")
    popup.close()
    assert output["error"] == "true" and output["ready"] and output["fits"], output
    text = output["text"]
    assert ("排队已满" in text, "超限" in text) == reasons, output
    assert f"排队 {queued}/8 帧" in text and "缓冲 8 秒" in text, output
    dimensions = page.evaluate("other.videoWidth + '×' + other.videoHeight")
    assert dimensions in text and ("缓存 >32 MiB" if reasons[1] else "缓存 6.5/32 MiB") in text, output
    print("PASS", text.replace("\n", "  "), "submitted", sample["submitted"], flush=True)


def run(pw, channel, url, extension):
    (extension / "parakeet.enabled").touch()
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.goto(url)
        page.wait_for_function("other.readyState >= 2")
        page.evaluate("lesson.width = 320; other.width = 800; other.play()")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        if channel == "msedge":
            page.wait_for_timeout(6000)
        popup = toolbar(page, eid)
        isolated(worker, """() => {
            const create = ScreenLingoLive.create;
            ScreenLingoLive.create = (...args) => globalThis.qaPlayer = create(...args);
        }""")
        popup.close()
        # Observed in the 19:09 interruption. The next two cases emulate
        # compressed video crossing the cap on its own or during a queue spike.
        check(page, eid, worker, 8, 6766162, (True, False), after_caption=True)
        check(page, eid, worker, 1, 33800000, (False, True), keep_open=True)
        check(page, eid, worker, 8, 33800000, (True, True), keep_open=True)


if __name__ == "__main__":
    main(run)
