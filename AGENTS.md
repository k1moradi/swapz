# AGENTS.md: rules for all coding agents

This file applies to the whole repository and to every agent, including delegated ones.
Read it at the start of a task, after context compaction and after syncing `main`. Then
read [docs/AGENT_CONTEXT.md](docs/AGENT_CONTEXT.md) for the current state and
[docs/VISION.md](docs/VISION.md) for the goal.

## Git: `main` only

**`main` is the only permitted local and remote development branch.** This holds even
when a tool, template or GitHub page recommends something else.

- Never create, publish, switch to or work on another branch, worktree or fork.
- Never open, update, merge or use a pull request, not even a draft or one for CI.
- Existing remote branches and old pull requests are read-only. Do not delete or rewrite
  them. If you find a new one made against this rule, report its name and commit to the
  owner.
- Never force-push, amend or rewrite published history, or overwrite concurrent work.

To publish:

1. Check that you are on `main`, and identify all local changes.
2. Fetch `origin/main` and fast-forward if possible. Keep uncommitted work safe.
3. Make a focused, tested commit. It must update the governing document too; see
   [CI rules](docs/compile.md#ci-rules).
4. Fetch again, then push a normal fast-forward to `origin/main`.
5. Check that local `HEAD` and remote `main` match.

If the remote moved, reconcile only unpublished work and rerun the affected checks. If
publishing is refused, stop, keep the work and report BLOCKED.

## Storage and host safety

- Real backing must be an existing, valid SWAPSPACE2 Linux swap partition. Never
  repartition, run mkswap on, or rewrite its header, UUID or partition table.
- After a safe `swapoff` and exact, exclusive admission, only the data area after the
  protected 4096-byte first page may be used. The newly created swapz mapper alone may
  receive `mkswap`.
- Use only the partition that [AGENT_CONTEXT](docs/AGENT_CONTEXT.md#authorized-storage)
  authorizes for that computer. The parent disk and sibling partitions are never
  authorized. Never touch unrelated storage.
- Never intentionally reboot, crash or panic a computer. The owner reboots.
- Switch between ordinary swap and swapz with verified `swapoff` and `swapon`. After a
  successful trial, ask the owner whether to keep swapz.
- No VM, fallback swap or recovery device is needed.
- All swapz metadata stays in bounded, volatile RAM. The partition holds payload and zero
  padding only. Keep 4/8/16 KiB packing, readback integrity, ordering, concurrency and
  fail-closed behaviour.

## Tests and evidence

- `make fast_test`, `make test` and `make test_full` are the only test commands. See
  [testing_standards.md](docs/testing_standards.md).
- Every failure must explain itself in the `make test` console. If the owner would have
  to run another command to find the cause, fix that reporting gap together with the bug
  and add a rootless regression.
- Never print child stderr, credentials, absolute host paths, identities or raw device
  details. Keep them in private mode 0600 files and print their repository-relative
  paths.
- Keep the first cause and the original exit code. Never weaken a gate to get a PASS.
- Dirty tracked source blocks a qualification before its expensive stages. Name the
  paths and leave the owner's edits alone.
- Never call a queued, skipped, older or mocked result a PASS. Name the tested commit,
  what failed first and what was not tested. Commit evidence to the repository; a chat
  message or local file alone is not delivery.
- Do not create scheduled jobs to poll CI, and do not rerun an unchanged red or queued
  workflow. Read the existing run when asked.

## Documentation

- State what is true now. Edit or delete outdated text instead of adding dated sections.
  Git history is the archive.
- Keep all documents within 64K tokens. The index is
  [docs/README.md](docs/README.md#documentation).
