"""Verify the MP4 reader with real media, a native video element and simulated speech results."""

from activation import CHECKED, inspect
from regression import EXPECTED_ID, LAB, idle_track, main, open_browser, seek, toolbar, wait_until

NOTICE = "#screenlingo-mp4"
STATUS = NOTICE + " #sl-status"


def observe_page(cdp):
    inspect(cdp, """{
        lesson.width = 320;
        other.width = 800;
        window.audit = {seeks:[], changes:[], plays:[], paused:0, delayedLayer:false};
        other.addEventListener('seeking', () => audit.seeks.push(other.currentTime));
        other.addEventListener('playing', () => audit.plays.push(performance.now()));
        other.addEventListener('pause', () => audit.paused++);
        for (const name of ['volumechange','ratechange']) {
            other.addEventListener(name, () => audit.changes.push(name));
        }
        new MutationObserver(entries => {
            for (const entry of entries) for (const node of entry.addedNodes) {
                if (node.id === 'screenlingo-live') audit.delayedLayer = true;
            }
        }).observe(document.documentElement, {childList:true});
    }""")


def isolated(worker, function):
    """Inspect only this temporary extension's isolated world, after activeTab was granted."""
    return worker.evaluate("""async () => {
        const [tab] = await chrome.tabs.query({active:true, currentWindow:true});
        const [reply] = await chrome.scripting.executeScript({
            target: {tabId:tab.id}, func: """ + function + """
        });
        return reply.result;
    }""")


def start(page, worker, eid, wait):
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "mp4")
    assert popup.evaluate("!document.querySelector('#mp4Note').hidden && document.querySelector('#liveNote').hidden")
    assert not popup.evaluate(CHECKED)
    if wait:
        popup.click("#waitForCaptions")
    else:
        # A transparent counter in the disposable content world detects any re-encoding.
        assert isolated(worker, """() => {
            const encode = VideoEncoder.prototype.encode;
            globalThis.qaEncoded = 0;
            VideoEncoder.prototype.encode = function (...args) {
                globalThis.qaEncoded++;
                return encode.apply(this, args);
            };
            return Boolean(globalThis.ScreenLingoAttached) && !globalThis.Mediabunny;
        }""")
        assert worker.evaluate("qaHost.opens.length") == 0
    worker.evaluate("qaHost.holdCoverage = true")
    page.evaluate("window.initialSource = other.currentSrc; window.startedAt = performance.now()")
    popup.click("#start")
    popup.wait_for("!document.querySelector('#stop').disabled || document.querySelector('#status').dataset.error === 'true'")
    assert not popup.evaluate("document.querySelector('#stop').disabled"), popup.evaluate(
        "document.querySelector('#status').textContent")
    popup.close()
    page.locator(STATUS).wait_for()
    request = worker.evaluate("qaHost.opens.at(-1)")
    assert request["mode"] == "live" and request["waitForCaptions"] == wait, request
    assert request["audioSource"] == "mp4"
    assert page.evaluate("other.paused && other.currentTime === 0 && !other.muted")


def segment(page, worker, origin, speech):
    # A new epoch must send absolute sample positions from the requested point.
    wait_until(page, lambda: worker.evaluate("t => {const a=qaHost.audio.at(-1); "
               "return a.first >= t * 16000 - 1600 && a.detected}", origin), "No MP4 speech", 12000)
    audio = worker.evaluate("qaHost.audio.at(-1)")
    assert abs(audio["first"] / 16000 - origin) < 0.1, audio
    assert abs(audio["startMs"] - speech) < 100 and not audio["gaps"], audio
    return audio["number"]


def verify_native(page, worker, rate=1, speed_changes=0):
    assert page.evaluate("""other === document.querySelector('#other') && other.currentSrc === initialSource &&
        other.controls && other.getBoundingClientRect().width === 800 &&
        !other.muted && other.volume === 0.37 && !audit.delayedLayer && lesson.paused""")
    assert page.evaluate("other.playbackRate") == rate
    assert page.evaluate("audit.changes") == ["ratechange"]*speed_changes
    assert isolated(worker, "() => globalThis.qaEncoded") == 0
    assert not page.locator("#screenlingo-live").count()


def stop(page, worker, eid, rate=1, speed_changes=0):
    before = page.evaluate("[other.currentTime, audit.seeks.length]")
    popup = toolbar(page, eid)
    popup.click("#stop")
    popup.close()
    idle_track(page, "other")
    assert not page.locator(NOTICE).count()
    assert page.evaluate("other.currentTime") >= before[0] - 0.05
    assert page.evaluate("audit.seeks.length") == before[1]
    verify_native(page, worker, rate, speed_changes)


