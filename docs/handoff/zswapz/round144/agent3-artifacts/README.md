# Round144 Agent3 artifact publication (Round145 preparation)

The two reports and complete 66-file source subset are preserved as exact Git objects. Raw timing samples and original file SHA256 values are in ../agent3-results.json. Initial reports are retained separately. This is a partial publication of the original 129-member archive; see publication-manifest.json for the remaining logs/corpus and limitations.

Reconstruct the archived harness source from this directory:

```sh
cat source-parts/part-0[0-8].xzpart > agent3-source.tar.xz
printf '%s  %s\n' de5c07b34146cafd3d1debe17ad4cc7f970f9cd075f59b66201ca6a4de3a13c9 agent3-source.tar.xz | sha256sum -c -
xz -t agent3-source.tar.xz
tar -xJf agent3-source.tar.xz
```

The archive contains the existing original and continuation harnesses, source shims, pinned ISA copies, generators, sanitizer source and build scripts. See round144-agent3/CONTINUATION-README.md after extraction. Rebuild deterministic synthetic inputs using the original harness; file-proxy input depends on the original file hashes. This archive is not the full original tar.gz and is not new qualification. No production changes, no remote ref updates, no authorization changes.

Loose source snapshots use .txt suffixes per the updated Round145 placement rule; archive member names remain original.
