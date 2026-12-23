# Mount checks before a partition is used

Before swapz changes anything on the selected partition, it must know that no process on
the computer has the partition or its parent disk mounted, in any mount namespace.
`src/userspace/swapz-primary.c` implements this. The tests are
`tests/runtime/native/userspace/swapz-primary-mount-namespace.c`,
`swapz-primary-late-race-test.py` and `primary-lifecycle-audit-test.py`.

## Rules

1. **Compare device numbers.** Match the partition and its parent by exact `dev_t`. Never
   compare path names. A sibling partition is not a match.
2. **Scan every visible process,** including threads whose leader has exited. One's own
   mount table is not enough.
3. **A match means busy. Uncertainty means refusal.** A missing, malformed, truncated or
   unreadable table is never a clear one.
4. **Enumerate each foreign namespace directly.** A process in a chroot sees a filtered
   table, and its root can change while it is read. Pin the namespace descriptor, take a
   unique mount ID with `statx`, walk `statmount` parents to the namespace root, and list
   everything with `listmount`. This needs Linux 6.18 or newer; without it, refuse.
5. **An empty foreign table is no information.** Chrooted daemons have one. The direct
   namespace list decides. The manager's own table must never be empty.
6. **Skip a leader's table only when it is proven gone:** opening it failed with `EINVAL`,
   `ENOENT` or `ESRCH`, and its `ns/mnt` entry is also absent. Still inspect its other
   threads. Any error after the file was opened refuses.
7. **Check the manager's own root.** Its root directory must be the same object as that of
   PID 1 and stay the same during the scan. The mount table's and `statmount`'s
   superblock device must agree. The inode device may differ, as on Btrfs.
8. **Scan again at the last moment,** after the partition is opened exclusively and before
   the first change. An earlier clean scan authorizes nothing.
9. **Other checks stay separate:** `/proc/swaps` including swapfiles on the partition,
   Device Mapper names and tables, `holders` and `slaves`, and the partition's parent.

## Expected results

| Observation | Result |
| --- | --- |
| Only unrelated mounts, or a sibling partition | Admit |
| Partition or parent mounted in any process or namespace | Refuse, busy |
| Own table empty, missing or malformed | Refuse |
| Foreign table empty; its namespace fully listed and clear | Admit |
| Foreign table empty; its namespace cannot be listed | Refuse |
| Permission denied or I/O error anywhere | Refuse |
| Process gone, its namespace entry gone, no threads left | Skip it |
| Leader gone, a thread still visible | Inspect the thread or refuse |
| Root differs from PID 1's, or changes during the scan | Refuse with `EAGAIN` |
| Swapfile on the partition or its parent is active | Refuse; other swapfiles are fine |
| Any refusal | No write, ioctl, `swapon` or `swapoff` follows |

## Limits

This is a repeated snapshot, not a lock. A mount that arrives after the last scan, a
hidden PID namespace, a detached mount descriptor or a reused device number is not
detected.