def direct_mp4(page, worker, eid):
    start(page, worker, eid, wait=False)
    first = segment(page, worker, 0, 952)
    page.wait_for_function("other.currentTime > 1.2", timeout=12000)
    startup = page.evaluate("(audit.plays[0] - startedAt) / 1000")
    assert startup >= 4.5 and not page.locator(NOTICE).is_visible(), startup
    assert page.evaluate("!other.paused && !currentCue(other) && !audit.seeks.length && !audit.paused")
    audio = worker.evaluate("qaHost.audio.at(-1)")
    # At 1.2s playback the initial read has finished but has not advanced another window yet.
    decoded = audio["next"] / 16000
    assert 5 < decoded <= 12.3 and not audio["gaps"], audio
    assert 2048 * audio["blocks"] == audio["samples"], audio
    worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    page.wait_for_function("id => currentCue(other).includes(id)", arg=f"PCM-{first}")
    assert page.evaluate("outputTrack(other).mode === 'showing' && other.textTracks.length === 1")
    page.evaluate("""window.runStart = {position:other.currentTime, wall:performance.now(),
                   frames:other.getVideoPlaybackQuality().totalVideoFrames}""")
    page.wait_for_function("other.currentTime > runStart.position + 1")
    speed = page.evaluate("(other.currentTime - runStart.position) * 1000 / (performance.now() - runStart.wall)")
    assert 0.9 < speed < 1.1 and page.evaluate("other.getVideoPlaybackQuality().totalVideoFrames > runStart.frames")
    verify_native(page, worker)
    print(f"PASS  MP4 native playback {speed:.2f}x, first play {startup:.2f}s, "
          f"initial PCM {decoded:.3f}s in {audio['blocks']} blocks, late cue")

    # Drag twice during rebuffering. Results for the abandoned seek arrive last.
    worker.evaluate("qaHost.holdCoverage = true")
    seek(page, "other", 54)
    stale = segment(page, worker, 54, 54702)
    assert worker.evaluate("qaHost.held.length") > 0
    worker.evaluate("qaHost.holdCoverage = false")
    seek(page, "other", 89)
    current = segment(page, worker, 89, 89695)
    worker.evaluate("qaHost.deliver()")
    page.wait_for_function("id => currentCue(other).includes(id)", arg=f"PCM-{current}", timeout=12000)
    texts = page.evaluate("Array.from(outputTrack(other).cues, c => c.text)")
    assert all(f"PCM-{old}" not in text for old in [first, stale] for text in texts), texts
    assert page.evaluate("audit.seeks") == [54, 89]
    stop(page, worker, eid)
    print("PASS  absolute PCM times, double seek, old session discarded, native stop without rewind")


def seek_during_load(page, worker, eid):
    # Hold only the first audio track lookup. Media playback and seeking remain native.
    assert not page.evaluate("other.paused")
    isolated(worker, """() => {
        const proto = Mediabunny.Input.prototype;
        const lookup = proto.getPrimaryAudioTrack;
        proto.getPrimaryAudioTrack = async function () {
            proto.getPrimaryAudioTrack = lookup;
            await new Promise(resolve => { globalThis.releaseLookup = resolve; });
            return lookup.call(this);
        };
    }""")
    opens = worker.evaluate("qaHost.opens.length")
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "mp4")
    popup.click("#start")
    page.locator(STATUS).filter(has_text="正在读取 MP4").wait_for()
    popup.close()
    seek(page, "other", 54)
    isolated(worker, "() => releaseLookup()")
    segment(page, worker, 54, 54702)
    assert worker.evaluate("qaHost.opens.length") == opens + 1
    print("PASS  seek while MP4 audio track loads, first PCM at requested time")


def replace_source(page, worker):
    # Select the next clip in the same element while startup has paused the old one.
    assert page.evaluate("other.paused")
    stops = worker.evaluate("qaHost.stops")
    page.evaluate("""() => {
        audit.switchEvents = [];
        for (const type of ['emptied', 'loadstart', 'play', 'playing']) {
            other.addEventListener(type, () => audit.switchEvents.push({
                type, src: other.currentSrc, paused: other.paused, time: other.currentTime
            }), {once:true});
        }
        const picker = document.createElement('input');
        picker.type = 'file';
        picker.accept = 'video/mp4';
        picker.onchange = () => { other.src = URL.createObjectURL(picker.files[0]); };
        document.body.prepend(picker);
    }""")
    page.locator("input[type=file]").set_input_files(LAB / "sample.mp4")
    page.wait_for_function("other.currentSrc.startsWith('blob:') && other.readyState >= 2")
    wait_until(page, lambda: worker.evaluate("qaHost.stops") == stops + 1, "Previous MP4 still active")
    state = page.evaluate("""({paused:other.paused, time:other.currentTime,
                             src:other.currentSrc, events:audit.switchEvents})""")
    assert state["paused"] and state["time"] == 0, state
    assert not page.locator(NOTICE).count()
    print("PASS  source change during startup leaves new episode paused")


