"""Explicit read-only checks with current GTFS-RT. Run separately from unit tests."""
import time
from api import fleet
from api._catalog import manifest
index=manifest()
print('catalog',index['version'],len(set(v[0] for v in index['routes'].values())))
for code in ['B23','K86','M86']:
    data=fleet.query(code,50,fleet.route_catalog(index,code),True)
    print(code,data['status'],data['count'],'age of feed',round(time.time()-data['feed_timestamp']))
    for v in data['vehicles']:
        assert not v['fresh'] or v['age_seconds']<=90
        for stop in v['upcoming_stations']:
            eta=stop['arrival']
            if eta:
                assert eta['arrival_at']>v['reported_at']
                assert eta['valid_until']<=v['reported_at']+90
                assert eta['valid_until']<=eta['arrival_at']
    if code=='B23' and data['vehicles']:
        b=fleet.bus_stations(data['vehicles'][0]['vehicle_id'])
        print('bus',b['status'],b['route'])
f=fleet.recent_feed(fleet.SOURCE)
stats=fleet.statistics(f,index,fleet.classify_stop,time.time())
assert sum(stats['components'].values())==stats['total']
print('stats',stats['total'],stats['components'],stats['freshness'])
