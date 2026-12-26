# SPDX-License-Identifier: MIT
"""Local CPython help concordance. Owner calls tick and bind, agents send JSON lines."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import headroom as h

SOURCE = Path(sys.base_prefix) / 'Lib' / 'pydoc_data' / 'topics.py'
WORD = re.compile(r'[a-zA-Z_][a-zA-Z_0-9]{0,63}')


def source():
    with SOURCE.open('rb') as f:
        raw = f.read(2*h.MiB + 1)
    if not 0 < len(raw) <= 2*h.MiB:
        raise ValueError('unsupported help source')
    return raw, hashlib.sha256(raw).hexdigest()


def concordance(raw):
    # Parse only the shipped help dictionary. Never execute a document.
    nodes = ast.parse(raw).body
    if (len(nodes) != 1 or not isinstance(nodes[0], ast.Assign)
            or len(nodes[0].targets) != 1 or not isinstance(nodes[0].targets[0], ast.Name)
            or nodes[0].targets[0].id != 'topics'):
        raise ValueError('unknown schema')
    topics = ast.literal_eval(nodes[0].value)
    hits = {}
    for topic, text in topics.items():
        for n, line in enumerate(text.splitlines(), 1):
            for word in set(WORD.findall(line.lower())):
                hits.setdefault(word, {}).setdefault(topic, []).append(n)
    # One posting list per term. No source text held, no persistent index.
    return b''.join(b'\n' + word.encode() + b'\t' +
                    json.dumps(hits[word], sort_keys=True, separators=(',', ':')).encode()
                    for word in sorted(hits)) + b'\n'


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('duplicate field')
    return dict(pairs)


class Help:
    """One serialized foreground owner. No agent-supplied capabilities."""
    def __init__(self, threshold):
        self.session = h.Session(threshold)
        self.cache = self.ticket = self.digest = None
        self.incident = self.check = self.bound = None

    def bind(self, incident, check):
        # A single parked generation, never transfer its grant across a query.
        if self.bound is not None or self.ticket is None or not callable(check):
            raise ValueError('one parked binding required')
        self.incident, self.check, self.bound = incident, check, self.ticket

    def size(self):
        return 0 if self.cache is None or self.cache._mapping.closed else len(self.cache._mapping)

    def search(self, term):
        self.ticket = None
        start = time.perf_counter_ns()
        miss = not self.size()
        if miss:
            s = h.measure()
            if not h.valid(s) or min(s['available'], s['limit']-s['commit']) < 512*h.MiB:
                return h.stop('insufficient_rebuild_margin')
            raw, digest = source()
            if self.digest is not None and digest != self.digest:
                return h.stop('source_changed')
            self.cache = h.Cache(concordance(raw), rebuildable=True)
            self.digest = digest
        with self.cache.lock:
            self.cache.ticket = None
            data = self.cache._mapping
            key = b'\n' + term.lower().encode() + b'\t'
            pos = data.find(key)
            hits = {}
            if pos >= 0:
                first = pos + len(key)
                hits = json.loads(data[first:data.find(b'\n', first)])
        self.ticket = self.cache.park()
        return dict(state='ANSWER', term=term, topics=len(hits), lines=sum(map(len, hits.values())),
                    examples={k:v[:3] for k,v in list(hits.items())[:5]},
                    postings_sha256=hashlib.sha256(json.dumps(hits,sort_keys=True).encode()).hexdigest(),
                    source_sha256=self.digest, built=miss, elapsed_ns=time.perf_counter_ns()-start)

    def permitted(self, ticket, path, threshold):
        return (ticket is not None and ticket is self.ticket is self.bound
                and path == self.incident and threshold == self.session.threshold
                and self.cache.pid == os.getpid() and source()[1] == self.digest
                and self.check(ticket, path, threshold) is True)

    def decision(self, op):
        s = self.session
        result = s.request({'op':'plan'}, self.cache, self.ticket)
        grant = False
        if not s.used and self.size() and self.ticket is not None and self.bound is self.ticket:
            d = self.incident
            if (not isinstance(d, Path) or d.drive.upper() != 'C:' or not d.is_absolute()
                    or d.resolve(strict=True) != d or not d.is_dir()):
                return h.stop('location')
            if any(os.path.lexists(d/name) for name in ('headroom.intent','headroom.result')):
                return dict(state='RECONCILE', next='inspect_receipts')
            grant = self.permitted(self.ticket, d, s.threshold)
        if s.used:
            return dict(state='RECONCILE', grant_valid=False, eligible_bytes=0, next='inspect_receipts')
        if not self.size():
            result = h.stop('no_target')
        elif not grant:
            result = h.stop('no_exclusive_grant')
        elif grant and op == 'apply' and result['state'] == 'PLAN':
            result = s.request({'op':'apply'}, self.cache, self.ticket,
                               incident=self.incident, grant=self.permitted)
        # A preliminary grant cannot override a later denial or uncertain result.
        if result.get('reason') in ('no_exclusive_grant', 'uncertain_preconditions') or result['state'] == 'RECONCILE':
            grant = False
        result['grant_valid'] = grant
        result['eligible_bytes'] = self.size() if result['state']=='PLAN' else 0
        result['next'] = ('inspect_receipts' if result['state']=='RECONCILE' or s.used else
                          'search' if not self.size() else 'owner_binding' if not grant else
                          'apply' if result['state']=='PLAN' else 'await_owner_sample')
        if result['state']=='RELEASED':
            result['next'] = 'continue_work'
        return result

    def respond(self, line):
        try:
            if len(line)>256 or not line.endswith(b'\n'):
                raise ValueError()
            cmd = json.loads(line.decode('utf8'), object_pairs_hook=unique)
            if cmd in ({'op':'apply'}, {'op':'plan'}):
                out = self.decision(cmd['op'])
            elif (type(cmd) is dict and set(cmd)=={'op','term'} and cmd['op']=='search'
                  and type(cmd['term']) is str and WORD.fullmatch(cmd['term'])):
                out = self.search(cmd['term'])
            else:
                raise ValueError()
        except Exception:
            out = dict(state='RECONCILE', next='inspect_receipts') if self.session.used else h.stop('invalid_or_unavailable')
        return dict(out, version=h.VERSION, retained_bytes=self.size(),
                    pressure=self.session.state, threshold=self.session.threshold)

    def serve_one(self, reader, writer):
        line = reader.readline(257)
        if not line:
            return False
        # On demand only. Back-to-back plan/apply must use the same fresh sample.
        if self.session.last is None or time.monotonic()-self.session.last >= 10:
            self.session.sample()
        writer.write(json.dumps(self.respond(line),sort_keys=True).encode()+b'\n')
        writer.flush()
        return len(line)<=256 and line.endswith(b'\n')

    def close(self):
        if self.cache is not None:
            self.cache.close()


def run_stdio(threshold, binding=None):
    """Only the host can supply a parked-ticket callback. Acquire no locks on stdin."""
    app = Help(threshold)
    try:
        while app.serve_one(sys.stdin.buffer, sys.stdout.buffer):
            if app.ticket is not None and binding is not None:
                pair = binding(app)
                if pair is not None:
                    app.bind(*pair)
                    binding = None
    finally:
        app.close()


if __name__ == '__main__':
    if sys.argv[1:] != ['stdio']:
        raise SystemExit('usage: topics.py stdio')
    run_stdio(90)  # unbound diagnostic only