def apply_paused(page, worker, eid, waiting):
    position = page.evaluate("other.currentTime")
    opens = worker.evaluate("qaHost.opens.length")
    popup = toolbar(page, eid)
    if waiting:
        popup.click("#waitForCaptions")
    else:
        popup.click("#hide")
        page.wait_for_function("outputTrack(other).mode === 'hidden'")
        popup.select("#targetLang", "ja")
        popup.click("#advanced > summary")
        popup.evaluate("document.querySelector('#terms').value = 'processor = プロセッサ'")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.opens.length") == opens + 1, "Settings not applied")
    popup.close()
    request = worker.evaluate("qaHost.opens.at(-1)")
    if waiting:
        assert not request["waitForCaptions"]
        worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    else:
        assert request["targetLang"] == "ja" and request["terms"] == "processor = プロセッサ"
    page.locator(STATUS).filter(has_text="准备原片字幕").wait_for()
    page.locator(STATUS).wait_for(state="hidden", timeout=9000)
    assert page.evaluate("t => other.paused && other.currentTime === t", position)
    if waiting:
        print("PASS  pause on waiting panel retained when disabling caption wait")
    else:
        assert page.evaluate("outputTrack(other).mode === 'hidden'")
        print("PASS  native pause and hidden captions retained on language and glossary change")


def local_mp4(page, worker, eid):
    page.evaluate("other.playbackRate=1.5")
    start(page, worker, eid, wait=True)
    current = segment(page, worker, 0, 952)
    wait = page.locator(STATUS).filter(has_text="等待字幕")
    wait.wait_for(timeout=12000)
    frozen = page.evaluate("other.currentTime")
    assert page.evaluate("other.paused && !currentCue(other)") and frozen < 0.952, frozen
    worker.evaluate("qaHost.deliver()")
    page.wait_for_function("id => !other.paused && currentCue(other).includes(id)", arg=f"PCM-{current}")
    verify_native(page, worker, rate=1.5, speed_changes=1)

    seek(page, "other", 54)
    segment(page, worker, 54, 54702)
    wait.wait_for(timeout=12000)
    page.locator(NOTICE + " #sl-pause").click()
    apply_paused(page, worker, eid, waiting=True)
    seek(page, "other", 89)
    after_seek = segment(page, worker, 89, 89695)
    page.locator(STATUS).wait_for()
    page.locator(STATUS).wait_for(state="hidden", timeout=9000)
    assert page.evaluate("other.paused && other.currentTime === 89")
    audio = worker.evaluate("qaHost.audio.at(-1)")
    # Audio is submitted only in complete 2.048 s windows. From this paused
    # point 1.5x should have read 7 windows without running the player.
    assert audio["samples"] == 7 * 32768 and not audio["gaps"], audio
    page.locator("#other").click()
    page.wait_for_function("id => !other.paused && currentCue(other).includes(id)", arg=f"PCM-{after_seek}")
    opens = worker.evaluate("qaHost.opens.length")
    page.evaluate("""() => {
        other.playbackRate=2;
        window.speedTest={pos:other.currentTime,start:performance.now()};
    }""")
    page.wait_for_function("other.currentTime > speedTest.pos + 2")
    speed = page.evaluate("(other.currentTime-speedTest.pos)*1000/(performance.now()-speedTest.start)")
    assert 1.8 < speed < 2.2, speed
    assert worker.evaluate("qaHost.opens.length") == opens
    assert page.locator(NOTICE).count()
    page.evaluate("other.pause()")
    audio = worker.evaluate("qaHost.audio.at(-1)")
    lead = audio["next"] / 16000 - page.evaluate("other.currentTime")
    assert 15.36 < lead <= 18.433 and not audio["gaps"], (lead, audio)
    apply_paused(page, worker, eid, waiting=False)
    stop(page, worker, eid, rate=2, speed_changes=2)
    print(f"PASS  local blob, waited at {frozen:.3f}s, automatic continuation, manual pause retained across seek")
    print(f"PASS  original player keeps 1.5x through wait, changes to {speed:.2f}x without a new session, retained on stop")


def stop_during_wait(page, worker, eid):
    # Start from paused. After real playback has begun, the caption gate
    # pauses the video. Stopping just the captions must release that pause.
    assert page.evaluate("other.paused")
    seek(page, "other", 0)
    start(page, worker, eid, wait=True)
    segment(page, worker, 0, 952)
    page.locator(STATUS).filter(has_text="等待字幕").wait_for(timeout=12000)
    position = page.evaluate("other.currentTime")
    assert 0 < position < 0.952 and page.evaluate("other.paused"), position
    page.locator(NOTICE + " #sl-stop").click()
    idle_track(page, "other")
    assert not page.locator(NOTICE).count()
    assert not page.evaluate("other.paused"), "Caption wait still owns the pause after stop"
    page.wait_for_function("t => other.currentTime > t + 0.2", arg=position)
    print(f"PASS  stopping the caption wait at {position:.3f}s resumes the native player")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        print(f"{channel} {page.context.browser.version} · original MP4 · simulated native port")
        assert eid == EXPECTED_ID
        page.set_default_timeout(7000)
        page.goto(url)
        page.wait_for_function("other.readyState >= 2")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        observe_page(page.context.new_cdp_session(page))
        direct_mp4(page, worker, eid)
        seek_during_load(page, worker, eid)
        replace_source(page, worker)
        local_mp4(page, worker, eid)
        stop_during_wait(page, worker, eid)
        page.evaluate("URL.revokeObjectURL(other.currentSrc)")


if __name__ == "__main__":
    main(run)
