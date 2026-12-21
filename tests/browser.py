"""Local Chromium integration with official feed files replayed at their feed time."""
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import os
from unittest.mock import patch
import time

from playwright.sync_api import sync_playwright
from api import fleet

root=Path(fleet.__file__).resolve().parents[1]
samples=Path(os.environ['GTFS_SAMPLES'])
feeds={url:fleet.rt.FeedMessage.FromString((samples/url.split('/')[-1]).read_bytes())
       for url in (fleet.SOURCE,fleet.ARRIVALS)}
stamp=feeds[fleet.SOURCE].header.timestamp
class App(fleet.handler):
    def do_GET(self):
        if self.path in ['/tools.js','/icon.svg','/sw.js','/manifest.webmanifest']:
            mime='image/svg+xml' if self.path.endswith('svg') else 'application/manifest+json' if self.path.endswith('manifest') else 'text/javascript'
            return self.send_body(200,(root/self.path[1:]).read_bytes(),mime)
        super().do_GET()

with ThreadingHTTPServer(('127.0.0.1',0),App) as server,sync_playwright() as pw:
    Thread(target=server.serve_forever,daemon=True).start()
    browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    with patch('api.fleet.recent_feed',side_effect=feeds.get),patch('api.fleet.time.time',return_value=stamp):
        for width in [390,1280]:
            page=browser.new_page(viewport={'width':width,'height':860})
            errors=[]
            page.on('pageerror',lambda err: errors.append(str(err)))
            page.add_init_script(f'Date.now=()=>{stamp*1000}')
            page.set_default_timeout(10000)
            page.goto('http://127.0.0.1:%d/api/fleet?view=map&q=B23'%server.server_port)
            try:
                page.wait_for_selector('.bus')
                print('width',width,'markers',page.locator('.bus').count())
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                assert page.evaluate("""()=>{
                  const markers = [...document.querySelectorAll('.bus')];
                  const vehicles=[...plotted.values()];
                  return vehicles.every((b,i)=>markers[i].getAttribute('aria-label').includes(b.vehicle_id) &&
                    vehicles.every((c,j)=> Math.sign(c.latitude-b.latitude)===Math.sign(markers[i].cy.baseVal.value-markers[j].cy.baseVal.value) &&
                    Math.sign(c.longitude-b.longitude)===Math.sign(markers[j].cx.baseVal.value-markers[i].cx.baseVal.value)));
                }""")
                page.screenshot(path=str(samples/('web%d.png'%width)))
                page.locator('summary').filter(has_text='Comparar próximas').click()
                page.click('#pin')
                page.select_option('#station',index=1)
                page.click('#pin')
                page.click('#check-list')
                page.wait_for_selector('#board p')
                assert page.locator('#board p').count()==2
                page.click('[data-show=saved]');page.click('#star')
                assert page.locator('#stars button').count()==1
                page.click('[data-show=alerts]')
                assert page.evaluate("""async()=>{
                  let sent=0;
                  window.Notification={permission:'granted'};
                  const reg=await registration;
                  if(reg) reg.showNotification=()=>{sent++;};
                  const bus={vehicle_id:'demo',reported_at:epoch(),fresh:true,upcoming_stations:[{stop_id:'s',route_distance_m:125,
                    name:'Parada',arrival:{valid_until:epoch()+60,arrival_at:epoch()+110,source:'recent_gps_progress'}}]};
                  for (const threshold of [10,5,2,0]){
                    alarm={code:route.value,stop:'s',threshold,bus:'demo'};
                    checkAlarm([bus]);checkAlarm([bus]);if(alarm)return false;
                  }
                  await Promise.resolve();return sent===4;
                }""")
                page.click('[data-show=numbers]');page.click('#load-stats');page.wait_for_selector('#stats meter')
                page.click('[data-show=airport]');page.click('#load-airport');page.wait_for_selector('#flights button')
                page.click('[data-show=planner]');page.wait_for_selector('#network-stations option',state='attached')
                page.evaluate("""()=>{for (const [k,v] of stationChoice){
                  if(v==='52340')byId('origin').value=k;if(v==='50426')byId('destination').value=k;
                }}""")
                page.click('#plan-form [type=submit]');page.wait_for_selector('#plan-result .cell')
                page.click('[data-show=settings]');page.select_option('#mode','0');page.check('#text-mode')
                assert not page.locator('#map').is_visible()
                assert page.evaluate('!document.documentElement.classList.contains("light")')
                page.check('#light')
                assert page.evaluate('document.documentElement.classList.contains("light")')
                page.evaluate('Date.now=()=>'+str((stamp+100)*1000)+';expire()')
                assert page.locator('.bus').count()==0
                assert not errors
            finally:
                print('errors',errors,page.locator('#status').inner_text())
                page.close()
    browser.close()
    server.shutdown()
