"""Read-only smoke checks for deployed static assets, script execution and GPS."""
from playwright.sync_api import sync_playwright
import sys

with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    page=b.new_page(viewport={'width':390,'height':844})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(sys.argv[1]+'/',wait_until='domcontentloaded',timeout=40000)
    page.locator('#map polyline').first.wait_for(timeout=30000)
    page.locator('#route option').nth(5).wait_for(state='attached',timeout=25000)
    page.locator('#map .bus').first.wait_for(state='attached',timeout=30000)
    print('markers',page.locator('#map .bus').count(),'width',page.evaluate('document.documentElement.scrollWidth'))
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    assert page.evaluate('!!navigator.serviceWorker.controller || registration.then(v=>!!v)')
    assert not errors,errors
    b.close()
