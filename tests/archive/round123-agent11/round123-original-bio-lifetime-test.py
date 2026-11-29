#!/usr/bin/env python3
"""R123 actual-C original lifetime regression, with external kernel services modeled.
Usage: python round123-original-bio-lifetime-test.py STAGED_LINUX [--baseline]
Uses the unchanged R122 verifier's explicit fixtures and actual native debt primitives.
--baseline documents gaps in frozen R122; normal mode requires the R123 correction.
"""
import ast
import hashlib
import pathlib
import re
import subprocess
import sys
import tempfile

root = pathlib.Path(sys.argv[1]).resolve()
baseline = '--baseline' in sys.argv[2:]
base = pathlib.Path(__file__).with_name('round122-original-bio-native-read-test.py')
base_bytes = base.read_bytes()
assert hashlib.sha256(base_bytes).hexdigest() == '812f38a869f21734c29fb8d8c65422303b7b13f022608516a679230c69bd202c', base
module = ast.parse(base_bytes)
assignments = {node.targets[0].id: node.value for node in module.body
               if isinstance(node, ast.Assign) and len(node.targets) == 1
               and isinstance(node.targets[0], ast.Name)}
header = (root / 'include/linux/swapz_ordinary_origin.h').read_text()
header = header[header.index('struct dm_target;'):header.rindex('#endif\n#endif')]


def literal_fixture(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id == 'header':
        return header
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return literal_fixture(node.left) + literal_fixture(node.right)
    raise ValueError('unexpected frozen fixture expression')


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('missing or ambiguous frozen fixture anchor: ' + old)
    return text.replace(old, new, 1)


def function(path, name):
    source = (root / path).read_text()
    start = re.search(r'(?m)^(?:static )?(?:bool|void|u32|struct dm_io \*)\s*' + name + r'\(', source)
    assert start, name
    opening = source.index('{', start.end())
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start.start():end]


fixture = literal_fixture(assignments['fixture'])
debt_header = (root / 'include/linux/swapz_trial_debt.h').read_text()
debt_header = debt_header[debt_header.index('struct bio;'):debt_header.rindex('#endif')]
fixture += '\n#define SWAPZ_ROUND104_INTEGRATION_TEST\n' + debt_header + r'''
static struct swapz_trial_debt swapz_mm_terminal_debt;
static bool swapz_mm_terminal_closed, retain_dm, use_wrapper, sync_submit;
#define REQ_SYNC 1024u
static int swapz_mm_terminal_gate;
static void swapz_mm_trial_dm_endio(struct bio *bio) { (void)bio; }
static void native_endio(struct bio *bio) { (void)bio; }
'''
# These are the actual bounded ticket primitives, not modeled ticket counts.
checks = ast.literal_eval(assignments['checks'])
checks = replace_once(checks, '    io=(struct dm_io){0};', '''    io=(struct dm_io){0};
    swapz_mm_terminal_debt=(struct swapz_trial_debt){0};
    swapz_mm_terminal_closed=sync_submit=false; retain_dm=use_wrapper=true;
    assert(swapz_trial_debt_retain(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL));''')
checks = replace_once(checks, '    dm_swapz_ordinary_preclone(&table,&sio.bio);', '''    if (sync_submit) sio.bio.bi_opf|=REQ_SYNC;
    sio.bio.bi_end_io=native_endio;
    if (retain_dm) {
        assert(swapz_trial_debt_retain(&swapz_mm_terminal_debt,&sio.bio,SWAPZ_TRIAL_DM,native_endio));
        if (use_wrapper) sio.bio.bi_end_io=swapz_mm_trial_dm_endio;
    }
    dm_swapz_ordinary_preclone(&table,&sio.bio);''')

