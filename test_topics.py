# SPDX-License-Identifier: MIT
import json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import topics

def ask(line):
    return app.respond(line.encode()+b'\n')

app=topics.Help(90)
try:
    assert ask('{"op":"plan"}')['reason']=='no_target'
    assert ask('{"op":"search","term":"yield"}')['lines']
    assert ask('{"op":"apply"}')['reason']=='no_exclusive_grant'
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp).resolve()
        app.bind(d,lambda *args:False)
        assert not ask('{"op":"plan"}')['grant_valid']
        assert ask('{"op":"apply"}')['reason']=='no_exclusive_grant'
        for cmd in ('{"op":"apply","grant":true}','{"op":"search","op":"apply"}','{"op":"apply","pid":1}'):
            assert ask(cmd)['reason']=='invalid_or_unavailable'
        assert not ask('{"op":"search","term":"iterator"}')['built']
        assert app.bound is not app.ticket
        assert ask('{"op":"apply"}')['reason']=='no_exclusive_grant'
        assert not list(d.iterdir())
    print('PASS missing target, no binding, denial, invalid fields, stale binding, no receipts')
finally:
    app.close()

# Grant loss before and after the durable intent must never look actionable.
from unittest.mock import patch
import time
for responses, reason, next_op, intent in (
        ([True, False], 'no_exclusive_grant', 'owner_binding', False),
        ([True, True, False], 'lost_grant', 'inspect_receipts', True)):
    app = topics.Help(90)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp).resolve()
            assert ask('{"op":"search","term":"yield"}')['lines']
            size = app.size()
            sequence = iter(responses)
            app.bind(d, lambda *args: next(sequence))
            s = app.session
            s.state, s.total, s.last = 'SUSTAINED', 100, time.monotonic()
            with patch.object(topics.h, 'measure', return_value=dict(total=100, available=8, commit=50, limit=100)):
                reply = ask('{"op":"apply"}')
            assert reply['state'] == ('RECONCILE' if intent else 'NO_SAFE_ACTION')
            assert reply['reason'] == reason and reply['grant_valid'] is False, reply
            assert reply['next'] == next_op and reply['eligible_bytes'] == 0
            assert reply['retained_bytes'] == size == app.size() > 0
            assert {p.name for p in d.iterdir()} == ({'headroom.intent'} if intent else set())
    finally:
        app.close()
print('PASS changing grant before and after intent, both mappings intact')
