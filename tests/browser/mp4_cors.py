"""Exercise a cross-origin MP4 on two real loopback ports, with a simulated host."""

from original import observe_page, segment, start, stop, verify_native
from regression import EXPECTED_ID, Fixture, fixture, main, open_browser, toolbar


def undeclared(page, eid, worker, media):
    # This file is playable and even has the server's consent, but the player
    # loaded it without opting into cross-origin reads.
    page.evaluate("src => { other.src = src; return other.play(); }", media)
    assert page.evaluate("src => other.crossOrigin === null && other.currentSrc === src", media)
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "mp4")
    popup.click("#start")
    popup.wait_for("document.querySelector('#status').dataset.error === 'true'")
    assert "不支持 MP4 原片听写" in popup.evaluate("document.querySelector('#status').textContent")
    assert worker.evaluate("!qaHost.connections && !qaHost.opens.length && !qaHost.audio.length")
    popup.close()
    assert page.evaluate("!other.paused && !other.muted && !document.querySelector('#screenlingo-mp4')")
    page.wait_for_function("t => other.currentTime > t + 0.5", arg=page.evaluate("other.currentTime"))
    print("PASS  no crossorigin on player, MP4 rejected before host connection, playback continued")


def declared(page, eid, worker, media):
    page.evaluate("src => { other.crossOrigin = 'anonymous'; other.src = src; }", media)
    page.wait_for_function("src => other.currentSrc === src && other.readyState >= 2", arg=media)
    observe_page(page.context.new_cdp_session(page))
    start(page, worker, eid, wait=False)
    first = segment(page, worker, 0, 952)
    worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
    page.wait_for_function("id => !other.paused && currentCue(other).includes(id)",
                           arg=f"PCM-{first}", timeout=12000)
    assert page.evaluate("other.currentSrc === initialSource && !audit.seeks.length && !audit.paused")
    assert page.evaluate("outputTrack(other).mode === 'showing' && other.textTracks.length === 1")
    verify_native(page, worker)
    stop(page, worker, eid)
    page.wait_for_function("t => other.currentTime > t + 0.5", arg=page.evaluate("other.currentTime"))


def run(pw, channel, url, extension):
    origin = url.rstrip("/")
    requests = []

    class Media(Fixture):
        def end_headers(self):
            requests.append((self.headers.get("Origin"), self.headers.get("Sec-Fetch-Dest")))
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Expose-Headers", "Content-Range, Accept-Ranges")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

    with fixture(Media) as source, open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID and source != url
        print(f"{channel} {page.context.browser.version} · cross-origin MP4 · simulated native port")
        page.goto(url)
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        media = source + "sample.mp4"
        undeclared(page, eid, worker, media)
        # Starting an MP4 injects its decoder even when the page rejects that
        # source. Reload so the successful case starts with a clean document.
        page.reload()
        declared(page, eid, worker, media)
        assert (origin, "video") in requests and (origin, "empty") in requests, requests
        print("PASS  anonymous CORS, native video and audio fetch, timed cue, stop without rewind")


if __name__ == "__main__":
    main(run)
