# Round 120 — Agent 3 evidence

**Disposition: BLOCKED — partial actual source candidate, extracted host qualification PASS. AUTH=0; Phase A BLOCKED.** No worker ref movement. Agent 1 is the sole integrator.

## Identity and delivery

- [Authoritative task](https://github.com/k1moradi/swapz/issues/238), task commit `55d3a4c75243a4ef27233c2bd1a95d414fae8bab`.
- Frozen product `7cb5e18a1af3f81551b0abab8a71aa184f3dd3a0`, tree `d6261561b714c583d72b99bb7ac30a2385c6aa03`, kernel subtree `880d169f92383f438513d55e5fa2652bb3d9e0ae`; Linux `c339f4010dea8b0d754f84ace70cd1b089878ef8`, tree `7494ea078a05b0b824c3f263260e45c1f78bcfd3`.
- [Source candidate](https://github.com/k1moradi/swapz/commit/921cfe1483041df12f5ff3f78c418546883e8718), tree `03fa1a47ce22072c54664d5f5e0d1d35f3d615c2`, sole parent `55d3a4c75243a4ef27233c2bd1a95d414fae8bab`. Remote commit/tree and every changed blob verified; not integrated into main.
- Target source preimage `5ecc477dc6c795d89e2a67ad2f6424a94d314b2d`, postimage `a65289d6a049bba34dd8bd9d79b4f213f5ca725a`. Both standards are append-only against exact frozen prefixes; Agent 1 should merge their suffixes, not overwrite other agents' additions.

## Actual source implementation

The development-only R120 guard adds a per-descriptor value-only operation. At irrevocable FIFO admission under queue_lock, an exact ordinary WRITE clone is checked with the frozen read-only original-core helper, live scope, mapper, retained identity/registration, bounded alignment and status checks; typed candidates and unsupported carriers are rejected. Mint once without acquiring a borrowed reference or changing I/O. Failure invalidates observation and does not alter I/O result.

MAP_PUBLISHED is emitted at real successful standalone RAW authority finish, synchronous engine publication callback, or successful singleton asynchronous authority completion. Under ordered_owner, the actual map must be live, exact, single-record and non-shared, non-typed, one-block, with valid payload bounds and nonzero actual generation. Generation is copied from the map, never predicted. Unsupported zero/shared/multi/ambiguous cases refuse evidence. Final swapz_end_io after the existing terminal status election emits WRITE_COMPLETE only for an accepted successful target clone with the saved operation and map generation. This is a **target-clone completion**, not proof of original upper BIO completion, lower-child completion, persistence or MM binding.

READ_COMPLETE is deliberately not emitted. The pinned R111 core read-only selected-origin and accepted-clone helpers are WRITE-only (including strict original vector shape). The older observation-origin helper supports READ but mints/binds typed lineage; using it would violate the fixed interface and separate ownership. The target's eight-sector maximum means a one-page local READ can be a split child of a larger original; neither its iterator nor decoded scratch proves an exact original completed page. A selected READ invalidates evidence instead. Agent 1 must compose a read-only original ordinary READ lineage and final original completion join before any READ success claim. No positive caller, admission, new public export, recorder alias, extra I/O, policy change or runtime activation is added.

## Focused actual-source qualification

Full target source connector audit: removal of exactly 14 new R120 guard blocks gives byte-for-byte frozen source equality. Ordered actual hook anchors checked in swapz_map, swapz_raw_write, swapz_lane_gap_sync_published, swapz_finalize_inflight_write and swapz_end_io. No READ_COMPLETE producer or new export. The exact extracted operation type and eight actual C helpers were transported from the candidate blob; local git hash-object verified extraction, fixture and verifier identities. Extraction blob `1dc2725543fd89b7d061f89d3121c8e79a7d9fe4`, SHA256 `d2dafc81b4daacadc6073ccd0ac14bb819d8235f8936939f22193b21fe643ff5`.

Executed GCC 14.2.0 and Clang 17.0.0 with GNU11, -Wall -Wextra -Werror -Wconversion -Wshadow, -fno-pie -no-pie, ASan/UBSan and no sanitizer recovery. Each executed 40 cases, 622 assertions, exit 0 (80 cases / 1244 assertions total). Both logs SHA256 `94f8da78a47eb2e93733273a20ecde9d6d9ade3d32b9459301169be8d210cb75`. Cases exercise valid RAW/packed, inactive and out-of-scope, READ/typed/carrier/split/FUA/no-swap refusal, geometry and status, stale owner/route/registration, mint refusal, shared/zero/invalid maps, wrong extent/slot, append refusal, stale/split before publish, failed/early/duplicate completion, stop before publish. Actual helpers are compiled with host-modeled dependencies; no native kernel qualification or actual I/O is inferred.

Reproduction: `python3 -B round120-target-ordinary-facts-verify.py --extracted actual-target.h --fixture round120-target-ordinary-facts.c` exit 0. The verifier's default full-checkout path was not executed locally; full-source guard/callsite audit was performed separately through the connector. No mutants claimed.

## Pinned source evidence and exact blockers

Verified historical [R119 source transport](https://github.com/k1moradi/swapz/actions/runs/46170807374/job/141058585035) manifest artifact 15272669102: archive SHA256 `cdd57dc7e55312c00f0b06859dde464e0227d8b457744a3c3f7baedefd3ff4e9`, ZIP CRC PASS, manifest SHA256 `9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336`; matches R119 published hashes. Verified genuine R111 staged-diff artifact 15226473013: archive SHA256 `b9172cfc4ea113318fec02d516121b4db847e77b616c1d27cd62ba8a691c2aeb`, ZIP CRC PASS, diff SHA256 `eb83b239cee6e378a7d00f2998f9a7e4bb78371cdaf70f637611b6481ddfe50d`. Reviewed actual staged DM core helpers and pinned upstream completion/splitting sites; no Linux changes in this lane. Full R119 source chunk restoration and R111 apply/reverse/reapply not performed.

First observed environment error: git ls-remote exit 128, Could not resolve host: github.com. Local flex, bison, bc and /usr/include/libelf.h absent; available local kernel headers are not pinned. No directed native object build, link or native execution attempted, no invented compiler error. Recorder symbols remain unresolved pending actual composition with Agent 2; no fake export. Native concurrency and real callback lifetime are not established by the host model. No new CI run/job IDs: none dispatched.

## Integration boundary

Agent 1 should accept only the immutable candidate blobs after review, preserve unrelated peer work and combine the two standards suffixes. The lane is incomplete until actual read-only ordinary READ lineage, READ_COMPLETE producer, original upper completion join and pinned native object/link qualification are established. No same-round peer source consumed. All experimental routing switches OFF; no positive admission, ref movement, branch, PR, fork, force, new workflow, CI dispatch, full build, selector retuning, evidence-induced I/O, native or physical execution.