extra = r'''
    /* A remapped clone with matching geometry is not a selected original clone. */
    setup(REQ_OP_READ); core(true,READ); io.tio.clone.flags|=BIO_REMAPPED;
#ifdef BASELINE
    assert(dm_swapz_ordinary_origin_snapshot(&target,&io.tio.clone,&key));
    CASE("frozen R122 accepts remapped clone flag with equal geometry");
#else
    REFUSE(); CASE("remapped clone flag refused even with equal geometry");
#endif
    /* SIO allocated before scope publication has no retained MM callback ticket. */
    setup(REQ_OP_READ); swapz_mm_terminal_debt=(struct swapz_trial_debt){0};
    core(true,READ);
#ifdef BASELINE
    note(); finish(READ); assert(appends==1 && !losses);
    CASE("frozen R122 permits SIO without retained MM ticket");
#else
    assert(!minted && losses && !appends); CASE("unretained SIO refused before mint");
#endif
    /* A core entrant that did not retain its original callback may not mint. */
    setup(REQ_OP_READ); retain_dm=false; core(true,READ);
#ifdef BASELINE
    note(); finish(READ); assert(appends==1 && !losses);
    CASE("frozen R122 permits original without retained DM ticket");
#else
    assert(!minted && losses && !appends); CASE("missing DM callback ticket refused");
    setup(REQ_OP_READ); use_wrapper=false; core(true,READ);
    assert(!minted && losses && !appends); CASE("unwrapped original refused");
    setup(REQ_OP_READ); swapz_mm_terminal_closed=true; core(true,READ);
    assert(!minted && losses && !appends); CASE("closed terminal ingress refused");
    setup(REQ_OP_READ); swapz_mm_terminal_debt.fault=true; core(true,READ);
    assert(!minted && losses && !appends); CASE("faulted debt refused");
    setup(REQ_OP_READ); core(true,READ); note(); dm_swapz_ordinary_final(&io,false);
    assert(swapz_trial_debt_take(&swapz_mm_terminal_debt,&sio,SWAPZ_TRIAL_MM,NULL));
    swapz_ordinary_sio_complete(&sio,READ);
    assert(!appends && !maps && losses); CASE("detached MM ticket refuses terminal fact");
    setup(REQ_OP_READ); sync_submit=true; core(true,READ); note(); dm_swapz_ordinary_final(&io,false);
    /* Sync wait has returned and the DM wrapper's detached ticket may be gone. */
    u64 dm_ticket=swapz_trial_debt_take(&swapz_mm_terminal_debt,&sio.bio,SWAPZ_TRIAL_DM,NULL);
    assert(dm_ticket && swapz_trial_debt_put(&swapz_mm_terminal_debt,dm_ticket,SWAPZ_TRIAL_DM));
    sio.bio.bi_end_io=native_endio;
    swapz_ordinary_sio_complete(&sio,READ);
    assert(appends==1 && !losses && maps==1 && unmaps==1 && sio.bio.bi_opf==(REQ_OP_READ|REQ_SYNC));
    CASE("sync original completion retains MM ticket after DM callback exit");
    setup(REQ_OP_WRITE|REQ_SWAP); core(true,WRITE); note(); dm_swapz_ordinary_final(&io,false);
    swapz_mm_terminal_debt.fault=true; swapz_ordinary_sio_complete(&sio,WRITE);
    assert(!appends && losses); CASE("terminal debt fault refuses WRITE fact");
#endif
'''
checks = replace_once(checks, '    printf("PASS %u actual-source directed cases\\n",tests);',
                      extra + '    printf("PASS %u actual-source directed cases\\n",tests);')
functions = [('mm/swapz-trial-terminal.inc', n) for n in (
    'swapz_mm_ordinary_bio_kind', 'swapz_mm_ordinary_scope_geometry',
    'swapz_mm_ordinary_scope_snapshot', 'swapz_mm_ordinary_scope_matches_saved',
    'swapz_ordinary_bio_reject')]
if not baseline:
    functions += [('mm/swapz-trial-terminal.inc', n) for n in (
        'swapz_mm_ordinary_debt_retained', 'swapz_mm_ordinary_sio_retained',
        'swapz_mm_ordinary_dm_retained')]
functions += [('drivers/md/dm.c', n) for n in (
    'dm_swapz_ordinary_clone_owner', 'dm_swapz_ordinary_current',
    'dm_swapz_ordinary_origin_snapshot', 'dm_swapz_ordinary_map_note',
    'dm_swapz_ordinary_preclone', 'dm_swapz_ordinary_final')]
functions += [('mm/page_io.c', n) for n in ('swapz_ordinary_sio_prepare', 'swapz_ordinary_sio_complete')]
with tempfile.TemporaryDirectory() as directory:
    source = pathlib.Path(directory) / 'test.c'
    binary = pathlib.Path(directory) / 'test'
    source.write_text(fixture + '\n'.join(function(p,n) for p,n in functions) + checks)
    flags = ['-DBASELINE'] if baseline else []
    if baseline:
        # Only the future guarded lookup uses the gate in the extracted lane.
        flags += ['-Wno-unused-variable']
    subprocess.run(['gcc','-std=gnu2x','-Wall','-Wextra','-Werror','-fsanitize=undefined',
                    '-fno-sanitize-recover=all',*flags,str(source),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)

# Original callback hooks remain before the native release; no core fact append.
for callback, kind in [('swap_bio_read_end_io','READ'),('end_swap_bio_write','WRITE')]:
    text = function('mm/page_io.c', callback)
    assert text.index('swapz_ordinary_sio_complete(sio, SWAPZ_ORD_ORIGIN_'+kind+')') < text.index('bio_uninit(bio)')
assert 'swapz_ordinary_facts_append' not in function('drivers/md/dm.c','dm_swapz_ordinary_final')
print('PASS actual original callback anchors')

if '--check-guard-off-index' in sys.argv[2:]:
    def strip_guard(text):
        result, depth = [], 0
        for line in text.splitlines(keepends=True):
            directive = line.lstrip()
            if depth:
                if re.match(r'#\s*if(?:def|ndef)?\b', directive): depth += 1
                elif re.match(r'#\s*endif\b', directive): depth -= 1
            elif directive == '#ifdef SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST\n': depth = 1
            else: result.append(line)
        assert not depth
        return ''.join(result)
    for path in ('drivers/md/dm.c','include/linux/swapz_ordinary_origin.h','mm/page_io.c','mm/swapz-trial-terminal.inc'):
        original = subprocess.check_output(['git','-C',str(root),'show',':'+path],text=True)
        assert strip_guard((root / path).read_text()) == strip_guard(original), path
    print('PASS exact guard-off source equivalence (4 files)')
