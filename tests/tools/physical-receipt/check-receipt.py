#!/usr/bin/env python3
"""Offline consistency checker. No admission authority; never opens devices."""
import hashlib
import json
import os
import re
import stat
import sys

BLOCK = 4096
LIMIT = 64 * 1024 * 1024
STATES = ('free', 'live', 'reserved', 'holes', 'abandoned', 'gc')


class Refusal(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Refusal(reason)


def number(value):
    need(type(value) is int and 0 <= value < 2**63, 'NUMERIC_TYPE_RANGE')
    return value


def digest(value):
    need(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
         and value != '0'*64, 'IDENTITY_MISSING')
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def page(value):
    need(isinstance(value, str) and len(value) == BLOCK*2
         and re.fullmatch('[0-9a-f]+', value), 'BYTE_ORACLE_SIZE_ENCODING')
    return bytes.fromhex(value)


def snapshot(rows, capacity):
    counts = dict.fromkeys(STATES, 0)
    cursor = 1  # block zero is never allocatable
    live = []
    for start, length, state in rows:
        need(number(start) == cursor and number(length) > 0 and state in counts,
             'ACCOUNTING_GAP_OVERLAP_OR_STATE')
        cursor += length
        need(cursor <= capacity + 1, 'ACCOUNTING_CAPACITY')
        counts[state] += length
        if state == 'live':
            if live and live[-1][1] == start:
                live[-1][1] = cursor
            else:
                live.append([start, cursor])
    need(cursor == capacity + 1, 'ACCOUNTING_INCOMPLETE')
    return counts, live


def arm(row, capacity, expected, raw):
    need(row['lost_events'] == 0 and type(row['lost_events']) is int,
         'TRACE_LOST')
    samples = row['samples']
    need(len(samples) >= 2 and number(row['transition_count']) == len(samples)-1,
         'TRACE_INCOMPLETE')
    peak = 0
    for index, sample in enumerate(samples):
        need(number(sample['sequence']) == index, 'TRACE_SEQUENCE')
        counts, live = snapshot(sample['ranges'], capacity)
        peak = max(peak, capacity-counts['free'])
        if index == 0:
            need(counts['free'] == capacity, 'RESET_NOT_EMPTY')
    need(counts['reserved'] == counts['gc'] == 0, 'UNSETTLED_RESERVATION')
    pages = set()
    events = set()
    placements = []
    for extent in row['extents']:
        start, blocks = number(extent['start']), number(extent['blocks'])
        write, commit = number(extent['write_seq']), number(extent['commit_seq'])
        need(blocks in (1, 2, 4) and 1 <= start <= capacity-blocks+1,
             'EXTENT_CLASS_OR_RANGE')
        need(0 < write < commit and write not in events and commit not in events,
             'WRITE_COMMIT_ORDER')
        events.update((write, commit))
        members = extent['pages']
        need(bool(members), 'EMPTY_EXTENT')
        if raw:
            need(blocks == len(members) == 1, 'RAW_NOT_SINGLETON')
        encoded = 0
        for member in members:
            key = member['id']
            need(key in expected and key not in pages, 'PAGE_MISSING_OR_DUPLICATE')
            pages.add(key)
            length = number(member['length'])
            need(0 < length <= BLOCK and (not raw or length == BLOCK), 'PAYLOAD_LENGTH')
            encoded += length
            generation = number(member['generation'])
            read = number(member['read_seq'])
            need(generation > 0 and number(member['read_generation']) == generation
                 and read > commit and read not in events, 'READ_GENERATION_ORDER')
            events.add(read)
            need(page(member['recovered']) == expected[key], 'BYTE_ORACLE_MISMATCH')
        need(encoded <= blocks*BLOCK, 'EXTENT_PAYLOAD_OVERFLOW')
        placements.append((start, start+blocks))
    need(pages == set(expected), 'WORKLOAD_UNMATCHED')
    merged = []
    for start, end in sorted(placements):
        need(not merged or merged[-1][1] <= start, 'EXTENT_OVERLAP')
        if merged and merged[-1][1] == start:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    need(merged == live, 'LIVE_EXTENT_CENSUS_MISMATCH')
    metrics = {key: number(row[key]) for key in ('gc_blocks_written', 'reused_blocks',
               'lower_read_bytes', 'lower_write_bytes', 'lower_read_requests',
               'lower_write_requests', 'peak_ram_bytes')}
    need(metrics['lower_write_bytes'] >= (counts['live']+metrics['gc_blocks_written'])*BLOCK
         and metrics['lower_write_requests'] > 0, 'LOWER_WRITE_CENSUS')
    return dict(counts, **metrics, settled_unavailable=capacity-counts['free'],
                peak_unavailable=peak, byte_oracle_errors=0)


def check(doc, expected_identity, fixture=False):
    need(doc['scope'] == ('FIXTURE' if fixture else 'PHYSICAL_CAPTURE'), 'NOT_PHYSICAL_CAPTURE')
    identity = doc['identity']
    for key in ('source_manifest', 'boot', 'kernel', 'module', 'config', 'target', 'workload'):
        digest(identity[key])
    for mode in ('raw', 'packed'):
        for key in ('run', 'mapper', 'table', 'area'):
            digest(identity[mode][key])
    need(identity['raw']['run'] != identity['packed']['run'], 'RUN_ALIAS')
    need(sha(canonical(identity)) == digest(expected_identity), 'IDENTITY_MISMATCH')
    need(doc['loaded'] == 'OBSERVED' and doc['physical'] == 'OBSERVED', 'NATIVE_PHYSICAL_NOT_OBSERVED')
    capacity = number(doc['data_blocks'])
    need(capacity > 0 and doc['block_bytes'] == BLOCK, 'GEOMETRY')
    expected = {key: page(value) for key, value in doc['expected_pages'].items()}
    need(bool(expected) and sha(canonical(doc['expected_pages'])) == identity['workload'], 'WORKLOAD_IDENTITY')
    header = page(doc['header_before'])
    need(header[-10:] == b'SWAPSPACE2', 'HEADER_MAGIC')
    results = {}
    for mode in ('raw', 'packed'):
        row = doc[mode]
        need(row['header_before'] == doc['header_before'] and page(row['header_after']) == header
             and page(row['header_after_rollback']) == header, 'HEADER_CHANGED')
        need(row['rollback'] == ['drained', 'refs_zero', 'mapper_removed', 'ordinary_policy_restored'],
             'ROLLBACK_UNPROVEN')
        results[mode] = arm(row, capacity, expected, mode == 'raw')
    raw, packed = results['raw'], results['packed']
    delta = {key: raw[key]-packed[key] for key in ('live', 'settled_unavailable', 'peak_unavailable')}
    return dict(results, savings_blocks=delta, net_benefit=all(v > 0 for v in delta.values()),
                admission='NO_GO', scope='FIXTURE_ONLY' if fixture else 'CONSISTENCY_ONLY')


def pairs(items):
    result = {}
    for key, value in items:
        need(key not in result, 'DUPLICATE_JSON_KEY')
        result[key] = value
    return result


def main():
    need(len(sys.argv) == 3, 'USAGE: receipt-sha256 identity-sha256 < receipt.json')
    info = os.fstat(sys.stdin.fileno())
    need(stat.S_ISREG(info.st_mode) and info.st_size <= LIMIT, 'REGULAR_BOUNDED_INPUT_REQUIRED')
    data = sys.stdin.buffer.read(LIMIT+1)
    need(len(data) <= LIMIT and sha(data) == digest(sys.argv[1]), 'RECEIPT_HASH_MISMATCH')
    doc = json.loads(data, object_pairs_hook=pairs)
    print(json.dumps(check(doc, sys.argv[2]), sort_keys=True))
    return 2  # a consistent file is not independent authentication or authorization


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError, OverflowError) as error:
        # Never echo arbitrary input, raw bytes or host paths.
        reason = str(error) if isinstance(error, Refusal) else 'MALFORMED_OR_UNAVAILABLE'
        print('BLOCKED', reason[:120], file=sys.stderr)
        sys.exit(1)
