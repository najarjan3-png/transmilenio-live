"""Smoke test an explicit, public Vercel deployment without credentials."""
import json, sys, time
from urllib.request import urlopen
from urllib.error import HTTPError
from pathlib import Path

base=sys.argv[1]
def get(path,status=200):
    try:
        res=urlopen(base+path,timeout=35)
    except HTTPError as exc:
        res=exc
    with res:
        data=res.read()
        print(path.split('id=')[0],res.status,len(data),res.headers.get_content_type(),flush=True)
        assert res.status==status
        return data

def api(q,status=200):
    return json.loads(get('/api/fleet?'+q,status))
for path,file in [('/','tracker.html'),('/api/fleet?view=map','tracker.html'),('/api/fleet?view=spec','openapi.json'),('/tools.js','tools.js'),('/sw.js','sw.js'),('/icon.svg','icon.svg'),('/manifest.webmanifest','manifest.webmanifest')]:
    assert get(path)==Path('official-api',file).read_bytes(),file
assert api('view=live',400)['error']=='invalid_route_query'
assert api('view=live&q=UNLISTED-XYZ',404)['error']=='route_not_found'
catalog=api('view=catalog')
print(catalog['version'],len(catalog['routes']))
assert api('view=network&search=Prado')['stations']
assert api('view=route&q=B23')['shapes']
live=api('view=live&q=B23&limit=50')
print('age',round(time.time()-live['feed_timestamp']),'reported',live['count'])
assert abs(time.time()-live['feed_timestamp'])<=90
for b in live['vehicles']:
    if b['fresh']:
        assert b['age_seconds']<=90
        vehicle=api('view=bus&id='+b['vehicle_id'])
        assert vehicle['vehicle_id']==b['vehicle_id']
        break
assert 'circulation' in api('view=live&q=CORREDORES')
stats=api('view=stats')
assert sum(stats['components'].values())==stats['total']
print(stats['total'],stats['freshness'])
assert api('view=airport')['services']
assert api('view=compare&origin=52340&destination=50426')['comparison']['estimates']
assert api('view=plan&origin=52340&destination=50426')['legs']
