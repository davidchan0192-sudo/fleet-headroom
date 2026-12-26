# SPDX-License-Identifier: MIT
"""Worker integration example. Only the trusted application supplies the grant and directory."""
import hashlib
import json
from pathlib import Path
import sys
import time
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from headroom import Cache, Session, measure, MiB


class Worker:
    def __init__(self, rebuild, policy):
        self.rebuild = rebuild
        self.cache = Cache(rebuild(), rebuildable=True)
        self.session = Session(policy)
        self.ticket = None

    def work(self):
        # Serialized by the worker's existing event loop.
        self.ticket = None
        data = self.cache.read()
        if data is None:
            self.cache = Cache(self.rebuild(), rebuildable=True)
            data = self.cache.read()
        return hashlib.sha256(data).hexdigest()

    def idle(self):
        self.ticket = self.cache.park()

    def command(self, request, directory=None, grant=None):
        return self.session.request(request, self.cache, self.ticket, incident=directory, grant=grant)


def proof():
    # Manually invoked foreground test. No host pressure is induced or asserted.
    import tempfile
    first = measure()
    if min(first['available'], first['limit']-first['commit']) < 512*MiB:
        return {'state':'TEST_MARGIN_HOLD'}
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        episode = Path(tmp).resolve()
        worker = Worker(lambda: bytes(range(256))*1024, 3)
        try:
            expected = worker.work()
            worker.idle()
            ticket = worker.ticket
            def lab(t, d, threshold):
                return t is ticket and d == episode and threshold == 3
            started = time.monotonic()
            history = [worker.session.sample()]
            for _ in range(2):
                time.sleep(15)
                history.append(worker.session.sample())
            plan = worker.command({'op':'plan'})
            outcome = worker.command({'op':'apply'}, episode, lab)
            miss = worker.cache.read() is None
            begin = time.perf_counter_ns()
            same = worker.work()==expected
            return dict(scope='disposable worker only, artificial 3 percent lab threshold',
                        samples=history, plan=plan, outcome=outcome, miss=miss, rebuilt=same,
                        rebuild_and_hash_ns=time.perf_counter_ns()-begin,
                        elapsed_s=time.monotonic()-started)
        finally:
            worker.cache.close()


if __name__=='__main__' and sys.argv[1:]==['--proof']:
    print(json.dumps(proof(),sort_keys=True))

