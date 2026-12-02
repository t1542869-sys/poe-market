"""Populate only the explicitly supplied temporary Chromium test profile."""

import os
from pathlib import Path
import time

from integration.dashboard import import_local
from local import app, market_data


def main():
    root = Path(os.environ['POE_PRIVATE_ROOT']).resolve(strict=True)
    if not (root/'browser-fixture').is_file():
        raise ValueError('Chromium fixture marker missing')
    app.DB = root/'analytics.sqlite3'
    c, d = market_data.COINS.values()
    item = 'Metadata/Items/Currency/CurrencyAddModToRare'
    hour = int(time.time()) // 3600 * 3600 - 3600
    for realm, league in [('poe1','Browser Fixture'), ('poe2','PoE2 Fixture')]:
        for stamp in range(hour-4*3600, hour+1, 3600):
            rows = []
            for a,b,u,v in ((c,item,100,200),(item,d,40,120),(d,c,600,120)):
                rows.append({'league':league, 'market_pair':[a,b], 'volume_traded':{a:u,b:v}})
            app.ingest(realm, stamp, {'markets': rows}, f'fixture_{realm}')
    import_local('radar','poe1','Browser Fixture',
                 dict(id='browser-guide', realm='poe1', league='Browser Fixture', patch='fixture',
                      observed_at=hour, build='測試流派', source_url='https://example.org/guide', evidence='Fixture',
                      claims=[dict(id=item, kind='material', role='required', evidence='Fixture')]))


if __name__ == '__main__':
    main()
