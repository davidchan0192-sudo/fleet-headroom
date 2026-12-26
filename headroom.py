# SPDX-License-Identifier: MIT
"""Fleet Headroom. In-process Windows cache relief, no process targeting."""
import ctypes as c
import json
import mmap
import os
from pathlib import Path
import sys
import threading
import time

VERSION = "1.1.0"
MiB = 1048576
D, U = c.c_uint32, c.c_size_t


class Perf(c.Structure):
    _fields_ = [('cb', D)] + [(n, U) for n in
        'commit limit peak total available cache kernel paged nonpaged page'.split()] + [
        ('handles', D), ('processes', D), ('threads', D)]


class Own(c.Structure):
    _fields_ = [('cb', D), ('faults', D)] + [(n, U) for n in
        'peak_ws ws peak_paged paged peak_nonpaged nonpaged pagefile peak_file private'.split()]


def measure():
    if sys.platform != 'win32' or c.sizeof(U) != 8:
        raise OSError('requires 64-bit Windows')
    k = c.WinDLL('kernel32')
    p, own = Perf(), Own()
    if not k.K32GetPerformanceInfo(c.byref(p), c.sizeof(p)) or not p.page:
        raise OSError('measurement unavailable')
    ok = k.K32GetProcessMemoryInfo(c.c_void_p(-1), c.byref(own), c.sizeof(own))
    return dict(available=p.available*p.page, total=p.total*p.page,
                commit=p.commit*p.page, limit=p.limit*p.page,
                self_private=own.private if ok else None, self_faults=own.faults if ok else None)


def valid(s):
    return (type(s) is dict and all(type(s.get(k)) is int for k in ('total','available','commit','limit'))
            and 0 < s['available'] <= s['total'] and 0 < s['commit'] <= s['limit'])


def stop(reason):
    return dict(state='NO_SAFE_ACTION', reason=reason)


