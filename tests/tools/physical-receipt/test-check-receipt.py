#!/usr/bin/env python3
"""Synthetic unit mutations ONLY; never a physical evidence receipt."""
import copy
import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location('checker', pathlib.Path(__file__).with_name('check-receipt.py'))
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)


def fixture():
    p = {'a': (b'A'*4096).hex(), 'b': (b'B'*4096).hex()}
    h = (b'\0'*4086+b'SWAPSPACE2').hex()
    ids = {key: c.sha(key.encode()) for key in ('source_manifest','boot','kernel','module','config','target')}
    ids['workload'] = c.sha(c.canonical(p))
    for mode in ('raw','packed'):
        ids[mode] = {key:c.sha((mode+key).encode()) for key in ('run','mapper','table','area')}
    d = dict(scope='FIXTURE', identity=ids, loaded='OBSERVED', physical='OBSERVED',
             data_blocks=8, block_bytes=4096, expected_pages=p, header_before=h)
    for mode in ('raw','packed'):
        raw = mode == 'raw'
        groups = [('a',),('b',)] if raw else [('a','b')]
        extents = []
        for i, keys in enumerate(groups):
            members = [dict(id=k, length=4096 if raw else 2048, generation=1,
                            read_generation=1, read_seq=10+i*2+j, recovered=p[k])
                       for j,k in enumerate(keys)]
            extents.append(dict(start=i+1,blocks=1,write_seq=1+i*2,commit_seq=2+i*2,pages=members))
        n = len(groups)
        d[mode] = dict(lost_events=0,transition_count=2, samples=[
            dict(sequence=0,ranges=[[1,8,'free']]),
            dict(sequence=1,ranges=[[1,n,'reserved'],[n+1,8-n,'free']]),
            dict(sequence=2,ranges=[[1,n,'live'],[n+1,8-n,'free']])],
            extents=extents, gc_blocks_written=0,reused_blocks=0,lower_read_bytes=n*4096,
            lower_write_bytes=n*4096,lower_read_requests=n,lower_write_requests=n,peak_ram_bytes=1024,
            header_before=h,header_after=h,header_after_rollback=h,
            rollback=['drained','refs_zero','mapper_removed','ordinary_policy_restored'])
    return d


class Test(unittest.TestCase):
    def setUp(self):
        self.d = fixture()
        self.identity = c.sha(c.canonical(self.d['identity']))

    def verify(self):
        return c.check(self.d,self.identity,fixture=True)

    def refuse(self, message):
        with self.assertRaisesRegex(c.Refusal,message):
            self.verify()

    def test_matched(self):
        r=self.verify()
        self.assertEqual(r['savings_blocks'],dict(live=1,settled_unavailable=1,peak_unavailable=1))
        self.assertEqual(r['admission'],'NO_GO')

    def test_peak_penalty(self):
        self.d['packed']['samples'][1]['ranges']=[[1,4,'reserved'],[5,4,'free']]
        r=self.verify()
        self.assertEqual(r['savings_blocks']['peak_unavailable'],-2)
        self.assertFalse(r['net_benefit'])

    def test_holes_are_unavailable(self):
        self.d['packed']['samples'][2]['ranges']=[[1,1,'live'],[2,1,'holes'],[3,1,'abandoned'],[4,5,'free']]
        r=self.verify()
        self.assertEqual(r['savings_blocks']['settled_unavailable'],-1)
        self.assertFalse(r['net_benefit'])

    def test_fixture_refused_cli_path(self):
        with self.assertRaisesRegex(c.Refusal,'NOT_PHYSICAL_CAPTURE'):
            c.check(self.d,self.identity)

    def test_mutations(self):
        cases=[('identity',lambda d:d['identity'].update(boot='0'*64),'IDENTITY_MISSING'),
               ('config',lambda d:d['identity'].update(config='f'*64),'IDENTITY_MISMATCH'),
               ('loaded',lambda d:d.update(loaded='PASS_NO_LOAD'),'NATIVE_PHYSICAL_NOT_OBSERVED'),
               ('header',lambda d:d['packed'].update(header_after='00'*4096),'HEADER_CHANGED'),
               ('rollback',lambda d:d['packed'].update(rollback=[]),'ROLLBACK_UNPROVEN'),
               ('lost',lambda d:d['packed'].update(lost_events=1),'TRACE_LOST'),
               ('overlap',lambda d:d['packed']['samples'][1].update(ranges=[[1,2,'reserved'],[2,7,'free']]),'ACCOUNTING_GAP_OVERLAP_OR_STATE'),
               ('stale',lambda d:d['packed']['extents'][0]['pages'][0].update(read_generation=2),'READ_GENERATION_ORDER'),
               ('early',lambda d:d['packed']['extents'][0]['pages'][0].update(read_seq=1),'READ_GENERATION_ORDER'),
               ('byte',lambda d:d['packed']['extents'][0]['pages'][0].update(recovered='00'*4096),'BYTE_ORACLE_MISMATCH'),
               ('class',lambda d:d['packed']['extents'][0].update(blocks=3),'EXTENT_CLASS_OR_RANGE'),
               ('header_extent',lambda d:d['packed']['extents'][0].update(start=0),'EXTENT_CLASS_OR_RANGE'),
               ('duplicate',lambda d:d['packed']['extents'][0]['pages'][1].update(id='a'),'PAGE_MISSING_OR_DUPLICATE'),
               ('bool',lambda d:d.update(data_blocks=True),'NUMERIC_TYPE_RANGE'),
               ('reserve',lambda d:d['packed']['samples'][2].update(ranges=[[1,1,'live'],[2,1,'reserved'],[3,6,'free']]),'UNSETTLED_RESERVATION')]
        for label, mutate, reason in cases:
            with self.subTest(label=label):
                self.d=fixture()
                mutate(self.d)
                self.refuse(reason)

    def test_duplicate_json(self):
        with self.assertRaisesRegex(c.Refusal,'DUPLICATE_JSON_KEY'):
            c.pairs([('x',1),('x',2)])


if __name__ == '__main__':
    unittest.main(verbosity=2)
