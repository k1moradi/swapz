#!/usr/bin/env python3
"""Validate the offline measurement rows and retain per-cohort/policy summaries.

This does not promote RAM allocation counts to physical-media evidence.
Timing percentiles use nearest rank; zero pages have no decode timing sample.
"""
import collections
import hashlib
import json
import math
import sys
from pathlib import Path

FIELDS = ('cohort window count cap cursor policy selected N compressed raw zero M '
          'tail C write_requests cold_reads scan_reads scan_requests class1 class2 '
          'class4 payload lz4 delta shuf8 planner_ns write_ns overwrite_blocks '
          'overwrite_tail overwrite_C').split()
SUMS = FIELDS[7:25] + FIELDS[27:30]
EXTRA = ('windows bounded_accept raw_fallback strict_raw_saving neutral tail_neutral '
         'attempts encode_p50_ns encode_p95_ns decode_p50_ns decode_p95_ns '
         'encode_cpu_ns decode_cpu_ns planner_p50_ns planner_p95_ns write_p50_ns '
         'write_p95_ns').split()
SCHEMA = ['cohort', 'policy'] + SUMS + EXTRA


def percentile(samples, quantile):
    return sorted(samples)[max(0, math.ceil(quantile * len(samples)) - 1)] if samples else 0


def summarize(path):
    grouped = collections.defaultdict(lambda: {
        'totals': collections.Counter(), 'encode': [], 'decode': [],
        'planner': [], 'write': [], 'scores': collections.Counter()})
    identities, cases = [], {}
    guarded = 0
    with path.open() as source:
        header = next(source).rstrip().split(',')
        assert header[:len(FIELDS)] == FIELDS
        for line in source:
            values = line.rstrip().split(',')
            row = dict(zip(FIELDS, map(int, values[:len(FIELDS)])))
            pages = [list(map(int, item.split(':'))) for item in values[len(FIELDS):]]
            assert len(pages) == row['count']
            assert row['M'] == row['class1'] + 2 * row['class2'] + 4 * row['class4']
            assert row['C'] == row['M'] + row['tail']
            assert row['N'] == row['raw'] + row['compressed']
            assert row['N'] + row['zero'] == row['count'] and row['M'] <= row['N']
            group = grouped[row['cohort'], row['policy']]
            total = group['totals']
            total.update({key: row[key] for key in SUMS})
            total['windows'] += 1
            total['strict_raw_saving'] += row['M'] < row['N'] and row['C'] < row['N']
            total['neutral'] += row['N'] > 0 and row['M'] == row['N']
            total['tail_neutral'] += row['M'] < row['N'] and row['C'] >= row['N']
            total['bounded_accept'] += row['policy'] == 4 and row['selected'] == 1
            total['raw_fallback'] += row['policy'] == 4 and row['selected'] == 3
            group['planner'].append(row['planner_ns'])
            group['write'].append(row['write_ns'])
            for length, score, attempts, encode, decode in pages:
                assert attempts <= 3
                group['encode'].append(encode)
                total['attempts'] += attempts
                if length:
                    group['decode'].append(decode)
                    guarded += 2 + (row['count'] > 1)
                if row['policy'] == 0:
                    group['scores'][str(score // 8 * 8)] += 1
            identity = tuple(row[key] for key in FIELDS if key not in ('planner_ns', 'write_ns'))
            identities.append(identity + tuple(tuple(page[:3]) for page in pages))
            key = tuple(row[key] for key in ('cohort', 'window', 'count', 'cap', 'cursor'))
            assert row['policy'] not in cases.setdefault(key, {})
            cases[key][row['policy']] = row
    shared_word = []
    for key, rows in cases.items():
        assert len(rows) == 5
        baseline, candidate, oracle, raw, selected = (rows[p] for p in range(5))
        assert all(r['N'] == raw['N'] for r in rows.values())
        assert raw['M'] == raw['C'] == raw['N']
        assert selected['C'] <= baseline['C']
        assert selected['M'] == rows[selected['selected']]['M']
        assert selected['C'] == rows[selected['selected']]['C']
        if selected['compressed']:
            assert selected['M'] < raw['M'] and selected['C'] < raw['C']
            assert selected['M'] - selected['raw'] < selected['compressed']
        if selected['selected'] == 1:
            assert candidate['M'] < baseline['M'] and candidate['C'] < baseline['C']
        if key[0] == 1 and key[2:] == (4, 3, 0):
            shared_word.append([r['M'] for r in (baseline, candidate, oracle, raw, selected)])
    assert len(cases) == 1120
    assert grouped[1, 4]['totals']['bounded_accept'] > 0
    assert grouped[7, 0]['totals']['tail_neutral'] > 0
    assert grouped[7, 4]['totals']['tail_neutral'] == 0
    assert not grouped[0, 4]['totals']['bounded_accept'] and not grouped[2, 4]['totals']['bounded_accept']
    summaries, score_bins = [], {}
    for (cohort, policy), group in sorted(grouped.items()):
        totals = group['totals']
        for kind in ('encode', 'decode', 'planner', 'write'):
            totals[kind + '_p50_ns'] = percentile(group[kind], .5)
            totals[kind + '_p95_ns'] = percentile(group[kind], .95)
            totals[kind + '_cpu_ns'] = sum(group[kind])
        summaries.append([cohort, policy] + [totals[key] for key in SUMS + EXTRA])
        if policy == 0:
            score_bins[str(cohort)] = dict(group['scores'])
    return ({'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
             'bytes': path.stat().st_size, 'cases': len(cases), 'placement_runs': len(identities),
             'guarded_nonzero_reads': guarded, 'rows': summaries, 'score_bins': score_bins,
             'shared_word_cap3_cursor0_width4_M': [sum(col) for col in zip(*shared_word)]}, identities)


def main():
    trials = []
    reference = None
    for argument in sys.argv[1:]:
        path = Path(argument)
        result, identities = summarize(path)
        if reference is None:
            reference = identities
        result['identical_non_timing_to_primary'] = identities == reference
        if path.name != 'round144.csv':
            assert result['identical_non_timing_to_primary'], path
        trials.append(result)
    assert trials
    print(json.dumps({'round': 145, 'agent': 6, 'status': 'OFFLINE_PASS_PRODUCTION_BLOCKED',
                      'source': '9402f9cf359bc52d85caf10be183abadb5bf148b',
                      'tree': '8d47f22566686f83de186d39dca83cdcacd7a709',
                      'seed': '0x145a6006',
                      'corpus_sha256': '1db9afe5b6b4705446283a1d2a0ee923cb41cf9bdc37fe594bcbccb9cae250fe',
                      'round144_corpus_sha256': 'eee0b0819dd6ee6162d908f11d8bc4a9ff193a77d0e4108b1d72c4cff399c6bf',
                      'cohorts': ['shared_random', 'shared_words', 'independent_random', 'mixed',
                                  'zero_repetitive', 'delta_stride', 'sparse', 'tail_adversary'],
                      'policies': ['default', 'bounded_candidate', 'per_page_oracle', 'raw', 'bounded_selected'],
                      'summary_schema': SCHEMA, 'trials': trials,
                      'codec_scratch_bytes': 41056, 'fixture_record_bytes': 328960,
                      'watchdog_seconds': 90, 'auth': 0, 'phase_a': 'BLOCKED',
                      'observation': 'UNKNOWN', 'persistence': 'UNPROVEN', 'routing': 'ORDINARY',
                      'production_experiments': 'OFF', 'native_physical': 'NO_GO'}, separators=(',', ':')))


if __name__ == '__main__':
    main()
