# Native concurrency qualification design (NOT_RUN, AUTH0)

This is a test-only future plan, not a production producer, authorization, registration workaround, or evidence of any loaded execution. Do not start a boot, VM, module or device workload under this handoff. Until A2/A3/A4/A9 deliver real producer and held authority, positive paths below are explicitly BLOCKED. A1 alone integrates the engineering source. Use source-bound actual calls and independent lifetime/I/O evidence, not boolean substitutes.

## N1. Native chained BIO completion

Current joined block/swapz-census-bio-kunit.c exercises real bio_init, bio_alloc, bio_chain, bio_endio, bio_put and stack root completion. Its six sequential permutations times four error-source choices cover 24 cases without a block device. Compile this candidate first, using the explicit test-only Kbuild opt-in. The test does not certify partition offsets, lower submission, cooperative receipt, actual clone lineage, or concurrent IRQ completion.

After separate runtime authority, extend with three kthreads each owning exactly one invocation of bio_endio, synchronized by a start completion. Each worker returns an independent exit completion; root and result remain live until ALL three workers exit. Preinitialize statuses before release; hold no provider/resource lock across wait; do not touch freed children or issue duplicate bio_endio on freed pointers. Use a single root callback count (atomic_t for observer count), completion_done and status read after all workers join. Require exactly one callback, all worker exits, expected status, no lockdep/KASAN/KCSAN reports. Timeout is a failed test, not permission to free live objects. Repeat root/child/grandchild failure choices. No arbitrary live BIO is used.

## N2. Actual producer/ordered allocator/mailbox, identity and cancellation

Existing R160 points: swapz_cooperative_claim_resources/bind_resources/release_resources/settlement_work in product/src/kernel/dm-target.c; swapz_cooperative_mailbox_stage/post/settle/consume; swapz_cooperative_stage_open_bound/issue_reserved/cancel_unissued; dm_swapz_cooperative_final in linux/drivers/md/dm.c. The joined mailbox still invokes legacy stage_open. Do not enable it. Bind only after A3 replaces this with actual bounded stage_open_bound, successful independent service reservation and issue_reserved before ownership escapes the ordered worker. A9 supplies real native clone pin and retirement, A2 supplies actual definitive terminal. A4 supplies held exclusion. Current test must assert registration -EACCES and absence of optional work; no synthetic producer can be labeled native evidence.

Future isolated authorized test: use deterministic completion barriers before and after each actual state transition, without sleeping or allocating under provider/resource IRQ lock. Record exact retained original pointer, registration identity, allocator owner/incarnation/generation/serial/sequence/tx, segment class and mapping generation, independently observed lower/upper/walk identities, clone token and service pin counters. Test the following schedules on real code only:

| Schedule | Required oracle |
|---|---|
| Cancellation before issue; native definitive NO_IO, no escape or bind | Exact cancellation once; no mapping; reserved/refund counters exact; cursor and serial/sequence never rewind; subsequent ordinary append safe. Without definitive witness retain debt. |
| Issue wins before cancellation | Cancellation refuses; no refund; lower/upper/walk and clone refs retained. |
| Lower success but upper/walk unresolved; early ACK | No settlement/ACK consumption, no new mapping from ambiguous terminal, pins retained; no new optional admission. |
| Lower partial error or split/requeue lacking exact lineage | Refusal or sticky uncertain debt; no reuse, no refund inferred from queue completion. |
| Genuine terminal join then clone retirement delayed | Ordered owner may settle only under contract; resource ACK remains unconsumed until actual retirement. Early or duplicate consume refuses; no double release. |
| Exact ACK retried after old generation or stale serial | -ESTALE/refusal, not inferred success; new generation remains unchanged. |
| 1024-block geometry and ordinary READ pressure | Bound refuses, lease/output/cursor unchanged, no fallback to legacy mailbox. With READ pressure, optional rejects without withholding foreground service. |

Independent counters: accepted/completed foreground READ and new WRITE, optional accepted and refused, lower dispatch/completion, allocator reservation/refund, unique lease and ACK, clone alloc/retire, unknown debt. Snapshot under appropriate owner; never equate snapshot with proof of native ownership. Stress concurrent ordinary append, GC-role exchange and suspend/delete/table replacement before and after bind; hold barriers only outside IRQ locks. Before irreversible lifecycle operations require fallible fence success or refusal, with bounded timeout and no late quarantine. Compare guard-off with same source/config/workload and no cooperative flags; require unchanged ordinary byte oracle, completion count, mapping and lower request sequence.

## N3. Compile lanes, RT lockdep/KCSAN and later runtime gates

Separate private output trees: original R126 config plus KUNIT=y, KUNIT_ALL_TESTS=n and AUTORUN=n; guard-on R160 flags, guard-off with carrier disabled and no SWAPZ macros; and additional RT and KCSAN compile configurations. For RT, select PREEMPT_RT only if supported by exact arch/Kconfig, enable PROVE_LOCKING and LOCKDEP via dependencies, verify final config. For KCSAN, enable KCSAN and supported compiler instrumentation, verify final config and report unsupported combinations instead of forcing symbols. Run object compile only under AUTH0, W=1 -Werror, record effective config and .o/.cmd identities. These are separate configurations; a normal-build success does not imply RT/KCSAN coverage. Later authorized runtime, run RT lockdep and KCSAN separately, retain raw KTAP and sanitizer reports; any race, lock inversion, stuck worker, leak, unexpected admission, or byte mismatch is failure. Do not manufacture positive terminal paths by test hooks. Watchdog remains 90s; independent authorization and isolated procedure required before any native execution.

No physical savings, READ latency, native lifecycle, or service reservation is inferred from this design or from make expansion.
