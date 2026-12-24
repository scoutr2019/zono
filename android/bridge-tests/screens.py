"""Capture only a fresh local demo with a fake provider and no real accounts."""
import base64
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

ids = ['1464822759023-fed622ff2c3b', '1519501025264-65ba15a82390',
       '1470770841072-f978cf4d019e', '1441974231531-c6227db76b6e',
       '1469474968028-56623f02e42e', '1500530855697-b586d89ba3ee',
       '1451187580459-43490279c0fa','1470252649378-9c29740c9fa8',
       '1500534623283-312aade485b7','1518837695005-2083093ee35b']


def photo(key):
    try:
        size = 1400 if key == ids[0] else 480
        with urlopen(f'https://images.unsplash.com/photo-{key}?w={size}&q=85', timeout=10) as response:
            return response.read()
    except OSError:
        return None


with ThreadPoolExecutor(10) as pool:
    photos = list(pool.map(photo, ids))


def route_asset(route):
    base = 'https://test.local/'
    url = route.request.url.split('?')[0]
    if url.startswith(base):
        name = url[len(base):]
        if name.startswith('photo-'):
            data = photos[int(name.split('-')[1])]
            if data:
                return route.fulfill(body=data, content_type='image/jpeg')
        path = Path('webos') / name
        if path.resolve().is_relative_to(Path('webos').resolve()) and path.is_file():
            return route.fulfill(path=path)
    route.abort()


def shot(page, name):
    page.wait_for_timeout(650)
    data = page.screenshot(path=f'Zono-{name}.jpg', type='jpeg', quality=91)
    # Inline preview for clients that can read CI logs but not download artifacts.
    preview = base64.b64encode(data).decode('ascii')
    for start in range(0, len(preview), 3000):
        print(f'JPEG {name} {start} {preview[start:start+3000]}')


with sync_playwright() as pw:
    chrome = pw.chromium.launch(channel='chrome')
    p = chrome.new_page(viewport=dict(width=1280, height=800), has_touch=True, locale='nl-BE',
                        timezone_id='Europe/Brussels')
    p.route('**/*', route_asset)
    p.add_init_script('window.ZonoAndroid={canUpdate(){return false},rect(){}}')
    p.goto('https://test.local/index.html?touch')
    shot(p, 'Aanmelden')
    p.evaluate("""() => {
      const s = Zono.state;
      s.source = {type:'m3u', m3u:'https://example.invalid/list'};
      const titles = ['De laatste berg','Stad bij nacht','Stil water','Het groene spoor','Tegenlicht',
                      'Zomer aan zee','Buiten de dampkring','Het gouden uur','Onderweg','De oversteek'];
      s.items = titles.map((title,i)=>({kind:'movie',id:'m'+i,title,added:100-i, rating:9.2-i*.2,
        group:['Avontuur','Thriller','Drama'][i%3],image:'photo-'+i,backdrop:'photo-'+i,
        plot:i?'':'Na jaren keert Noor terug naar de Alpen. Op de laatste tocht van het seizoen vindt ze een spoor van haar verdwenen broer.'}));
      ['Vlaanderen','Nederland','Sport','Nieuws','Kinderen','Muziek','Documentaires','Internationaal'].forEach((group,i)=>{
        ['Kanaal Noord','Studio Zuid','Focus Nieuws','Sport Plus','Arena Sport','Nova Cinema','Kleine Ster','Muziekmix','Reiswereld','Panorama'].forEach((title,j)=>{
          s.items.push({kind:'live',title,group,id:'l'+i+'-'+j,url:'https://example.invalid/'+i+'/'+j});
        });
      });
      Zono.buildShelves(); Zono.render();
    }""")
    shot(p, 'Ontdekken')
    p.locator('[data-key=menu-live]').tap()
    shot(p, 'Live-TV')
    p.set_viewport_size(dict(width=800,height=1280))
    p.locator('[data-key=menu-movies]').tap()
    shot(p, 'Films')
    chrome.close()
