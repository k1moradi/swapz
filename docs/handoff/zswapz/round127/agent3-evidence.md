# R127 Agent3 — BLOCKED atomic typed packing; actual dormant extent increment

Authority [ROUND_OPEN](https://github.com/k1moradi/swapz/issues/245#issuecomment-7256897697), [assignment](https://github.com/k1moradi/swapz/blob/75d4082884b15ea327d3aea6b9f964c51b6ff07c/docs/handoff/zswapz/round127/agent3-opaque-packing-p1.md), binding contract and R126 A1/A3/A12/A13 evidence inspected. Frozen source cc12e354d8dd39e66952b988a908649f06b1d96f, tree 5acc7919016a91cc23a54381ea072b00e5bd9e49; immutable task parent 75d4082884b15ea327d3aea6b9f964c51b6ff07c, tree 3534a2025c8abc5c3de43592469fc214ce7221a8, sole parent freeze. Candidate is for A1 integration only; no ref movement, branch, PR, fork, force, peer dependency, CI dispatch or historical rerun.

## Real implementation

Guarded actual extent builder gains a bounded 4KiB batch operation for 2..8 original records. Private 192-byte descriptor plan and builder snapshot validate all inputs before the first destination write. Existing checked planner enforces profile, exact length, generation, unique logical page, conservative 3568 ceiling, range/CRC and geometry. Explicit input-array/payload alias checks preserve immutable inputs and independent image ownership. Successful commit copies each record at its exact descending offset, zeros prefix padding, copies only occupied descriptors and seals; failure leaves destination image, descriptors and builder byte-identical. No allocation, lower I/O, locks, codec decoding, new map, or extra ordinary map bytes. No 8/16KiB batch extension. No source or decoder lease acquired; this is strictly byte/descriptor preflight. Logical page/generation are extent identities, not authenticated MM source identities.

Authority audit: frozen authority.c swapz_shared_original_stage_reserved stages count=1, blocks=1; swapz_shared_original_finish rejects tx->count != 1U or tx->extent_blocks != 1U, expects payload offset zero and zero suffix and calls swapz_finish_single. The packed prefix layout cannot be fed into that interface. Existing shared_prepare/commit/read use one pending spec and decoder. No safe atomic typed multi-record map seam within A3 ownership. Explicitly refuse lower submission/publication of packed image; existing dedicated storage API and ordinary path untouched. No artificial receipt, ACK, partial map, source release, decoder debt transfer or quarantine recovery. Per-record independent source and decoder debts, lower credit, exact receipt, short/failed/uncertain write quarantine, cancel, authoritative stale identity, pin/GC are BLOCKED for packed publication; no test claim for those. Existing old mappings and sources untouched because no lower/authority mutation occurs.

## Executed evidence

First local exact Git access failed DNS (exit 128). Connector exact UTF-8 transfer of frozen extent C/H verified git hash-object c6c5af281a636447126e1a8b67484d954158a300 / 34572d01fffe1b276c2d023822266eda29a2137e. Final local source/test hashes match candidate blobs below. Compiled actual changed extent TU and new fixture, isolated host codec.h typedef/constants subset and independent bitwise CRC32C shim (not actual full codec.c or authority/storage TU). Known CRC32C 123456789 = e3069283 checked. No historical baseline rerun. Strict GCC 14.2.0 Debian 14.2.0-19 and Clang 17.0.0, x86_64, ASan/UBSan, C17. Each compile and execution exit 0, 217 checks each. Exact final command per compiler from scratch directory containing the two extent files and fixture:

```sh
for cc in gcc clang; do
  "$cc" -std=c17 -O1 -g -Wall -Wextra -Wconversion -Wshadow -Werror -fsanitize=address,undefined -fno-omit-frame-pointer -DSWAPZ_ORIGINAL_EXTENT_TEST -I. zswap-original-extent.c crc.c round127-original-pack.c -o "$cc-test"
  ASAN_OPTIONS=detect_leaks=1 UBSAN_OPTIONS=halt_on_error=1 "./$cc-test"
done
```

Both: `PASS checks=217 descriptor_bytes=192 builder_bytes=48 image_bytes=4096`. Includes exact 3568+528 boundary, mixed codec labels, eight 500-byte records / 96-byte zero padding, identity duplication/zero generation, CRC mismatch, overfull extent, cap, alias, mismatched available length, repeated seal refusal, source-byte mutation after copy. Payloads are deterministic opaque fixture bytes, not codec streams or native MM inputs. Descriptor array 192, builder 48, image 4096 = 4336 bytes on host ABI, plus bounded planning scratch (192 + 48 and scalars; not a measured stack frame); no claim of net RAM release. No full actual codec TU, authority integration, native compile, runtime, physical I/O, or CI qualification. Full repo policy not executed.

Scratch dependency reproduction: codec.h uses stdint.h, swapz_u8/u16/u32/u64 aliases of uint8_t/uint16_t/uint32_t/uint64_t; SWAPZ_BLOCK_BYTES=4096U, SWAPZ_BLOCK_SHIFT=12U, SWAPZ_MAX_BLOCKS=4U, SWAPZ_MAX_EXTENT_BYTES=(SWAPZ_MAX_BLOCKS * SWAPZ_BLOCK_BYTES), SWAPZ_MAX_RECORDS=64U, SWAPZ_MAX_COMPRESSED=3568U; declares swapz_u32 swapz_crc32c_bytes(const void *, swapz_u32). crc.c implementation:

```c
#include "codec.h"
swapz_u32 swapz_crc32c_bytes(const void *data, swapz_u32 length)
{
 const swapz_u8 *ptr = data;
 swapz_u32 state = ~0U;
 while (length--) {
  state ^= *ptr++;
  for (unsigned int bit = 0; bit < 8U; ++bit)
   state = (state >> 1) ^ (0x82f63b78U & (0U - (state & 1U)));
 }
 return ~state;
}
```

Integration follow-up (not executed): link fixture against full src/kernel/codec.c and changed extent TU with same flags and include path src/kernel. Actual multi-record typed authority needs a separate ownership assignment, exact reservation and atomic publication proof before lower I/O or new claims.

| Path | Git blob | SHA256 (local actual source/test) |
|---|---|---|
| src/kernel/zswap-original-extent.c | 533c7d29cafd34b8a1019a2ac2cc7805a081cf9d | 5cfd25f5cec0e9ebed5d6d1fe70fd0f4212e1d31d6a3d821dfc880203e64924e |
| src/kernel/zswap-original-extent.h | 5664e6078f7186a7791ea16764f770b8f67d6626 | 4c6a5e4253bc141866a5a2d98fce27a6cc21876b6df8bbfa68b3e13b07d83dae |
| tests/runtime/native/fixtures/round127-original-pack.c | 111cc76bf5592b9ba0f72cf11f7d2328ab285e4f | cd2d238751659a07f2added5f1306c1245460100b07beaa55300d2427fad6205 |
| docs/testing_standards.md | 88a3c8a419688c74a6792cb46ed4e1e9c866ff44 | append-only from e13f5440f4ec1a6f7b918a5aa58b99221ddd5309 |

AUTH=0, Phase A BLOCKED, observation UNKNOWN, persistence UNPROVEN, ORDINARY, experimental OFF, native runtime/physical NO_GO. ACTIVE=0 unchanged. Both EACCES gates and ordinary RAW_4096 untouched.
