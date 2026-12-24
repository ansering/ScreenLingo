"""Check the installed pair, old profiles and model switching in an isolated Chrome popup."""
from japanese_selection import DELAY, MODEL, VISIBLE, request
from regression import EXPECTED_ID, main, open_browser, toolbar

LOCAL = "document.querySelector('#provider').options[0].text"
GEMMA = "本机 · TranslateGemma 4B"
HY = "本机 · Hy-MT3 1.8B Q8"


def run(pw, channel, url, extension):
    (extension / "parakeet.enabled").touch()
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.goto(url)
        page.wait_for_function("other.readyState >= 2")
        page.evaluate("lesson.width = 320; other.width = 800")
        worker = next(w for w in page.context.service_workers if w.url.endswith("/worker.js"))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        worker.evaluate("chrome.storage.local.set({speechModel:'kotoba', sentenceSeconds:16})")
        popup = toolbar(page, eid)
        popup.select("#video", "1")
        popup.select("#source", "live")
        popup.select("#sourceLang", "ja")
        assert popup.evaluate(VISIBLE) and popup.evaluate(MODEL) == "parakeet"
        assert popup.evaluate(LOCAL) == HY and popup.evaluate(DELAY) == 16
        assert popup.evaluate("document.querySelector('#quick').hidden")
        assert popup.evaluate("""(() => {
            const start = document.querySelector('#start').getBoundingClientRect();
            const name = document.querySelector('#speechModel');
            return start.bottom <= innerHeight && document.documentElement.scrollWidth <= innerWidth &&
                name.clientWidth > 0;
        })()""")
        warm = request(page, popup, worker, "#warm")
        assert warm["parakeet"] and warm["audioSource"] == "live" and warm["targetLang"] == "zh-Hans"
        assert worker.evaluate("localTranslator === 'hy' && speechModel === 'parakeet'")
        popup.select("#targetLang", "en")
        assert popup.evaluate(LOCAL) == GEMMA
        english = request(page, popup, worker, "#warm")
        assert english["targetLang"] == "en" and worker.evaluate("localTranslator === 'gemma'")
        popup.select("#targetLang", "zh-Hans")
        popup.select("#speechModel", "kotoba")
        assert popup.evaluate(LOCAL) == GEMMA
        popup.close()
        popup = toolbar(page, eid)
        popup.select("#video", "1")
        popup.select("#source", "live")
        popup.select("#sourceLang", "ja")
        assert popup.evaluate(MODEL) == "kotoba"
        popup.select("#speechModel", "parakeet")
        assert popup.evaluate(LOCAL) == HY
        for source, lang in (("mp4", "ja"), ("live", "en"), ("live", "auto")):
            popup.select("#source", source)
            popup.select("#sourceLang", lang)
            assert not popup.evaluate(VISIBLE) and popup.evaluate(LOCAL) == GEMMA
        popup.select("#sourceLang", "ja")
        popup.select("#display", "original")
        popup.click("#unload")
        original = request(page, popup, worker, "#warm")
        assert original["parakeet"] and original["targetLang"] == "ja"
        assert worker.evaluate("localTranslator === '' && speechModel === 'parakeet'")
        popup.close()
        print("PASS  paired default, manual choice, buffer, warm-up, language and source changes, original only")


if __name__ == "__main__":
    main(run)