def once(path, record):
    raw = json.dumps(record, sort_keys=True).encode('ascii')
    with path.open('xb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    if path.read_bytes() != raw:
        raise OSError('record mismatch')


class Cache:
    """Worker owns the only mapping. Readers get independent copies, never pointers."""
    def __init__(self, data, *, rebuildable=False):
        if rebuildable is not True or type(data) is not bytes or not 1 <= len(data) <= 64*MiB:
            raise ValueError('explicit rebuildable bytes required')
        self.lock = threading.Lock()
        self._mapping = mmap.mmap(-1, len(data))
        self._mapping[:] = data
        self.pid = os.getpid()
        self.ticket = None

    def read(self):
        with self.lock:
            self.ticket = None
            return None if self._mapping.closed else self._mapping[:]

    def park(self):
        with self.lock:
            if self._mapping.closed:
                return None
            self.ticket = object()
            return self.ticket

    def close(self):
        with self.lock:
            self.ticket = None
            self._mapping.close()


class Session:
    """One per existing controller generation. No scheduler or action on sample."""
    def __init__(self, used_percent):
        if type(used_percent) is not int or not 3 <= used_percent <= 99:
            raise ValueError('trusted RAM threshold required')
        self.threshold = used_percent
        self.lock = threading.Lock()
        self.last = self.total = self.start = self.cool = None
        self.hot = self.low = 0
        self.used = self.latched = False
        self.state = 'UNKNOWN'

    def sample(self):
        with self.lock:
            try:
                s = measure()
            except (OSError, AttributeError):
                s = None
            self.state = self._tick(time.monotonic(), s)
            return dict(pressure=self.state, sample=s)

    def _tick(self, now, s):
        if not valid(s):
            self.last = None
            self.hot = self.low = 0
            self.cool = None
            return 'UNKNOWN'
        if self.last is None or not 10 <= now-self.last <= 25 or s['total'] != self.total:
            self.hot = self.low = 0
            self.cool = None
        self.last, self.total = now, s['total']
        free = s['available']*100
        if free <= (100-self.threshold)*self.total:
            self.low, self.cool = 0, None
            if not self.hot:
                self.start = now
            self.hot += 1
            if self.hot >= 3 and now-self.start >= 30:
                self.latched = True
                return 'SUSTAINED'
            return 'TRANSIENT'
        self.hot = 0
        if not self.latched:
            return 'HEALTHY'
        if free < (102-self.threshold)*self.total:
            self.low, self.cool = 0, None
            return 'HYSTERESIS'
        self.low += 1
        if self.low == 3:
            self.cool = now
        if self.cool is not None and now-self.cool >= 60:
            self.latched = self.used = False
            self.low, self.cool = 0, None
            return 'RECOVERED'
        return 'COOLDOWN'

    def _fresh(self, s):
        return (valid(s) and s['total']==self.total and 0 <= time.monotonic()-self.last <= 5
                and s['available']*100 <= (100-self.threshold)*self.total)

    def request(self, command, cache=None, ticket=None, *, incident=None, grant=None):
        """Only command comes from AI. All capabilities must come from trusted worker."""
        if type(command) is not dict or command not in ({'op':'plan'}, {'op':'apply'}):
            return stop('unsupported')
        if type(cache) is not Cache or cache.pid != os.getpid():
            return stop('unknown_or_protected')
        if not self.lock.acquire(False):
            return stop('busy')
        try:
            if not cache.lock.acquire(False):
                return stop('busy')
            try:
                if ticket is None or ticket is not cache.ticket or cache._mapping.closed:
                    return stop('active_or_stale')
                if self.used:
                    return stop('episode_decided')
                if self.state != 'SUSTAINED' or not self._fresh(measure()):
                    return stop('no_sustained_pressure')
                amount = len(cache._mapping)
                if command['op']=='plan':
                    return dict(state='PLAN', cache_bytes=amount, requires='exclusive grant')
                if not isinstance(incident, Path) or not callable(grant):
                    return stop('no_rights')
                if (incident.drive.upper()!='C:' or not incident.is_absolute()
                        or incident.resolve(strict=True)!=incident or not incident.is_dir()):
                    return stop('location')
                intent, result = incident/'headroom.intent', incident/'headroom.result'
                if intent.exists() or result.exists():
                    return dict(state='RECONCILE', reason='prior_record')
                if grant(ticket, incident, self.threshold) is not True:
                    return stop('no_exclusive_grant')
                self.used = True
                try:
                    record = dict(version=VERSION, cache_bytes=amount, threshold=self.threshold,
                                  at_ns=time.time_ns())
                    once(intent, record)
                    if grant(ticket, incident, self.threshold) is not True:
                        return dict(state='RECONCILE', reason='lost_grant')
                    before = measure()
                    if not self._fresh(before):
                        return dict(state='RECONCILE', reason='pressure_changed')
                    started = time.perf_counter_ns()
                    cache._mapping.close()
                    cache.ticket = None
                    cost = time.perf_counter_ns()-started
                    after = measure()
                    if not cache._mapping.closed or not valid(after):
                        raise OSError('unverified')
                    record.update(state='RELEASED', before=before, after=after, unmap_ns=cost,
                                  available_delta=after['available']-before['available'],
                                  commit_delta=after['commit']-before['commit'], net_attribution='unknown')
                    once(result, record)
                    return record
                except Exception:
                    return dict(state='RECONCILE', reason='intent_or_result_uncertain')
            finally:
                cache.lock.release()
        except Exception:
            return stop('uncertain_preconditions')
        finally:
            self.lock.release()


def main():
    args = sys.argv[1:]
    if args == ['status']:
        try:
            s = measure()
            out = dict(state='OBSERVED', sample=s) if valid(s) else stop('unknown_sample')
        except (OSError, AttributeError):
            out = stop('unknown_sample')
    elif args in (['plan'], ['apply']):
        out = stop('requires_owned_worker')
    else:
        out = stop('usage: status | plan | apply')
    print(json.dumps(dict(version=VERSION, **out), sort_keys=True))


if __name__ == '__main__':
    main()

