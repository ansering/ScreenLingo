"""Run ScreenLingo in an isolated Chrome/Edge profile against the project's MP4.

The worker in a disposable extension copy uses fake_port.js. No host registration,
model download, external page, or changes to the installed extension are needed.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from toolbar import Popup, open_browser, wait_until

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QA = ROOT / ".lab" / "qa"
LAB = ROOT / "lab"
sys.path.insert(0, str(LAB))
from media import Fixture, fixture

EXPECTED_ID = "jadjjlbomfgimifhgficgmgpanpicdjl"


class PlayerFixture(Fixture):
    """Serve the page over real loopback HTTP so another loopback port can play media."""

    def do_GET(self):
        if self.path != "/":
            return super().do_GET()
        page = (HERE / "player.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


def copy_extension(folder):
    extension = Path(folder) / "extension"
    shutil.copytree(ROOT / "extension", extension, ignore=shutil.ignore_patterns("parakeet.enabled"))
    manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert set(manifest["permissions"]) == {"activeTab", "storage", "scripting", "nativeMessaging"}
    assert not any(manifest.get(key) for key in ("host_permissions", "optional_host_permissions",
                                                 "content_scripts", "externally_connectable"))
    worker = extension / manifest["background"]["service_worker"]
    mock = (HERE / "fake_port.js").read_text(encoding="utf-8")
    worker.write_text("'use strict';\n" + mock + "\n" + worker.read_text(encoding="utf-8"),
                      encoding="utf-8")
    return extension


def toolbar(page, extension_id):
    popup = Popup(page, extension_id)
    popup.wait_for("!document.querySelector('#refresh').disabled")
    return popup


def seek(page, player, seconds):
    page.evaluate("([name, t]) => document.getElementById(name).currentTime = t", [player, seconds])
    page.wait_for_function(f"!{player}.seeking && {player}.readyState >= 2")


def idle_track(page, player):
    page.wait_for_function(f"outputTrack({player}).mode === 'disabled'")
    count = page.evaluate(f"""() => {{
        const t = outputTrack({player});
        t.mode = 'hidden';
        const n = t.cues.length;
        t.mode = 'disabled';
        return n;
    }}""")
    assert count == 0, f"{player} still has {count} cues after stop"


def test_permission(page, extension_id, worker):
    permission = """async () => {
        const [tab] = await chrome.tabs.query({active:true, currentWindow:true});
        try {
            const result = await chrome.scripting.executeScript({
                target:{tabId:tab.id}, func:() => document.title
            });
            return result[0].result;
        } catch (error) {
            return error.message;
        }
    }"""
    before = worker.evaluate(permission)
    assert "Cannot access contents" in before, before
    popup = toolbar(page, extension_id)
    assert worker.evaluate(permission) == page.title()
    assert popup.evaluate("document.querySelector('#video').options.length") == 2
    assert popup.evaluate("document.querySelector('#video').value") == "0"
    print("PASS  activeTab granted on toolbar click, both videos found")
    return popup


def test_native_track(page, popup, worker):
    seek(page, "lesson", 1.5)
    # A saved source preference must not cause an existing Chinese track to be translated again.
    popup.select("#sourceLang", "en")
    popup.click("#start")
    page.wait_for_function("chinese.mode === 'showing' && chinese.activeCues.length")
    assert page.evaluate("chinese.activeCues[0].text") == "处理器读取下一条指令。"
    assert page.evaluate("modes(lesson)") == ["hidden", "showing"]
    popup.click("#hide")
    page.wait_for_function("chinese.mode === 'hidden'")
    popup.click("#hide")
    page.wait_for_function("chinese.mode === 'showing'")
    popup.click("#stop")
    page.wait_for_function("chinese.mode === 'disabled'")
    assert page.evaluate("modes(lesson)") == ["showing", "disabled"]
    assert worker.evaluate("qaHost.connections") == 0
    print("PASS  existing target subtitles, hide/show, previous track restored, no model")


def test_target_script(page, popup, worker):
    # An HTML track precedes the existing addTextTrack('zh-Hans') in the native track list.
    page.evaluate("""() => {
        const t = document.createElement('track');
        t.id = 'traditional';
        t.kind = 'subtitles';
        t.srclang = 'zh-Hant';
        t.src = URL.createObjectURL(new Blob(['WEBVTT\\n\\n00:00.000 --> 00:03.000\\n處理器\\n'],
                                             {type:'text/vtt'}));
        lesson.append(t);
    }""")
    page.wait_for_function("lesson.textTracks[1].language === 'zh-Hant' && lesson.textTracks[2] === chinese")
    popup.click("#refresh")
    popup.wait_for("document.querySelector('#source').textContent.includes('zh-Hant')")
    before = page.evaluate("modes(lesson)")
    popup.click("#start")
    page.wait_for_function("chinese.mode === 'showing' && chinese.activeCues.length")
    active = page.evaluate("modes(lesson)")
    assert active[2] == 'showing' and active.count('showing') == 1, (before, active)
    popup.click("#stop")
    page.wait_for_function("chinese.mode === 'disabled'")
    restored = page.evaluate("modes(lesson)")
    assert restored == before, (before, active, restored)
    page.evaluate("URL.revokeObjectURL(traditional.src); traditional.remove()")
    assert worker.evaluate("qaHost.connections") == 0
    print("PASS  exact zh-Hans preferred over earlier zh-Hant, no model",before,active,restored)


def test_track_identity(page, popup, worker):
    # A page can add a new HTML track before the user's script-created track.
    seek(page, "lesson", 1.5)
    popup.click("#refresh")
    popup.wait_for("!document.querySelector('#source').textContent.includes('zh-Hant')")
    popup.select("#video", "0")
    popup.select("#source", "track:1")
    popup.select("#targetLang", "zh-Hans")
    before = worker.evaluate("qaHost.opens.length")
    popup.click("#start")
    page.wait_for_function("chinese.mode === 'showing' && chinese.activeCues.length")
    page.evaluate("""() => {
        const t = document.createElement('track');
        t.id = 'extra-track';
        t.kind = 'subtitles';
        t.srclang = 'ja';
        t.src = '/sample.vtt';
        lesson.append(t);
    }""")
    page.wait_for_function("lesson.textTracks[2] === chinese")
    popup.click("#refresh")
    popup.wait_for("document.querySelector('#source').textContent.includes('ja')")
    selected = popup.evaluate("document.querySelector('#source').selectedOptions[0].text")
    assert "简体中文" in selected, selected
    popup.click("#hide")
    popup.wait_for("document.querySelector('#hide').textContent === '显示'")
    popup.click("#start")
    popup.wait_for("document.querySelector('#status').textContent.includes('直接显示原轨 · 简体中文')")
    assert page.evaluate("chinese.mode === 'hidden'")
    popup.click("#hide")
    page.wait_for_function("chinese.mode === 'showing'")
    assert page.evaluate("chinese.mode === 'showing' && modes(lesson).filter(m => m === 'showing').length === 1")
    assert worker.evaluate("qaHost.opens.length") == before
    popup.click("#stop")
    page.wait_for_function("chinese.mode === 'disabled' && lesson.textTracks[0].mode === 'showing'")
    page.evaluate("document.getElementById('extra-track').remove()")
    print("PASS  selected track survives insertion, refresh and reapply without a model request")


def test_track_revision(page, popup, worker):
    # A web player can revise a cue in place without changing the track length.
    seek(page, "lesson", 1.5)
    popup.select("#video", "0")
    popup.select("#source", "track:0")
    popup.select("#targetLang", "zh-Hans")
    popup.select("#display", "both")
    popup.click("#start")
    page.wait_for_function("currentCue(lesson).includes('zh-Hans / 952')")
    revision = "The processor reads the updated instruction."
    original = page.evaluate("""text => {
        const cue = lesson.textTracks[0].cues[0];
        const old = {text:cue.text, startTime:cue.startTime, endTime:cue.endTime};
        Object.assign(cue, {text, startTime:1.2, endTime:2.2});
        return old;
    }""", revision)
    seek(page, "lesson", 4)
    seek(page, "lesson", 1.5)
    page.wait_for_function("text => currentCue(lesson) === text + '\\nzh-Hans / 1200'", arg=revision)
    assert worker.evaluate("text => qaHost.requests.some(m => m.text === text && m.startMs === 1200)", revision)
    seek(page, "lesson", 2.4)
    assert not page.evaluate("currentCue(lesson)")
    # A later correction must also retire a cached future cue *before*
    # it can be displayed at the old time, when the source is still silent.
    previous = page.evaluate("""() => {
        const cue = lesson.textTracks[0].cues[1];
        const old = {text:cue.text, startTime:cue.startTime, endTime:cue.endTime};
        Object.assign(cue, {text:'The corrected instruction.', startTime:7, endTime:8});
        return old;
    }""")
    seek(page, "lesson", 6.2)
    assert not page.evaluate("currentCue(lesson)"), "Future caption appears at its obsolete start"
    seek(page, "lesson", 7.7)
    page.wait_for_function("currentCue(lesson) === 'The corrected instruction.\\nzh-Hans / 7000'")
    popup.click("#stop")
    idle_track(page, "lesson")
    page.evaluate("rows => rows.forEach((old,i) => Object.assign(lesson.textTracks[0].cues[i], old))",
                  [original, previous])
    seek(page, "lesson", 1.5)
    print("PASS  in-place source cue revision replaces text, translation and timing after seek")


def test_files(page, popup, worker):
    popup.select("#video", "1")
    popup.click("#start")
    popup.wait_for("document.querySelector('#status').textContent.includes('未发现可读字幕')")
    assert page.evaluate("other.paused && !document.querySelector('#screenlingo-live')")
    popup.select("#source", "file")
    popup.select("#display", "original")
    popup.upload("#file", HERE / "example.srt")
    popup.click("#advanced > summary")
    popup.evaluate("document.querySelector('#offset').value = '500'")
    popup.click("#start")
    page.wait_for_function("outputTrack(other)?.cues?.length === 2")
    seek(page, "other", 1.1)
    assert not page.evaluate("currentCue(other)")
    seek(page, "other", 1.6)
    assert page.evaluate("currentCue(other)") == "Local SRT\nSecond line"
    assert page.evaluate("modes(lesson)") == ["showing", "disabled"]
    popup.click("#hide")
    page.wait_for_function("outputTrack(other).mode === 'hidden'")
    popup.evaluate("document.querySelector('#offset').value = '0'")
    popup.click("#start")
    page.wait_for_function("outputTrack(other).cues?.[0]?.startTime === 0.952")
    assert page.evaluate("outputTrack(other).mode === 'hidden'")
    popup.click("#hide")
    page.wait_for_function("outputTrack(other).mode === 'showing'")
    print("PASS  hidden SRT stays hidden while applying offset")
    popup.click("#advanced > summary")
    popup.upload("#file", LAB / "sample.vtt")
    popup.click("#start")
    page.wait_for_function("outputTrack(other)?.cues?.length === 34")
    assert page.evaluate("currentCue(other)") == "The processor reads the next instruction."
    assert page.evaluate("other.textTracks.length") == 1
    popup.click("#stop")
    idle_track(page, "other")
    assert worker.evaluate("qaHost.connections") == 0
    print("PASS  no auto-capture, video choice, SRT +500ms, VTT, same track reused, no model")


def test_translation(page, popup, worker, extension_id):
    popup.select("#video", "0")
    popup.select("#source", "track:0")
    popup.select("#display", "both")
    popup.click("#advanced > summary")
    popup.select("#domain", "cpu")
    popup.evaluate("document.querySelector('#terms').value = 'processor = 处理器'")
    popup.click("#advanced > summary")
    worker.evaluate("qaHost.holdTranslation = true")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "No translation requested")
    request = worker.evaluate("qaHost.opens.at(-1)")
    assert request["mode"] == "text" and request["sourceLang"] == "en"
    assert request["terms"] == "processor = 处理器" and request["domain"] == "cpu"
    assert request["targetLang"] == "zh-Hans"
    assert page.evaluate("currentCue(lesson)") == "The processor reads the next instruction."

    popup.select("#targetLang", "ja")
    worker.evaluate("qaHost.holdTranslation = false")
    popup.click("#start")
    page.wait_for_function("currentCue(lesson).includes('ja / 952')")
    worker.evaluate("qaHost.deliver()")
    popup.close()
    # Watch the next source cue with the panel closed, then return to the first for editing.
    page.evaluate("lesson.play()")
    page.wait_for_function("!currentCue(lesson)")
    page.wait_for_function("currentCue(lesson).includes('ja / 5952')")
    page.evaluate("lesson.pause()")
    seek(page, "lesson", 1.5)
    popup = toolbar(page, extension_id)
    assert popup.evaluate("document.querySelector('#targetLang').value") == "ja"
    assert page.evaluate("currentCue(lesson)") == "The processor reads the next instruction.\nja / 952"
    assert page.evaluate("modes(lesson)") == ["hidden", "disabled", "showing"]
    assert not page.evaluate("Array.from(outputTrack(lesson).cues).some(c => c.text.includes('zh-Hans'))")

    popup.click("#correction > summary")
    popup.wait_for("document.querySelector('#revision').value === 'The processor reads the next instruction.'")
    popup.click("#next")
    popup.wait_for("document.querySelector('#revision').value === 'The decoder checks the operation.'")
    popup.click("#current")
    popup.wait_for("document.querySelector('#revision').value.includes('processor')")
    requests = worker.evaluate("qaHost.requests.length")
    worker.evaluate("qaHost.holdTranslation = true")
    popup.evaluate("document.querySelector('#revision').value = 'The CPU reads the next instruction.'")
    popup.click("#correct")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "No corrected translation requested")
    assert page.evaluate("currentCue(lesson)") == "The CPU reads the next instruction."
    assert worker.evaluate("qaHost.requests.at(-1).text") == "The CPU reads the next instruction."
    worker.evaluate("qaHost.holdTranslation = false; qaHost.deliver()")
    page.wait_for_function("currentCue(lesson).includes('ja / 952')")
    assert worker.evaluate("qaHost.requests.length") == requests + 1
    assert page.evaluate("lesson.textTracks[0].cues[0].text") == "The processor reads the next instruction."

    popup.select("#display", "translated")
    popup.click("#start")
    page.wait_for_function("currentCue(lesson) === 'ja / 952'")
    popup.close()
    # Edge dismisses open toolbars during a native fullscreen transition.
    page.evaluate("lesson.requestFullscreen()")
    seek(page, "lesson", 55)
    page.wait_for_function("currentCue(lesson) === 'ja / 54702'")
    assert page.evaluate("document.fullscreenElement === lesson && outputTrack(lesson).mode === 'showing'")
    page.evaluate("document.exitFullscreen()")
    seek(page, "lesson", 4)
    assert not page.evaluate("currentCue(lesson)")
    page.evaluate("lesson.playbackRate = 2; lesson.play()")
    page.wait_for_function("currentCue(lesson) === 'ja / 5952'")
    page.evaluate("lesson.pause()")
    assert page.evaluate("5.952 <= lesson.currentTime && lesson.currentTime < 7.481")
    popup = toolbar(page, extension_id)
    popup.click("#stop")
    idle_track(page, "lesson")
    assert page.evaluate("modes(lesson)") == ["showing", "disabled", "disabled"]
    assert worker.evaluate("qaHost.audio.length") == 0
    print("PASS  translation, terms, stale response rejected, fullscreen, correction, seek, 2x, stop")
    return popup


def audio_contexts(page):
    # The fixture has no Web Audio graph of its own. The delayed graph must close on stop.
    cdp = page.context.new_cdp_session(page)
    states = {}

    def update(event):
        ctx = event["context"]
        states[ctx["contextId"]] = ctx["contextState"]

    cdp.on("WebAudio.contextCreated", update)
    cdp.on("WebAudio.contextChanged", update)
    cdp.on("WebAudio.contextWillBeDestroyed", lambda event: states.pop(event["contextId"], None))
    cdp.send("WebAudio.enable")
    return states


def test_live(page, popup, worker, extension_id):
    states = audio_contexts(page)
    page.evaluate("lesson.width = 320; other.width = 800; other.loop = true")
    seek(page, "other", 0)
    popup.select("#video", "1")
    assert popup.evaluate("!document.querySelector('#waitForCaptions').getClientRects().length")
    popup.select("#source", "live")
    popup.select("#targetLang", "zh-Hans")
    popup.select("#display", "both")
    # This scenario measures the five-second continuous fast path.
    assert popup.evaluate("document.querySelector('#sentenceTranslation').checked")
    popup.click("#sentenceTranslation")
    assert popup.evaluate("!document.querySelector('#consent').hidden")
    assert popup.evaluate("!document.querySelector('#waitForCaptions').checked")
    assert not worker.evaluate("qaHost.audio.length")
    worker.evaluate("qaHost.holdReady = true")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "No live session opened")
    assert worker.evaluate("qaHost.opens.at(-1).waitForCaptions === false")
    popup.close()
    assert page.evaluate("other.paused && !other.muted && other.currentTime === 0")
    assert worker.evaluate("qaHost.audio[0].blocks") == 0
    worker.evaluate("qaHost.holdReady = false; qaHost.deliver()")
    page.locator("#sl-canvas").wait_for()
    page.evaluate("""() => {
        window.live = document.querySelector('#screenlingo-live');
        window.caption = live.shadowRoot.querySelector('#sl-caption');
        window.liveState = live.shadowRoot.querySelector('#sl-state');
        window.seen = [];
        new MutationObserver(() => {
            if (caption.textContent) seen.push({
                text: Array.from(caption.children, n => n.textContent),
                watched: Number(live.dataset.time), source: other.currentTime
            });
        }).observe(caption, {childList:true});
    }""")
    assert page.locator("#sl-canvas").bounding_box() == page.locator("#other").bounding_box()
    page.wait_for_function("liveState.textContent.includes('点击') || !other.paused", timeout=15000)
    if page.evaluate("liveState.textContent.includes('点击')"):
        page.locator("#sl-state").click()
    page.wait_for_function("other.currentTime > 2")
    assert page.evaluate("other.muted && !other.loop && !seen.length && lesson.paused")
    assert "running" in states.values(), states
    page.wait_for_function("seen.length > 0")
    page.locator("#sl-play").click()
    page.wait_for_function("other.paused && live.hasAttribute('data-paused')")
    cue = page.evaluate("seen[0]")
    audio = worker.evaluate("qaHost.audio[0]")
    assert cue["text"] == ["PCM-1", "zh-Hans PCM-1"], cue
    assert abs(cue["watched"] - 0.952) < 0.5, cue
    assert 4.5 < cue["source"] - cue["watched"] < 5.5, cue
    assert abs(audio["startMs"] - 952) < 500 and not audio["gaps"], audio
    assert page.evaluate("""() => {
        const canvas = live.shadowRoot.querySelector('#sl-canvas');
        return canvas.getContext('2d').getImageData(400, 220, 1, 1).data[0] > 0;
    }""")
    print(f"PASS  live PCM {audio['startMs']}ms, mock cue at watched {cue['watched']:.3f}s, "
          f"source {cue['source']:.3f}s, audio blocks {audio['blocks']}, gaps {len(audio['gaps'])}")

    frozen = page.evaluate("live.dataset.time")
    popup = toolbar(page, extension_id)
    popup.click("#hide")
    page.wait_for_function("!caption.textContent")
    popup.click("#hide")
    page.wait_for_function("caption.textContent.includes('PCM-1')")
    popup.close()
    mute = page.locator("#sl-mute")
    volume = page.locator("#sl-volume")
    mute.click()
    assert volume.input_value() == "0"
    mute.click()
    assert volume.input_value() == "0.37"
    # Zero on the slider should restore the last chosen level, not the source level.
    volume.press("ArrowRight")
    assert volume.input_value() == "0.38"
    volume.press("Home")
    assert volume.input_value() == "0" and mute.get_attribute("aria-label") == "开启声音"
    mute.click()
    assert volume.input_value() == "0.38" and mute.get_attribute("aria-label") == "静音"
    page.locator("#sl-full").click()
    page.wait_for_function("document.fullscreenElement === live")
    assert page.evaluate("live.dataset.time") == frozen
    page.locator("#sl-seek").click()  # Midpoint of our 180-second sample, in speech.
    page.wait_for_function("Number(live.dataset.time) > 89 && liveState.textContent.includes('已暂停')",
                           timeout=15000)
    assert page.evaluate("other.paused && !caption.textContent")
    page.evaluate("seen.length = 0")
    page.locator("#sl-play").click()
    page.wait_for_function("seen.length > 0", timeout=10000)
    assert page.evaluate("seen.every(c => c.text[0] === 'PCM-2')"), page.evaluate("seen")
    audio = worker.evaluate("qaHost.audio[1]")
    assert not audio["gaps"], audio
    page.locator("#sl-play").click()
    page.wait_for_function("other.paused")
    watched = page.evaluate("Number(live.dataset.time)")
    page.locator("#sl-stop").click()
    page.wait_for_function("!live.isConnected && !document.fullscreenElement && !other.seeking")
    assert abs(page.evaluate("other.currentTime") - watched) < 0.05
    assert page.evaluate("other.loop && other.paused && !other.muted && other.volume === 0.37")
    wait_until(page, lambda: all(status == "closed" for status in states.values()),
               "Delayed audio context still active")
    print(f"PASS  live pause, hide, mute, fullscreen, seek, old caption cleared, stop at {watched:.3f}s")
    return states


def test_cancel_preparation(page, worker, extension_id, states):
    page.evaluate("other.play()")
    popup = toolbar(page, extension_id)
    popup.select("#video", "1")
    popup.select("#source", "live")
    worker.evaluate("qaHost.holdReady = true")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "Expected warmup")
    popup.close()
    preparing = page.locator("#screenlingo-preparing")
    preparing.wait_for()
    assert preparing.bounding_box() == page.locator("#other").bounding_box()
    frozen = page.evaluate("other.currentTime")
    elapsed = page.locator("#sl-elapsed")
    page.wait_for_function("initial => document.querySelector('#screenlingo-preparing')"
                           ".shadowRoot.querySelector('#sl-elapsed').textContent !== initial",
                           arg=elapsed.text_content())
    assert page.evaluate("other.paused && !other.muted && !document.querySelector('#screenlingo-live')")
    assert page.evaluate("other.currentTime") == frozen
    assert all(s == "closed" for s in states.values())
    page.evaluate("""() => {
        window.resumeSeek = false;
        other.addEventListener('seeking', () => window.resumeSeek = true, {once:true});
        other.addEventListener('play', () => window.resumedAt = other.currentTime, {once:true});
    }""")
    page.locator("#sl-cancel").click()
    preparing.wait_for(state="detached")
    page.wait_for_function("!other.paused && window.resumedAt !== undefined")
    # Native playback can advance one audio buffer between pause and the next play event.
    resumed = page.evaluate("resumedAt")
    assert not page.evaluate("resumeSeek") and abs(resumed - frozen) < 0.15, (frozen, resumed)
    worker.evaluate("qaHost.holdReady = false; qaHost.deliver()")
    page.wait_for_function("other.currentTime > resumedAt + 0.5")
    assert worker.evaluate("qaHost.audio.at(-1).blocks") == 0
    assert all(s == "closed" for s in states.values())
    assert page.evaluate("!other.muted && !document.querySelector('#screenlingo-live, #screenlingo-preparing')")
    page.evaluate("other.pause()")
    print(f"PASS  in-page cancel paused {frozen:.3f}s, resumed {resumed:.3f}s, no capture, late ready ignored")


def test_restart_and_end(page, worker, extension_id, states):
    page.evaluate("other.loop = false")
    popup = toolbar(page, extension_id)
    popup.select("#video", "1")
    popup.select("#source", "live")
    worker.evaluate("qaHost.holdReady = true")
    popup.click("#start")
    wait_until(page, lambda: worker.evaluate("qaHost.held.length"), "Expected warmup")
    assert page.evaluate("other.paused && !other.muted")
    popup.click("#stop")
    page.locator("#screenlingo-preparing").wait_for(state="detached")
    worker.evaluate("qaHost.holdReady = false; qaHost.deliver()")
    assert not page.locator("#screenlingo-live").count()
    assert worker.evaluate("qaHost.audio.at(-1).blocks") == 0

    assert page.evaluate("other.paused")
    seek(page, "other", 175)
    popup.click("#start")
    popup.close()
    page.locator("#sl-canvas").wait_for()
    page.wait_for_function("other.ended", timeout=18000)
    assert page.locator("#screenlingo-live").is_visible()
    wait_until(page, lambda: worker.evaluate("qaHost.audio.at(-1).flushed"), "Missing final audio flush")
    final = worker.evaluate("qaHost.audio.at(-1)")
    assert not final["gaps"] and final["detected"], final
    page.locator("#sl-caption").filter(has_text=f"PCM-{final['number']}").wait_for()
    page.locator("#screenlingo-live").wait_for(state="detached", timeout=7000)
    assert page.evaluate("other.ended && other.paused && !other.muted && other.volume === 0.37")
    wait_until(page, lambda: all(status == "closed" for status in states.values()),
               "Audio graph still active after final playback")
    print("PASS  interrupted warmup, late ready ignored, restart, final speech after source ends, audio closed")


def test_cross_origin(page, worker, extension_id):
    # A second loopback port has a different origin. It allows playback, without CORS.
    with fixture(PlayerFixture) as other_origin:
        page.evaluate("url => { other.src = url; return other.play(); }", other_origin + "sample.mp4")
        popup = toolbar(page, extension_id)
        popup.select("#video", "1")
        popup.select("#source", "live")
        count = worker.evaluate("qaHost.opens.length")
        popup.click("#start")
        popup.wait_for("document.querySelector('#status').dataset.error === 'true'")
        assert "不支持同页听写" in popup.evaluate("document.querySelector('#status').textContent")
        assert worker.evaluate("qaHost.opens.length") == count
        assert page.evaluate("!other.paused && !other.muted && !document.querySelector('#screenlingo-live')")
        popup.close()
        page.wait_for_function("start => other.currentTime > start + 1", arg=page.evaluate("other.currentTime"))
        page.evaluate("other.pause()")
    print("PASS  cross-origin media without CORS rejected before host open, native playback intact")


def test_player_replaced(page, worker, extension_id, states):
    page.evaluate("other.src = '/sample.mp4'; other.play()")
    popup = toolbar(page, extension_id)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.click("#start")
    popup.close()
    page.locator("#sl-caption span").first.wait_for(timeout=17000)
    assert page.evaluate("other.muted && !other.paused")
    stops = worker.evaluate("qaHost.stops")
    page.evaluate("""() => {
        window.oldPlayer = other;
        const layer = document.querySelector('#screenlingo-live');
        // Inspect teardown before Chromium's later automatic pause of a detached video.
        const observer = new MutationObserver(() => {
            if (layer.isConnected) return;
            observer.disconnect();
            window.onRemoval = {paused:oldPlayer.paused, muted:oldPlayer.muted, time:oldPlayer.currentTime};
        });
        observer.observe(document.documentElement, {childList:true});
        window.newPlayer = Object.assign(document.createElement('video'), {
            id: oldPlayer.id, width:800, controls:true, volume:0.61, src:'/sample.mp4'
        });
        oldPlayer.replaceWith(newPlayer);
        return newPlayer.play();
    }""")
    page.wait_for_function("window.onRemoval")
    removal = page.evaluate("onRemoval")
    assert removal["paused"] or removal["muted"], removal
    wait_until(page, lambda: worker.evaluate("qaHost.stops") == stops + 1, "Host kept old session")
    blocks = worker.evaluate("qaHost.audio.at(-1).blocks")
    page.wait_for_function("newPlayer.currentTime > 1")
    assert page.evaluate("oldPlayer.paused && !oldPlayer.isConnected && oldPlayer.volume === 0.37")
    assert page.evaluate("!newPlayer.paused && !newPlayer.muted && newPlayer.volume === 0.61")
    assert page.evaluate("!newPlayer.textTracks.length && !document.querySelector('#screenlingo-live, #screenlingo-preparing')")
    assert worker.evaluate("qaHost.audio.at(-1).blocks") == blocks
    assert all(s == "closed" for s in states.values())
    page.evaluate("newPlayer.pause()")
    print("PASS  replaced video silent at teardown, capture stopped, new player unaffected")


def test_wait_for_captions(page, worker, extension_id, states):
    page.evaluate("window.watchVideo = document.querySelector('#other'); watchVideo.currentTime = 0")
    page.wait_for_function("!watchVideo.seeking && watchVideo.readyState >= 2")
    popup = toolbar(page, extension_id)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.click("#waitForCaptions")
    worker.evaluate("qaHost.holdCoverage = true")
    popup.click("#start")
    popup.close()
    page.locator("#sl-canvas").wait_for()
    assert worker.evaluate("qaHost.opens.at(-1).waitForCaptions === true")
    page.evaluate("""() => {
        window.waitView = document.querySelector('#screenlingo-live');
        window.waitNotice = waitView.shadowRoot.querySelector('#sl-wait');
        window.waitText = waitView.shadowRoot.querySelector('#sl-caption');
    }""")
    stalled = "watchVideo.paused && waitNotice.textContent.includes('等待字幕')"
    page.wait_for_function(stalled, timeout=15000)
    wait_until(page, lambda: "suspended" in states.values(), "Audio didn't pause with video")
    cue = worker.evaluate("qaHost.audio.at(-1)")
    watched = page.evaluate("Number(waitView.dataset.time)")
    assert 0 < watched < 0.952 and watched * 1000 < cue["startMs"], (watched, cue)
    assert page.evaluate("!waitText.textContent && !waitView.hasAttribute('data-paused')")
    frozen = page.evaluate("[watchVideo.currentTime, waitView.dataset.time]")
    # Observe more than two PCM block intervals with both media clocks stopped.
    page.wait_for_timeout(300)
    assert page.evaluate("[watchVideo.currentTime, waitView.dataset.time]") == frozen

    # Release the first speech result and coverage together, delaying the next batch.
    worker.evaluate("qaHost.deliver()")
    page.wait_for_function("!watchVideo.paused && !waitNotice.textContent && waitText.textContent")
    assert f"PCM-{cue['number']}" in page.evaluate("waitText.textContent")
    assert "running" in states.values()
    resumed = page.evaluate("Number(waitView.dataset.time)")
    page.wait_for_function(stalled, timeout=8000)
    page.locator("#sl-play").click()
    page.wait_for_function("waitView.hasAttribute('data-paused')")
    worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    page.wait_for_timeout(300)
    assert page.evaluate("watchVideo.paused && waitView.hasAttribute('data-paused')")
    assert "suspended" in states.values()
    page.locator("#sl-play").click()
    page.wait_for_function("!watchVideo.paused && !waitNotice.textContent")
    page.locator("#sl-stop").click()
    page.wait_for_function("!waitView.isConnected && !watchVideo.muted")
    print(f"PASS  caption wait froze at {watched:.3f}s, resumed with cue at {resumed:.3f}s, manual pause won")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, extension_id):
        print(f"{channel} {page.context.browser.version} · {extension_id} · simulated native port")
        assert extension_id == EXPECTED_ID
        page.set_default_timeout(6000)
        page.goto(url)
        page.wait_for_function("lesson.readyState >= 2 && other.readyState >= 2 && "
                               "lesson.textTracks[0].cues?.length === 34")
        worker = next(w for w in page.context.service_workers
                      if w.url == f"chrome-extension://{extension_id}/worker.js")
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect' && qaHost.connections === 0")
        # A fresh headless Edge 159 profile dismissed even an untouched popup
        # 5.2 seconds after launch. Start this multi-step scenario after startup.
        if channel == "msedge":
            page.wait_for_timeout(6000)
        popup = test_permission(page, extension_id, worker)
        test_native_track(page, popup, worker)
        test_target_script(page, popup, worker)
        test_track_identity(page, popup, worker)
        popup.close()
        popup = toolbar(page, extension_id)
        test_files(page, popup, worker)
        popup.close()
        popup = toolbar(page, extension_id)
        test_track_revision(page, popup, worker)
        popup.close()
        popup = toolbar(page, extension_id)
        popup = test_translation(page, popup, worker, extension_id)
        states = test_live(page, popup, worker, extension_id)
        test_cancel_preparation(page, worker, extension_id, states)
        test_restart_and_end(page, worker, extension_id, states)
        test_cross_origin(page, worker, extension_id)
        test_player_replaced(page, worker, extension_id, states)
        test_wait_for_captions(page, worker, extension_id, states)


def main(run_case=run):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    args = parser.parse_args()
    QA.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=QA) as tmp:
        os.environ["TEMP"] = os.environ["TMP"] = tmp
        extension = copy_extension(tmp)
        with fixture(PlayerFixture) as url, sync_playwright() as pw:
            run_case(pw, args.channel, url, extension)


if __name__ == "__main__":
    main()
