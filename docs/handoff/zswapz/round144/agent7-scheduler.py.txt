#!/usr/bin/env python3
"""Standalone deterministic discrete-event oracle, never accesses swap or devices.
All limits, latencies and allocation geometries are hypothetical, not kernel defaults.
"""
import collections
import json
import random
import sys

SEED = 144007
GROUPS = 5
# Each job is an externally MM-selected cohort of four distinct 4 KiB slots.
# M and tail are fixture-provided allocator outcomes, NOT compressed byte estimates.
# Pending ordinary requests stay with the simulated caller; no optional wait queue.

def run(typed):
    rng = random.Random(SEED)
    counts = collections.Counter()
    per_group = [collections.Counter() for _ in range(GROUPS)]
    jobs = []
    reads = collections.deque()
    ordinary = collections.deque()
    active = []
    state = {}
    read_delays = []
    ordinary_delays = []
    peak = collections.Counter()
    cursor = 0
    pressure_active = False
    raw_events = []

    def submit(job, lane, tick):
        identity, group, kind, n, m, tail, born = job
        if state.get(identity) != 'source':
            counts['duplicate_or_stale_refused'] += 1
            return False
        assert len(active) < 4
        # Optional jobs can only enter at most two of four shared write slots.
        # One optional cohort per memcg, ordinary never depends on optional capacity.
        if lane == 'typed':
            assert sum(x[1] == lane for x in active) < 2
            assert not any(x[1] == lane and x[0][1] == group for x in active)
            assert m < n and m + tail < n
        else:
            ordinary_delays.append(tick - born)
        state[identity] = 'issued'
        fail = identity % 17 == 0 and lane != 'retry'
        # Failure is only resolved after a later definitive abort, no refund at timeout.
        active.append((job, lane, tick + 2 + (2 if fail else 0), fail))
        counts[lane + '_issued'] += 1
        if lane == 'typed':
            per_group[group]['typed_issued'] += 1
            counts['typed_' + kind] += 1
        raw_events.append(['issue', tick, identity, group, lane, fail])
        return True

    for tick in range(240):
        # Completion processing precedes new admission. Delayed abort stands for
        # unresolved lower debt; source remains authoritative until commit.
        for item in active[:]:
            job, lane, due, fail = item
            if due != tick:
                continue
            active.remove(item)
            identity, group, kind, n, m, tail, born = job
            assert state[identity] == 'issued'
            if fail:
                counts['definitive_aborts'] += 1
                counts['abandoned_write_blocks'] += m if lane == 'typed' else n
                state[identity] = 'source'
                # Native caller retry is a separate ordinary attempt after proof.
                ordinary.append((job, 'retry'))
                raw_events.append(['abort', tick, identity, lane])
                continue
            state[identity] = 'committed'
            # Counterfactual ordinary codec gate, not current production behavior.
            # For old writeback fallback use raw baseline conservatively.
            compressed = lane == 'typed' or (lane == 'new' and m < n and m + tail < n)
            blocks, holes = (m, tail) if compressed else (n, 0)
            counts['raw_baseline_blocks'] += n
            counts['committed_extent_blocks'] += blocks
            counts['tail_blocks'] += holes
            counts['successful_lower_write_blocks'] += blocks
            counts[lane + '_completed'] += 1
            if lane == 'typed':
                per_group[group]['typed_completed'] += 1
            raw_events.append(['commit', tick, identity, lane, n, blocks, holes])

        if tick < 160:
            # Explicit pressure ramp, full/rejection phase, refault storm, GC and read bursts.
            pressure = min(1000, tick * 40) if tick < 120 else 300
            pressure_active = pressure > 400 if pressure_active else pressure >= 650
            gc = 80 <= tick < 95
            storm = 48 <= tick < 68
            read_count = 3 if 100 <= tick < 112 else int(tick % 7 == 0)
            for _ in range(read_count):
                reads.append(tick)
            # Native zswap rejects a new cohort; if writeback prohibited it is not sent.
            if tick % 3 == 0:
                if tick % 15 == 0:
                    counts['new_writeback_prohibited'] += 1
                else:
                    identity = 10000 + tick
                    job = (identity, tick % GROUPS, 'anon', 4, rng.choice((1, 2, 4)), rng.randrange(2), tick)
                    state[identity] = 'source'
                    ordinary.append((job, 'new'))
            # A native MM event offers up to one cohort per group. Rotating the
            # starting group represents native fair selection, not swapz scanning.
            candidates = []
            for offset in range(GROUPS):
                group = (cursor + offset) % GROUPS
                identity = tick * GROUPS + group
                kind = 'shmem' if (tick + group) % 2 else 'anon'
                m = rng.choice((1, 2, 2, 4))
                tail = rng.randrange(2)
                if (tick + group) % 19 == 0:
                    counts['excluded_native'] += 1  # locked/noswap/pinned/unevictable fixture
                    continue
                if group == 0 or storm and group == 1:
                    counts['refault_protected'] += 1
                    continue
                if (tick + group) % 23 == 0:
                    counts['writeback_prohibited'] += 1
                    continue
                if (tick + group) % 11 == 0:
                    counts['second_chance'] += 1
                    continue
                if not pressure_active:
                    counts['pressure_deferred'] += 1
                    continue
                if (tick + group) % 29 == 0:
                    counts['stale_or_read_hot'] += 1
                    continue
                job = (identity, group, kind, 4, m, tail, tick)
                state[identity] = 'source'
                candidates.append(job)
                per_group[group]['eligible_offers'] += 1
            cursor = (cursor + 1) % GROUPS
            # Bounded native admission in original offer order: at most one cold
            # ordinary fallback queued per tick; rest remain in native ownership.
            fallback_sent = False
            for job in candidates:
                identity, group, kind, n, m, tail, born = job
                optional_active = [x for x in active if x[1] == 'typed']
                fits = (typed and not gc and not reads and not ordinary and
                        len(active) < 4 and len(optional_active) < 2 and
                        not any(x[0][1] == group for x in optional_active) and
                        m < n and m + tail < n and identity % 13 != 0)
                if fits:
                    assert submit(job, 'typed', tick)
                    # A duplicate notification must be refused before capacity charge.
                    assert not submit(job, 'typed', tick)
                elif not fallback_sent and len(ordinary) < 4:
                    ordinary.append((job, 'old_ordinary'))
                    fallback_sent = True
                    counts['cold_native_fallback'] += 1
                else:
                    counts['native_deferred'] += 1
                    del state[identity]
        # Reads have separate reserved capacity: 2 reads per tick even if writes full.
        peak['read_queue'] = max(peak['read_queue'], len(reads))
        for _ in range(min(2, len(reads))):
            read_delays.append(tick - reads.popleft() + 1)
        # Ordinary write progress cannot borrow read capacity; optional never queues.
        peak['ordinary_caller_queue'] = max(peak['ordinary_caller_queue'], len(ordinary))
        while ordinary and len(active) < 4:
            job, lane = ordinary.popleft()
            assert submit(job, lane, tick)
        optional_count = sum(x[1] == 'typed' for x in active)
        peak['active_write_cohorts'] = max(peak['active_write_cohorts'], len(active))
        peak['typed_cohorts'] = max(peak['typed_cohorts'], optional_count)
        # Per cohort: staged 16 KiB, workspace 8 KiB, existing source pin 16 KiB.
        # Pin budget is not additional RAM; descriptor overhead is 1 KiB.
        peak['typed_staging_bytes'] = max(peak['typed_staging_bytes'], optional_count * 16384)
        peak['typed_workspace_bytes'] = max(peak['typed_workspace_bytes'], optional_count * 8192)
        peak['typed_pin_bytes'] = max(peak['typed_pin_bytes'], optional_count * 16384)
        peak['typed_incremental_ram_bytes'] = max(peak['typed_incremental_ram_bytes'], optional_count * 25600)
        # Unresolved writes retain all charged resources until definitive outcome.
        unresolved = sum(x[3] for x in active)
        peak['unresolved_write_cohorts'] = max(peak['unresolved_write_cohorts'], unresolved)
        peak['inflight_reserved_blocks'] = max(peak['inflight_reserved_blocks'], sum(x[0][3] for x in active))
        peak['unresolved_reserved_blocks'] = max(peak['unresolved_reserved_blocks'], sum(x[0][3] for x in active if x[3]))
        assert peak['inflight_reserved_blocks'] <= 16
        assert len(active) <= 4 and optional_count <= 2
        assert len(ordinary) <= 8 and len(reads) <= 16
        assert len({x[0][0] for x in active}) == len(active)
    assert not active and not reads and not ordinary
    assert all(s == 'committed' for s in state.values())
    assert not typed or counts['typed_completed'] > 0
    assert counts['duplicate_or_stale_refused'] == counts['typed_issued']
    assert typed or counts['typed_issued'] == 0
    assert per_group[0]['typed_completed'] == 0
    counts['net_model_capacity_blocks_saved'] = counts['raw_baseline_blocks'] - counts['committed_extent_blocks'] - counts['tail_blocks']
    counts['net_after_charging_all_abandoned_write_blocks'] = counts['net_model_capacity_blocks_saved'] - counts['abandoned_write_blocks']
    def latency(samples):
        s = sorted(samples)
        return {'count': len(s), 'max_ticks': max(s), 'p95_ticks': s[(95 * len(s) + 99)//100 - 1]}
    service = [p['typed_completed'] for p in per_group[1:]]
    jain = sum(service)**2 / (len(service)*sum(x*x for x in service)) if any(service) else None
    return {'typed_hypothetical': typed, 'counts': dict(counts), 'per_group': list(map(dict, per_group)),
            'peak': dict(peak), 'read_latency': latency(read_delays), 'ordinary_dispatch_wait': latency(ordinary_delays),
            'typed_completion_jain_cold_groups': jain, 'events': raw_events}

if __name__ == '__main__':
    print(json.dumps({'seed': SEED, 'runs': [run(False), run(True)]}, sort_keys=True, indent=2))
