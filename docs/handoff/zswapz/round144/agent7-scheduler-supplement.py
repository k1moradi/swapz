#!/usr/bin/env python3
"""Rootless matched-input discrete-event scheduler; no kernel or device access.

All timings, codec classes, resource charges and placement geometry are synthetic.
The upstream queue represents native MM's explicitly authorized offer order,
not an additional swapz victim queue. No production policy is implied.
"""
from collections import Counter, deque
from dataclasses import dataclass
import hashlib
import json
import random

GROUPS = 5
SLOTS = 5                       # 1 read + 1 GC + 1 ordinary + 2 optional
WRITE_SLOTS = 3
OPTIONAL_SLOTS = 2
SEGMENT = 16                    # synthetic only; not swapz production geometry
CAPACITY = 4096
GC_RESERVE = 32
WATCHDOG_TICKS = 6              # model ticks, unrelated to real 90s watchdog


@dataclass(frozen=True)
class Offer:
    identity: int
    tick: int
    group: int
    origin: str
    kind: str
    blocks: int
    eligible: bool
    allowed: bool
    cold: bool
    release_known: bool


def corpus(seed):
    rng = random.Random(seed)
    result = []
    for tick in range(120):
        for origin in ('new', 'stored'):
            if (origin == 'new' and tick % 3) or (origin == 'stored' and tick % 2):
                continue
            group = (tick // (3 if origin == 'new' else 2)) % GROUPS
            identity = len(result) + 1
            kind = 'shmem' if identity % 2 else 'anon'
            result.append(Offer(identity, tick, group, origin, kind,
                                rng.choice((1, 2, 2, 4)), identity % 19 != 0,
                                identity % 23 != 0,
                                group != 0 and not (group == 1 and 30 <= tick < 60),
                                identity % 13 != 0))
    return result


def placement(cursor, blocks):
    """Synthetic class-aligned allocation; no actual allocator qualification."""
    alignment = (-cursor) % blocks
    start = cursor + alignment
    tail = 0
    if start % SEGMENT + blocks > SEGMENT:
        tail = SEGMENT - start % SEGMENT
        start += tail
    return blocks, alignment + tail, start + blocks


def run(offers, typed, permanent=False):
    arrivals = {}
    for offer in offers:
        arrivals.setdefault(offer.tick, []).append(offer)
    native = [deque() for _ in range(GROUPS)]
    reads, gc = deque(), deque()
    active = []
    state, success = {}, {}
    counts, peaks, denied = Counter(), Counter(), Counter()
    per_group = [Counter() for _ in range(GROUPS)]
    read_latency, write_wait = [], []
    cursor, rr, stop_optional, injected = 0, 0, False, False
    trace = []

    def charge(blocks, holes, end):
        nonlocal cursor
        assert end == cursor + blocks + holes and end <= CAPACITY
        cursor = end

    def claim(offer):
        if state.get(offer.identity) != 'source':
            return False
        state[offer.identity] = 'issued'
        return True

    def can_write():
        return len(active) < SLOTS and sum(a['type'] == 'write' for a in active) < WRITE_SLOTS

    def check():
        optional = [a for a in active if a.get('lane') == 'typed']
        writes = [a for a in active if a['type'] == 'write']
        assert len(active) <= SLOTS and len(writes) <= WRITE_SLOTS
        assert len(optional) <= OPTIONAL_SLOTS and len({a['offer'].group for a in optional}) == len(optional)
        assert len({a['offer'].identity for a in writes}) == len(writes)
        assert all(state[a['offer'].identity] in ('issued', 'quarantined') for a in writes)
        assert sum(a['type'] == 'gc' for a in active) <= 1
        assert sum(a['type'] == 'read' for a in active) <= 1
        assert len(reads) <= 32 and sum(map(len, native)) <= 32 and len(gc) <= 8
        peaks['active_total'] = max(peaks['active_total'], len(active))
        peaks['active_write'] = max(peaks['active_write'], len(writes))
        peaks['optional'] = max(peaks['optional'], len(optional))
        peaks['native_pending'] = max(peaks['native_pending'], sum(map(len, native)))
        peaks['read_pending'] = max(peaks['read_pending'], len(reads))
        peaks['gc_pending'] = max(peaks['gc_pending'], len(gc))
        for key, unit in (('staging_bytes', 16384), ('workspace_bytes', 8192),
                          ('pin_capacity_bytes', 16384), ('incremental_ram_bytes', 25600)):
            peaks[key] = max(peaks[key], len(optional) * unit)

    for tick in range(300):
        # Completion/timeout processing: uncertain lower writes retain their slot,
        # source and all resources. No synthetic refund or ordinary retry.
        for a in active[:]:
            if a['type'] == 'write' and a['uncertain']:
                if tick == a['due']:
                    state[a['offer'].identity] = 'quarantined'
                    stop_optional = True
                    counts['quarantined'] += 1
                    trace.append(['quarantine', tick, a['offer'].identity])
                continue
            if a['due'] != tick:
                continue
            active.remove(a)
            if a['type'] == 'read':
                read_latency.append(tick - a['born'])
                counts['read_completed'] += 1
            elif a['type'] == 'gc':
                counts['gc_completed'] += 1
                counts['gc_lower_blocks'] += a['blocks']
                counts['gc_holes'] += a['holes']
            else:
                offer, lane = a['offer'], a['lane']
                assert state[offer.identity] == 'issued'
                if a['fail']:
                    state[offer.identity] = 'source'
                    counts['definitive_abort'] += 1
                    counts['abandoned_blocks'] += a['blocks']
                    counts['abandoned_holes'] += a['holes']
                    native[offer.group].appendleft((offer, True))
                    trace.append(['abort', tick, offer.identity, lane])
                else:
                    assert offer.identity not in success
                    state[offer.identity] = 'committed'
                    success[offer.identity] = (a['blocks'], a['holes'])
                    counts['committed'] += 1
                    per_group[offer.group]['all_committed'] += 1
                    counts[lane + '_committed'] += 1
                    counts['committed_blocks'] += a['blocks']
                    counts['committed_holes'] += a['holes']
                    if lane == 'typed':
                        per_group[offer.group]['typed_committed'] += 1
                    trace.append(['commit', tick, offer.identity, lane, a['blocks'], a['holes']])
        for offer in arrivals.get(tick, ()):
            if not offer.eligible or not offer.allowed:
                denied['native_ineligible_or_writeback_denied'] += 1
            elif offer.origin == 'stored' and not offer.cold:
                denied['native_hot_not_offered'] += 1
            else:
                assert offer.identity not in state
                state[offer.identity] = 'source'
                native[offer.group].append((offer, False))
                if offer.origin == 'stored':
                    per_group[offer.group]['native_offers'] += 1
        if tick < 120:
            for _ in range(3 if 65 <= tick < 72 else int(tick % 5 == 0)):
                reads.append(tick)
            if tick in (40, 41, 42, 43, 75):
                gc.append(tick)
        check()
        # Shared issue bandwidth: at most two lower operations per tick.
        # Reads first; GC uses its reserved slot, then native writes. Neither
        # reserved read nor GC capacity is occupied by optional work.
        for _ in range(2):
            if len(active) == SLOTS:
                break
            if reads and not any(a['type'] == 'read' for a in active):
                active.append({'type': 'read', 'born': reads.popleft(), 'due': tick + 2})
                continue
            if gc and not any(a['type'] == 'gc' for a in active):
                gc.popleft()
                blocks, holes, end = placement(cursor, 2)
                charge(blocks, holes, end)
                active.append({'type': 'gc', 'due': tick + 4, 'blocks': blocks, 'holes': holes})
                continue
            if not can_write():
                break
            group = next(((rr + offset) % GROUPS for offset in range(GROUPS)
                          if native[(rr + offset) % GROUPS]), None)
            if group is None:
                break
            rr = (group + 1) % GROUPS
            offer, retry = native[group].popleft()
            assert state[offer.identity] == 'source'
            optional = [a for a in active if a.get('lane') == 'typed']
            raw_blocks, raw_holes, raw_end = 4, 0, cursor + 4
            blocks, holes, end = placement(cursor, offer.blocks)
            strict_saving = blocks < raw_blocks and end < raw_end
            want_typed = typed and not retry and offer.origin == 'stored'
            opportunity = (want_typed and not stop_optional and 12 <= tick < 100 and
                           not gc and not any(a['type'] == 'gc' for a in active) and
                           not reads and not any(a['type'] == 'read' for a in active) and
                           offer.release_known and strict_saving and end <= CAPACITY - GC_RESERVE)
            if want_typed:
                per_group[group]['typed_considered'] += 1
            if opportunity:
                per_group[group]['typed_opportunities'] += 1
            fits = (opportunity and len(optional) < OPTIONAL_SLOTS and
                    not any(a['offer'].group == group for a in optional))
            if opportunity and not fits:
                per_group[group]['typed_credit_refused'] += 1
            if fits:
                lane = 'typed'
            else:
                lane = 'retry' if retry else 'ordinary_' + offer.origin
                if want_typed:
                    denied['optional_preflight_fallback'] += 1
                if retry or offer.origin != 'new' or not strict_saving:
                    blocks, holes, end = raw_blocks, raw_holes, raw_end
            assert end <= CAPACITY - GC_RESERVE
            charge(blocks, holes, end)
            assert claim(offer)
            uncertain = permanent and lane == 'typed' and not injected
            injected |= uncertain
            fail = not retry and not uncertain and offer.identity % 17 == 0
            active.append({'type': 'write', 'offer': offer, 'lane': lane,
                           'blocks': blocks, 'holes': holes, 'fail': fail,
                           'uncertain': uncertain,
                           'due': tick + (WATCHDOG_TICKS if uncertain else 4 if fail else 3)})
            if lane == 'typed':
                assert strict_saving and blocks + holes < raw_blocks
                per_group[group]['typed_issued'] += 1
                assert not claim(offer)  # repeat offer cannot reacquire ownership
                counts['duplicate_refused'] += 1
            write_wait.append(tick - offer.tick)
            trace.append(['issue', tick, offer.identity, lane, blocks, holes, fail, uncertain])
        check()
    assert not any(native) and not reads and not gc
    assert all(a['uncertain'] and state[a['offer'].identity] == 'quarantined' for a in active)
    assert len(active) == int(permanent and typed)
    assert counts['quarantined'] == len(active)
    assert counts['committed'] + len(active) == len(state)
    assert counts['gc_completed'] == 5
    assert all(p['all_committed'] > 0 for p in per_group)
    outstanding = sum(a['blocks'] + a['holes'] for a in active)
    assert cursor == (counts['committed_blocks'] + counts['committed_holes'] +
                      counts['abandoned_blocks'] + counts['abandoned_holes'] +
                      counts['gc_lower_blocks'] + counts['gc_holes'] + outstanding)
    completed_ids = sorted(success)
    baseline = 4 * len(completed_ids)
    def latency(values):
        ordered = sorted(values)
        return {'count': len(values), 'p95': ordered[(95 * len(values) + 99) // 100 - 1], 'max': max(values)}
    cold = [p['typed_committed'] for p in per_group[1:]]
    return {'typed': typed, 'permanent_uncertainty': permanent, 'counts': dict(counts),
            'denied': dict(denied), 'peaks': dict(peaks), 'per_group': list(map(dict, per_group)),
            'cold_jain': sum(cold)**2 / (len(cold) * sum(x*x for x in cold)) if any(cold) else None,
            'read_latency_ticks': latency(read_latency), 'write_wait_ticks': latency(write_wait),
            'completed_ids': completed_ids, 'raw_baseline_blocks': baseline,
            'allocator_cursor_blocks': cursor, 'retained_uncertain_blocks': outstanding,
            'conservative_model_net_blocks': baseline - cursor,
            'trace': trace}


def main():
    results = []
    for seed in (144007, 137, 79780):
        offers = corpus(seed)
        encoded = json.dumps([vars(o) for o in offers], sort_keys=True).encode()
        ordinary, typed, uncertain = (run(offers, False), run(offers, True), run(offers, True, True))
        assert ordinary['completed_ids'] == typed['completed_ids']
        assert ordinary['counts']['read_completed'] == typed['counts']['read_completed'] == uncertain['counts']['read_completed']
        assert len(uncertain['completed_ids']) + 1 == len(ordinary['completed_ids'])
        assert typed['counts']['typed_committed'] > 0
        assert uncertain['retained_uncertain_blocks'] > 0
        results.append({'seed': seed, 'corpus_sha256': hashlib.sha256(encoded).hexdigest(),
                        'runs': [ordinary, typed, uncertain]})
    print(json.dumps({'model_only': True, 'results': results}, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
