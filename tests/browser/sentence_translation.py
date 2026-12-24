"""Verify the actual popup, delayed clock and source changes within one translated cue."""
from activation import stop_live
from original import isolated
from regression import EXPECTED_ID, main, open_browser, toolbar, wait_until

CHECKED = "document.querySelector('#sentenceTranslation').checked"
VISIBLE = "document.querySelector('#sentenceTranslation').getClientRects().length > 0"
DELAY = "Number(document.querySelector('#delaySeconds').textContent)"
TRANSLATION = "其实，去年夏天空调坏了。"
PARTS = ["実はさ、", "去年の夏にエアコンがね", "壊れたの"]


def timeline(worker):
    result = isolated(worker, """() => {
        const live = ScreenLingoLive.create(other, {display:'both', offsetMs:100}, {});
        const states = [];
        live.view = {caption: lines => states.push(lines)};
        live.addCue({startMs:1000, endMs:4050, text:'実はさ、去年の夏にエアコンがね壊れたの',
            translation:'其实，去年夏天空调坏了。', parts:[
                {text:'実はさ、',startMs:1000,endMs:2000},
                {text:'去年の夏にエアコンがね',startMs:1900,endMs:2900},
                {text:'壊れたの',startMs:3200,endMs:4050}]});
        for (const at of [1.05, 1.15, 2.05, 3.14, 3.4]) {
            live.target = at;
            live.showCue();
        }
        live.setDisplay({display:'translated'});
        live.setDisplay({hidden:true});
        live.setDisplay({hidden:false,display:'both'});
        live.target = 4.2;
        live.showCue();
        return states;
    }""")
    assert result == [[], [PARTS[0], TRANSLATION], [PARTS[1], TRANSLATION], [TRANSLATION],
                      [PARTS[2], TRANSLATION], [TRANSLATION], [], [PARTS[2], TRANSLATION], []], result
    print("PASS  offset, overlapping original, short silence, translated-only, visibility and sentence end")


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.set_default_timeout(7500)
        page.goto(url)
        page.wait_for_function("lesson.readyState >= 2 && other.readyState >= 2")
        page.evaluate("lesson.width=160;other.width=960")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        if channel == "msedge":
            page.wait_for_timeout(6000)
        popup = toolbar(page, eid)
        timeline(worker)
        assert not popup.evaluate(VISIBLE)
        popup.select("#video", "1")
        popup.select("#source", "mp4")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#source", "live")
        assert popup.evaluate(VISIBLE) and popup.evaluate(CHECKED) and popup.evaluate(DELAY) == 12
        popup.select("#sourceLang", "ja")
        popup.select("#display", "original")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#display", "both")
        popup.select("#targetLang", "ja")
        assert not popup.evaluate(VISIBLE) and popup.evaluate(DELAY) == 5
        popup.select("#targetLang", "zh-Hans")
        assert popup.evaluate(VISIBLE) and popup.evaluate(CHECKED) and popup.evaluate(DELAY) == 12
        assert not popup.evaluate("document.querySelector('#waitForCaptions').checked")
        worker.evaluate("""([a,b,c,mt]) => {
            qaHost.holdCoverage = true;
            qaHost.liveCue = (t,n) => ({text:a+b+c, translation:n===1 ? mt : '下一句。', endMs:t+5200, parts:[
                {startMs:t, endMs:t+1800, text:a},
                {startMs:t+1800, endMs:t+3800, text:b},
                {startMs:t+3800, endMs:t+5200, text:c}]});
        }""", [*PARTS, TRANSLATION])
        popup.click("#start")
        popup.close()
        page.wait_for_function("other.currentTime > 7", timeout=16000)
        assert worker.evaluate("qaHost.opens.at(-1).sentenceTranslation && qaHost.held.length === 1")
        assert not page.locator("#sl-caption").text_content()
        worker.evaluate("qaHost.holdCoverage = false; qaHost.deliver()")
        for part in PARTS:
            page.locator("#sl-caption span").first.filter(has_text=part).wait_for(timeout=10000)
            assert page.locator("#sl-caption span").all_text_contents() == [part, TRANSLATION]
            lag = page.locator("#screenlingo-live").evaluate("e => other.currentTime - Number(e.dataset.time)")
            assert 11.5 < lag < 12.5, lag
        page.locator("#sl-play").click()
        page.wait_for_function("other.paused")
        popup = toolbar(page, eid)
        popup.select("#display", "translated")
        popup.click("#start")
        popup.close()
        page.wait_for_function("document.querySelector('#screenlingo-live').shadowRoot"
                               ".querySelector('#sl-caption').children.length === 1")
        assert page.locator("#sl-caption").text_content() == TRANSLATION
        assert worker.evaluate("qaHost.opens.length") == 1
        print("PASS  real 12-second playback, three timed originals, one persistent translation")

        page.locator("#sl-seek").click()
        page.wait_for_function("""() => {
            const live = document.querySelector('#screenlingo-live');
            return Number(live.dataset.time) > 89 && live.shadowRoot.querySelector('#sl-state').textContent.includes('已暂停');
        }""", timeout=15000)
        assert not page.locator("#sl-caption").text_content()
        assert worker.evaluate("qaHost.opens.length === 2 && qaHost.opens.at(-1).sentenceTranslation")
        page.locator("#sl-play").click()
        page.locator("#sl-caption span").filter(has_text="下一句。").wait_for(timeout=18000)
        lag = page.locator("#screenlingo-live").evaluate("e => other.currentTime - Number(e.dataset.time)")
        assert 11.5 < lag < 12.5, lag
        assert page.locator("#sl-caption span").all_text_contents() == ["下一句。"]
        page.locator("#sl-play").click()
        page.wait_for_function("other.paused")
        print("PASS  seek clears the old translation and buffers 12 seconds for the next sentence")

        popup = toolbar(page, eid)
        popup.click("#sentenceTranslation")
        assert popup.evaluate(DELAY) == 5
        popup.click("#start")
        wait_until(page, lambda: worker.evaluate("qaHost.opens.length === 3"), "Mode did not restart")
        assert worker.evaluate("!qaHost.opens.at(-1).sentenceTranslation && qaHost.opens.at(-1).epoch > 0")
        popup.close()
        page.locator("#sl-canvas").wait_for()
        stop_live(page, playing=False)
        page.reload()
        page.wait_for_function("other.readyState>=2")
        popup = toolbar(page, eid)
        popup.select("#source", "live")
        assert popup.evaluate(VISIBLE) and not popup.evaluate(CHECKED) and popup.evaluate(DELAY) == 5
        popup.close()
        print("PASS  change to fast mode, new session clock, saved choice on another page")


if __name__ == "__main__":
    main(run)
