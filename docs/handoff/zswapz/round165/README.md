# Round165 — stock-kernel zswap cooperation and first real install

**Decision:** finish zswap collaboration on the unmodified kernel. zswap (lz4)
holds cold pages in RAM and evicts them through ordinary 4 KiB swap WRITEs, which
swapz packs. The direct compressed handoff (Phase B) stays OFF: it needs a
modified kernel, and Round162 measured 1,472 READ blocks for it against 576 for
recompression at equal allocation.

- Evidence: [agent1-evidence.md](agent1-evidence.md)
- Machine-readable status: [agent1-results.json](agent1-results.json)
- Predecessor: [Round164](../round164/README.md)

Real-device work was limited to the owner-authorized `/dev/sda4`. Production start
requires an owner reboot and has not been observed yet.
