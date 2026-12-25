"""Run from the repository root with Playwright and Chrome. No provider required."""
from pathlib import Path
from playwright.sync_api import sync_playwright


def local_assets(route):
    url = route.request.url
    base = "https://test.local/"
    if url.startswith(base):
        path = Path("webos") / url[len(base):].split("?")[0]
        if path.resolve().is_relative_to(Path("webos").resolve()) and path.is_file():
            route.fulfill(path=path)
            return
    route.abort()


def check(browser, width, height, tv=False):
    page = browser.new_page(viewport=dict(width=width, height=height), has_touch=not tv, locale="nl-BE")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", local_assets)
    page.add_init_script("""window.ZonoAndroid = {
        load(){}, rect(){}, play(){}, pause(){}, stop(){}, seek(){}, canUpdate(){return false}
    }""")
    page.set_default_timeout(5000)
    page.goto("https://test.local/index.html" + ("" if tv else "?touch"))
    assert page.evaluate("!!window.Zono"), errors
    if tv:
        assert not page.locator("html.touch").count()
        assert page.locator(".login .phone").count()
        page.keyboard.press("ArrowRight")
        assert not errors, errors
        page.close()
        return
    page.locator("[data-key=tab-m]").tap()
    assert page.locator("[data-key=in-m3u]").is_visible()
    page.evaluate("""() => {
        let s = Zono.state;
        s.source = {type:'m3u', m3u:'https://example.invalid/list'};
        s.items = Array.from({length:300}, (_,i) => ({
            kind:i<150?'live':'movie', id:'id'+i, title:'Zono '+i,
            group:'Test', url:'https://example.invalid/'+i
        }));
        Zono.buildShelves();
        Zono.render();
    }""")
    for section in ['live', 'guide', 'movies', 'series', 'search', 'settings', 'discover']:
        page.locator('[data-key=menu-' + section + ']').tap()
        assert page.evaluate("Zono.state.page") == section, errors
        assert page.locator(".main").is_visible()
        if section == "live":
            channel = page.locator(".channels .row-item").first
            channel.evaluate("""el => el.dispatchEvent(new TouchEvent("touchstart", {bubbles:true,
                touches:[new Touch({identifier:0, target:el, clientX:5, clientY:5})]}))""")
            page.wait_for_function("Zono.state.favorites.length === 1")
            page.dispatch_event("body", "touchend")
            channel.tap()
            assert page.locator("#player").is_visible(), errors
            page.set_viewport_size(dict(width=height, height=width))
            page.wait_for_function("Math.abs(document.body.getBoundingClientRect().width-innerWidth)<3")
            assert page.locator("#player").is_visible()
            page.locator(".touch-controls button").first.tap()
            assert page.locator("#player").is_hidden()
            page.set_viewport_size(dict(width=width, height=height))
        if section == "movies":
            page.eval_on_selector(".main .scroll-y", "e=>e.scrollTop=e.scrollHeight")
            page.wait_for_function("document.querySelectorAll('.grid .card').length > 50")
            page.locator(".grid .card").first.tap()
            page.locator("[data-key=d-play]").tap()
            page.evaluate("ZonoVideoEvent('loadedmetadata', 30, 600, false, 0)")
            buttons = page.locator(".touch-controls button")
            buttons.nth(3).tap()
            assert page.evaluate("ZonoNativeVideo.currentTime") == 40
            buttons.nth(2).tap()
            assert page.evaluate("ZonoNativeVideo.paused")
            buttons.first.tap()
        assert not errors, errors
    page.close()


with sync_playwright() as pw:
    chrome = pw.chromium.launch(channel="chrome")
    for size in [(1280, 800), (800, 1280), (390, 844)]:
        check(chrome, *size)
    check(chrome, 1920, 1080, tv=True)
    chrome.close()
