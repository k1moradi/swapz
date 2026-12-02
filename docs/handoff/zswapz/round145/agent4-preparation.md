# Round 145 — Agent 4 preparation receipt (NOT ROUND_OPEN)

Status: PREPARATION_READY; implementation NOT_STARTED. AUTH=0; Phase A BLOCKED; observation UNKNOWN; persistence UNPROVEN; ORDINARY; experiments OFF; native/physical NO_GO. No changes to source, codec IDs, format, gates or 90-second watchdog.

## Prior evidence

The exact two superseding Agent 4 Round144 blobs are now integrated at the preparation marker: evidence 4737662febe31488f6b744e9cff59c7c840471a6 and results 59c39201b5dd08836f48f9b12fce10b05278c8bf. [Original immutable candidate](https://github.com/k1moradi/swapz/commit/18b815d3c6f7655f268a7c307dbe56b0851354ea). Historical temporary raw logs were not found in the present runtime (searched /mnt/data and /tmp); no invented reproduction. The previous incomplete packed mutant run remains incomplete. No independent A4 publication of other agents' artifacts.

## Exact preparation source restore (actual local execution)

Fresh source-only run [46790522710](https://github.com/k1moradi/swapz/actions/runs/46790522710), job 143151502054, completed success. Downloaded manifest 15561468006 and 16 ordered chunks. Verified exact ZIP members, ZIP CRC, manifest/export/restore JSON equality, per-chunk length and SHA256, reassembled length 254864321 and SHA256 962d51013abfed229b26132c6225ece943ede4e7971d563d6366a244e2f54de8. Manifest ZIP SHA256 167669d631e2ee9726386cb63bd9447c7b0edc5275ef7d644c21dfd079f6ee2e. The per-artifact IDs, ZIP sizes and expiry metadata are indexed in the accompanying JSON.

Restored swapz using git init -b main, git index-pack --strict --stdin, local git update-ref refs/heads/main to 9402f9cf359bc52d85caf10be183abadb5bf148b, git fsck --full --strict, git reset --hard HEAD. All exited 0. Exact HEAD 9402f9cf359bc52d85caf10be183abadb5bf148b, tree 8d47f22566686f83de186d39dca83cdcacd7a709, 58912 packed objects, 2770 tracked paths. git merge-base --is-ancestor e5c724e63b53c69ca877535eef9344edc0a0e4dd HEAD and git diff --exit-code e5c724e63b53c69ca877535eef9344edc0a0e4dd HEAD -- src both exited 0. Engineering tree d438708bd2bdba6a2a228baba00cd9a51c31800c; all 69 engineering-manifest postimages verified by actual local object bytes, size, mode, type, path and rehashed Git blob. No deletion entries.

Reused existing frozen pinned Linux run [46170807374](https://github.com/k1moradi/swapz/actions/runs/46170807374), manifest 15272669102 and all 18 chunks; locally verified ZIP/member/order/size/SHA256 checks, manifest ZIP SHA256 cdd57dc7e55312c00f0b06859dde464e0227d8b457744a3c3f7baedefd3ff4e9, exact pack 300837789 bytes / 4fc2d4dd45fb0a95f95a1b39c8c005b60fc6b1c98fb0d177365a74d42cdf55c5. Initialized local main, installed exactly the manifest-declared shallow boundary c339f4010dea8b0d754f84ace70cd1b089878ef8 before strict index-pack, set local main, strict fsck, reset to HEAD, all exit 0. Full working tree at c339f4010dea8b0d754f84ace70cd1b089878ef8 / 7494ea078a05b0b824c3f263260e45c1f78bcfd3, 102990 packed objects, 97310 tracked paths, all 12 declared file digests verified. No Linux build or modification. Both git status --porcelain --untracked-files=all empty, both branch main.

## Host prerequisite receipt

UID1000, x86_64, Git 2.47.3, GCC14.2.0, Clang17.0.0, Python3.13.5, CPUs 0-4 allowed, cpu.max 400000/100000, liblz4 1.10.0, OpenSSL 3.5.7. Existing compilers/headers/libraries verified with an independent trivial C17 SHA256 and LZ4 version dependency smoke under GCC and Clang, -Wall -Wextra -Werror -fsanitize=address,undefined -llz4 -lcrypto; both compile/run exit 0. Not a production test or C23 product qualification. No installation, device operation, pressure generation, or kernel build. Reviewed relevant coding/testing standards; blob identities in JSON.

Selected verbatim terminal receipts:
    ENGINEERING_POSTIMAGES_PASS 69 deletions 0
    SWAPZ_RESTORE_PASS
    LINUX_RESTORE_PASS
    gcc dependency sanitizer smoke PASS
    clang dependency sanitizer smoke PASS
    CLEAN_BOTH_PASS

## Exclusive Agent 4 scope after opening

Only existing original storage, decoder bridge, import decoder owner and related tests. No DM, engine, authority or Linux production changes. Add narrowly scoped existing-path regression for lower failure/source retention, one successful commit, stale read/overwrite/invalidation, independent decoder provider and slot identity, and cancel/drain before try_to_unuse. Complete interrupted packed qualification only when prerequisites hold. Distinguish host behavior from native endio/atomic handoff; unsupported codec profiles must fail closed. One dedicated compressed 4KiB block is M=N=1, not savings. Keep native MM sole cold selector. No competing shrinker, no new media IDs. No product tests or Round145 implementation started while issue #263 remains preparation only. Agent 1 alone may open and integrate; revalidate opening pin before any execution.

This is a preparation receipt, not the final engineering deliverable. No remote refs moved.
