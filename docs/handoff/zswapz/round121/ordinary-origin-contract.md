# R121 fixed original-owner interface — source only, no ABI activation
Keep R120 stage values and recorder fields unchanged. WRITE_COMPLETE and READ_COMPLETE mean successful genuine original upper completion only; clone-local ACK never emits them. Target map publication remains MAP_PUBLISHED after actual authoritative write map update. Actual original operation identity is minted once by native core after proven selected ordinary original single page, before cloning, saved in guarded value-only lifetime storage. Target adopts this token instead of minting its own. No retained pointer identity, no sidecar allocation in hot path, no new BIO/ref solely for evidence. No cross-join to STORED by matching slot alone. R120 fact.target = actual selected scope target_epoch, valid only within exact area/type/session/table/registration/target binding; not independent globally unique target identifier. The selected scope must actually match both producer owners; on mismatch invalidate. Keep stage semantics, all 5 fact fields and limits in R120 contract.
A11 owns actual core implementation + private guarded declaration (staging include path chosen to match genuine R111), A3 uses the literal declaration below for independent directed tests. A1 will compose real header and module/core ownership; no peer input or pretend link. Core may keep actual bound original/clone owner state internally under native lifetime; outward value only. No positive scope creation. New interface only under SWAPZ_ROUND121_ORDINARY_ORIGIN_TEST together with SWAPZ_ROUND120_ORDINARY_FACTS_TEST and required R111 negative scope guards.
```c
struct dm_target;
struct bio;
struct swapz_ordinary_origin {
    u64 scope_identity, session, table_epoch, registration_epoch;
    u64 area_epoch, target, slot, operation;
    u32 swap_type, operation_kind;
};
enum swapz_ordinary_origin_kind {
    SWAPZ_ORD_ORIGIN_WRITE = 1,
    SWAPZ_ORD_ORIGIN_READ
};
bool dm_swapz_ordinary_origin_snapshot(struct dm_target *target,
    struct bio *clone, struct swapz_ordinary_origin *origin);
bool dm_swapz_ordinary_map_note(struct dm_target *target,
    struct bio *clone, const struct swapz_ordinary_origin *origin,
    u64 map_generation);
```
Snapshot is read-only, non-sleeping, zeros output on failure, verifies actual core original/clone/target/route, exact one-page unsplit selected REQ_SWAP ordinary READ/WRITE and no typed carrier, existing ownership and actual scope. Caller owns real clone lifetime; no original pointer returned. Note is bounded non-sleeping one-shot generation transfer before actual clone completion, revalidates exact original/clone/scope and full saved value key. Only actual target map owner supplies generation from existing publication/read authority; no predicted value; core retains scalars until genuine original final status, not a pointer/extra ref. No core callback into target while holding incompatible locks. On WRITE target appends actual MAP_PUBLISHED using same operation first then notes actual generation; refusal invalidates, never changes I/O. On READ target notes generation only after successful actual copy into the attributable clone's real destination with held read authority; no decode scratch/extra read. If exact pin/copy boundary cannot be proven, invalidate. Core emits WRITE_COMPLETE after genuine final original success and exact one map note; READ_COMPLETE only with actual original completed full 4096-byte view copied while valid before native owner drops page/BIO, exact note, successful final status. No extra page allocation or unsafe mapping; if original owner cannot safely obtain view, invalidate. No event on clone-only ACK; multi-child, requeue, wrong op, stale/duplicate/failed note, short completion, mismatch, read ambiguity or error fail UNKNOWN. Core/target preserve no-active normal data path, guard-off unchanged, original data completion and retire/free timing. A11/A3 may add private static helpers and actual sidecar state, not revise fixed signatures. No actual clean capture, independent teardown or persistence established.
