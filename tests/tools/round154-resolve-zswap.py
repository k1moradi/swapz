#!/usr/bin/env python3
"""Resolve only the nine exact R126/R154 guarded zswap conflicts."""
import hashlib
import re
import sys
from pathlib import Path

CONFLICT_SHA = '768d1ffd66d167c0d29a1c448a67844f16048dfc0c88838dd3b9e74947f04ba6'
RESULT_SHA = '85ef2ea53c839fc256d41b7c6a6a9bcdb6ca5fef013c782268fa28c838a7d367'
CONFLICT = re.compile(r'(?ms)^<<<<<<< retained-R126\n(.*?)^\|\|\|\|\|\|\| exact-base\n(.*?)^=======\n(.*?)^>>>>>>> R154-successor\n')


def resolve(data):
    if hashlib.sha256(data).hexdigest() != CONFLICT_SHA:
        raise ValueError('unexpected exact zswap conflict input')
    source = data.decode('utf-8')
    matches = list(CONFLICT.finditer(source))
    if len(matches) != 9:
        raise ValueError('unexpected conflict count')
    replacements = []
    for number, match in enumerate(matches, 1):
        left, _, right = match.groups()
        if number in (1, 4, 6, 7, 8):
            right = re.sub(r'\bselected\b', 'selected_store', right)
        if number == 1:
            value = (left.rsplit('\n', 2)[0] + '\n' +
                     right.split('\n', 1)[1])
        elif number == 4:
            anchor = '\n#ifdef SWAPZ_ROUND152_MM_FIXTURE\n\t/* The LRU snapshot'
            if right.count(anchor) != 1:
                raise ValueError('missing selected-store boundary')
            boundary = right.index(anchor)
            # Native owner bind precedes both observation and any original
            # carrier preparation. Optional cooperative work is ordinary only.
            left = left.replace('\tif (swapz_mm_capture_permitted())',
                '\tif (\n#ifdef SWAPZ_COOPERATIVE_OWNER_TEST\n'
                '\t    !lease &&\n#endif\n\t    swapz_mm_capture_permitted())')
            value = right[:boundary] + '\n' + left + right[boundary:]
        elif number == 5:
            # A normal error loses retirement evidence. An intentional bind
            # refusal reaches the ordinary rejection and reference rollback.
            anchor = 'cooperative_refused:\n'
            if right.count(anchor) != 1:
                raise ValueError('missing cooperative rollback label')
            before, after = right.split(anchor)
            value = before + anchor + '#endif\n' + left + '#ifdef SWAPZ_COOPERATIVE_OWNER_TEST\n' + after
        elif number == 8:
            value = ('\twriteback_result = zswap_writeback_entry(entry, swpentry\n'
                     '#ifdef SWAPZ_ROUND120_ORDINARY_FACTS_TEST\n'
                     '\t\t\t\t\t\t , selected\n#endif\n'
                     '#ifdef SWAPZ_ROUND152_MM_FIXTURE\n'
                     '\t\t\t\t\t\t , selected_store\n#endif\n'
                     '#ifdef SWAPZ_COOPERATIVE_OWNER_TEST\n'
                     '\t\t\t\t\t\t , lease\n#endif\n'
                     '\t\t\t\t\t\t );\n')
        else:
            value = left + right
        replacements.append(value)
    for match, value in reversed(list(zip(matches, replacements))):
        source = source[:match.start()] + value + source[match.end():]
    for before, after in (
        ('retired ? selected : 0', 'retired ? selected_store : 0'),
        ('if (retired && selected)', 'if (retired && selected_store)'),
        ('swapz_r152_retired(selected, swpentry.val)', 'swapz_r152_retired(selected_store, swpentry.val)'),
        ('#ifndef SWAPZ_COOPERATIVE_OWNER_TEST\nstatic int shrink_memcg(', 'static int shrink_memcg('),
        ('\n#endif\n\n#ifdef SWAPZ_COOPERATIVE_OWNER_TEST\nstruct zswap_cooperative_walk',
         '\n#ifdef SWAPZ_COOPERATIVE_OWNER_TEST\nstruct zswap_cooperative_walk')):
        if source.count(before) != 1:
            raise ValueError('unexpected retirement or ordinary shrink boundary')
        source = source.replace(before, after)
    # zswap_store() still calls native shrink_memcg() on a memcg limit.
    # Only the optional worker path uses the bounded cooperative traversal.
    if re.search(r'(?m)^(?:<<<<<<<|\|\|\|\|\|\|\||=======|>>>>>>>)', source):
        raise ValueError('unresolved conflict')
    result = source.encode('utf-8')
    if hashlib.sha256(result).hexdigest() != RESULT_SHA:
        raise ValueError('unexpected resolved zswap identity')
    return result


if __name__ == '__main__':
    Path(sys.argv[2]).write_bytes(resolve(Path(sys.argv[1]).read_bytes()))
