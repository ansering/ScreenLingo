"""Adjust a visible bilingual cue during playback and restore the size on the next page."""

from activation import stop_live
from regression import EXPECTED_ID, main, open_browser, toolbar, wait_until


def start_live(page, eid):
    page.wait_for_function("other.readyState >= 2")
    page.evaluate("lesson.width = 120; other.width = 1054")
    popup = toolbar(page, eid)
    popup.select("#video", "1")
    popup.select("#source", "live")
    popup.select("#targetLang", "zh-Hans")
    popup.select("#display", "both")
    popup.click("#start")
    popup.close()
    page.locator("#sl-caption").filter(has_text="下一条指令").wait_for(timeout=17000)
    page.evaluate("""() => {
        window.live = document.querySelector('#screenlingo-live');
        window.interruptions = [];
        for (const event of ['pause', 'seeking'])
            other.addEventListener(event, () => interruptions.push(event));
    }""")
    page.locator("#sl-canvas").hover()


def check_size(page, percent, base=23.61):
    assert page.locator("#sl-size-reset").inner_text() == f"{percent}%"
    lines = page.locator("#sl-caption span:visible").evaluate_all("""nodes =>
        nodes.map(n => [n.textContent, parseFloat(getComputedStyle(n).fontSize)])""")
    assert [text for text, _ in lines] == ["The next instruction.", "下一条指令。"], lines
    expected = base * percent / 100
    assert abs(lines[0][1] - .8 * expected) < .05 and abs(lines[1][1] - expected) < .05, lines


def check_layout(page):
    # The floating bar must leave space for both lines and a usable timeline.
    layout = page.locator("#screenlingo-live").evaluate("""host => {
        const box = id => host.shadowRoot.querySelector('#sl-' + id).getBoundingClientRect();
        const bar = box('controls');
        return {captionGap: bar.top - box('caption').bottom, seek: box('seek').width,
                stopInset: bar.right - box('stop').right, playInset: box('play').left - bar.left};
    }""")
    assert layout["seek"] >= 60 and min(layout.values()) > 0, layout


def finish(page, worker, session, percent):
    stored = "async () => (await chrome.storage.local.get('liveCaptionSize')).liveCaptionSize"
    wait_until(page, lambda: worker.evaluate(stored) == percent, f"Size {percent}% not saved")
    watched = page.evaluate("Number(live.dataset.time)")
    page.wait_for_function("t => Number(live.dataset.time) > t", arg=watched)
    assert page.evaluate("live.isConnected && !other.paused")
    assert page.evaluate("interruptions") == []
    assert worker.evaluate("qaHost.opens.length") == session
    stop_live(page, playing=False)


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.set_default_timeout(7000)
        page.goto(url)
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        # Keep this one cue visible throughout the pointer and layout changes.
        worker.evaluate("""() => {
            qaHost.liveCue = t => ({text:'The next instruction.', translation:'下一条指令。', endMs:t+10000});
        }""")
        start_live(page, eid)
        assert page.evaluate("live.clientWidth") == 1054
        check_size(page, 100)
        check_layout(page)
        page.locator("#sl-larger").click()
        check_size(page, 110)
        page.evaluate("other.width = 320")
        page.wait_for_function("live.clientWidth === 320")
        check_layout(page)
        for button, percent in [("smaller", 100), ("smaller", 90), ("larger", 100), ("larger", 110)]:
            page.locator(f"#sl-{button}").click()
            check_size(page, percent, base=13)
        finish(page, worker, 1, 110)
        print("PASS  1054px default, both lines resize during playback, 320px controls, no restart")

        page.reload()
        start_live(page, eid)
        check_size(page, 110)
        page.locator("#sl-size-reset").click()
        check_size(page, 100)
        finish(page, worker, 2, 100)
        print("PASS  saved 110% on the next live session, reset to 100% and persisted")


if __name__ == "__main__":
    main(run)
