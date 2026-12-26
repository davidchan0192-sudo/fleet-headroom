# SPDX-License-Identifier: MIT
import sys, tempfile, threading, json, time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import headroom as h

hot=dict(total=100, available=9, commit=80, limit=120)
cool=dict(hot,available=13)
def ready():
    s=h.Session(90)
    for n in (0,15,30):
        s.state=s._tick(n,hot)
    return s

def tests(root):
    s=h.Session(90)
    assert s._tick(0,hot)=='TRANSIENT'
    assert s._tick(15,cool)=='HEALTHY'
    assert s._tick(30,None)=='UNKNOWN'
    assert s._tick(45,hot)=='TRANSIENT' and s._tick(90,hot)=='TRANSIENT'
    s=ready()
    assert s.state=='SUSTAINED'
    assert s._tick(45,dict(cool,available=11))=='HYSTERESIS'
    for t in range(60,150,15):
        assert s._tick(t,cool)=='COOLDOWN'
    assert s._tick(150,cool)=='RECOVERED'
    for t in range(165,86565,15):
        assert s._tick(t,cool)=='HEALTHY'
    assert not list(root.iterdir())
    op={'op':'apply'}
    c=h.Cache(b'x'*4096,rebuildable=True)
    s=ready()
    assert s.request(op,object())['state']=='NO_SAFE_ACTION'
    assert s.request(dict(op,pid=1),c)['reason']=='unsupported'
    t=c.park()
    c.read()
    assert s.request(op,c,t)['reason']=='active_or_stale'
    t=c.park()
    assert s.request(op,c,t)['reason']=='no_rights'
    def yes(*a):return True
    assert s.request(op,c,t,incident=root,grant=lambda *a:None)['state']=='NO_SAFE_ACTION'
    assert s.request({'op':'plan'},c,t)['state']=='PLAN' and not list(root.iterdir())
    assert s.request(op,c,t,incident=root,grant=yes)['state']=='RELEASED'
    assert c.read() is None
    b=h.Cache(b'b',rebuildable=True)
    assert s.request(op,b,b.park(),incident=root,grant=yes)['reason']=='episode_decided'
    assert ready().request(op,b,b.park(),incident=root,grant=yes)['state']=='RECONCILE'
    b.close()
    crash=root/'loss'
    crash.mkdir()
    b=h.Cache(b'z',rebuildable=True)
    original=h.once
    def fault(path,data):
        if path.suffix=='.result':raise OSError()
        original(path,data)
    with patch.object(h,'once',fault):
        assert ready().request(op,b,b.park(),incident=crash,grant=yes)['state']=='RECONCILE'
    assert b.read() is None and (crash/'headroom.intent').exists()
    race=root/'race'
    race.mkdir()
    bar=threading.Barrier(2,timeout=3)
    results=[]
    def contender():
        c=h.Cache(b'c',rebuildable=True)
        try:
            def grant(*args):
                if not getattr(c,'started',False):
                    c.started=True
                    bar.wait()
                return True
            results.append(ready().request(op,c,c.park(),incident=race,grant=grant)['state'])
        finally:c.close()
    threads=[threading.Thread(target=contender) for _ in range(2)]
    for th in threads:th.start()
    for th in threads:th.join()
    assert sorted(results)==['RECONCILE','RELEASED'],results
    print(json.dumps(dict(state='PASS',race=sorted(results),idle_samples=5760)))

if not __debug__:raise RuntimeError('assertions required')
with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
    with patch.object(h,'measure',return_value=hot),patch.object(time,'monotonic',return_value=30):
        tests(Path(tmp).resolve())

