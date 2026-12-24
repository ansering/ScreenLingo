"""Click the real on-screen controls while a video is in native fullscreen."""
from regression import EXPECTED_ID, idle_track, main, open_browser, toolbar, wait_until


def click_fullscreen(page, host, selector):
    # Native fullscreen can route clicks to the underlying video. Test an
    # actual pointer at the displayed button, never dispatch a JS click.
    page.wait_for_function("""id => document.fullscreenElement === other &&
        document.getElementById(id)?.matches(':popover-open')""",arg=host)
    button = page.locator('#'+host+' '+selector)
    button.wait_for()
    r = button.bounding_box()
    page.mouse.click(r['x']+r['width']/2, r['y']+r['height']/2)


def start(page, eid, enable=False, source='mp4'):
    popup = toolbar(page,eid)
    popup.select('#video','1')
    popup.select('#source',source)
    if enable:
        popup.click('#waitForCaptions')
    assert popup.evaluate("document.querySelector('#waitForCaptions').checked")
    popup.click('#start')
    popup.wait_for("!document.querySelector('#stop').disabled")
    popup.close()


def run(pw, channel, url, extension):
    with open_browser(pw, channel, extension) as (page, eid):
        assert eid == EXPECTED_ID
        page.set_default_timeout(7000)
        page.goto(url)
        page.wait_for_function('other.readyState >= 2')
        worker = next(w for w in page.context.service_workers if w.url.endswith('/worker.js'))
        assert worker.evaluate("chrome.runtime.connectNative.name === 'connect'")
        worker.evaluate('qaHost.holdReady = true')
        start(page,eid,enable=True)
        wait_until(page,lambda: worker.evaluate('qaHost.held.length'),'No pending warmup')
        page.evaluate('other.requestFullscreen()')
        click_fullscreen(page,'screenlingo-preparing','#sl-cancel')
        page.wait_for_function("!document.querySelector('#screenlingo-preparing')")
        assert page.evaluate("document.fullscreenElement === other && other.paused && !other.muted")
        wait_until(page,lambda: worker.evaluate('qaHost.stops'),'Cancel did not reach host')
        page.evaluate('document.exitFullscreen()')
        print('PASS  native fullscreen, visible warmup and cancel by pointer')

        worker.evaluate('qaHost.holdReady = false; qaHost.deliver(); qaHost.holdCoverage = true')
        start(page,eid)
        notice = 'screenlingo-mp4'
        status = page.locator('#'+notice+' #sl-status').filter(has_text='等待字幕')
        page.locator('#'+notice).wait_for()
        page.evaluate('other.requestFullscreen()')
        status.wait_for(timeout=12000)
        assert page.evaluate('document.fullscreenElement === other && other.paused')
        click_fullscreen(page,notice,'#sl-pause')
        page.wait_for_function("""document.querySelector('#screenlingo-mp4')
            .shadowRoot.querySelector('#sl-pause').textContent === '继续'""")
        page.evaluate('document.exitFullscreen()')
        page.wait_for_function('!document.fullscreenElement')
        page.locator('#'+notice+' #sl-pause').wait_for()
        frozen = page.evaluate('other.currentTime')
        worker.evaluate('qaHost.holdCoverage = false; qaHost.deliver()')
        status.wait_for(state='hidden')
        assert page.evaluate('t => other.paused && other.currentTime === t', frozen)
        page.locator('#other').click()
        page.wait_for_function('other.currentTime > 1.2 && other.textTracks[0].activeCues.length')
        pop = toolbar(page,eid)
        pop.click('#stop')
        pop.close()
        idle_track(page,'other')
        assert not page.locator('#'+notice).count()
        print('PASS  visible wait, manual pause across fullscreen exit and subtitle delivery, then resume and stop')

        # The original video can enter fullscreen while the local models are loading.
        # The default sentence mode buffers twelve seconds after preparation.
        page.goto(url)
        page.wait_for_function('other.readyState >= 2')
        page.evaluate('other.volume = 0')
        worker.evaluate('qaHost.holdReady = true')
        start(page,eid,source='live')
        wait_until(page,lambda: worker.evaluate('qaHost.held.length'),'No pending live warmup')
        page.evaluate('other.requestFullscreen()')
        page.wait_for_function("document.querySelector('#screenlingo-preparing')?.matches(':popover-open')")
        worker.evaluate('qaHost.holdReady = false; qaHost.deliver()')
        host = 'screenlingo-live'
        layer = page.locator('#'+host)
        layer.wait_for()
        page.wait_for_function("other.currentTime > 1")
        assert page.evaluate("document.fullscreenElement === other")
        assert layer.evaluate("e => document.elementFromPoint(innerWidth/2,innerHeight/2) === e"), (
            'Delayed picture behind native fullscreen')
        assert page.locator('#sl-canvas').bounding_box() == page.locator('#other').bounding_box()
        page.locator('#sl-caption').filter(has_text='PCM-').wait_for(timeout=17000)
        source, watched = layer.evaluate("e => [other.currentTime, Number(e.dataset.time)]")
        assert 11.5 < source - watched < 12.5
        assert page.locator('#sl-mute').get_attribute('aria-label') == '开启声音'
        page.locator('#sl-mute').click()
        assert page.locator('#sl-volume').input_value() == '0.5'
        page.locator('#sl-play').click()
        page.wait_for_function("other.paused && document.querySelector('#screenlingo-live').hasAttribute('data-paused')")
        page.locator('#sl-seek').click()
        page.wait_for_function("other.currentTime > 89 && other.currentTime < 91 && !other.seeking")
        page.locator('#sl-full').click()
        page.wait_for_function('!document.fullscreenElement && !document.querySelector("dialog:modal")')
        assert layer.evaluate("e => e.parentElement === document.documentElement")
        # A player container can also own fullscreen, with its own buttons next to the video.
        page.evaluate('document.body.requestFullscreen()')
        page.wait_for_function("document.querySelector('#screenlingo-live').parentElement === document.body")
        assert layer.bounding_box() == page.locator('#other').bounding_box()
        page.locator('#sl-full').click()
        page.wait_for_function("!document.fullscreenElement")
        page.evaluate('other.requestFullscreen()')
        page.wait_for_function("document.querySelector('dialog:modal #screenlingo-live')")
        page.keyboard.press('Escape')
        page.wait_for_function("!document.fullscreenElement && !document.querySelector('dialog:modal')")
        page.locator('#sl-stop').click()
        layer.wait_for(state='detached')
        page.wait_for_function('!other.seeking')
        assert page.evaluate("other.paused && other.volume === 0 && !other.muted")
        print('PASS  native fullscreen during live preparation, delayed captions, restore audio, pause and exit')


if __name__ == '__main__':
    main(run)
