# Agent 4 R160 handoff

Read report.md and results.json. BLOCKED is the admission/native-runtime disposition, not a claim that the candidate is qualified. Decode `base64 -d handoff.tar.xz.b64.txt > handoff.tar.xz`, then check binary SHA256 `f4a4ff005a067974d494680e2455902251d58bd3e984a72ef8e6c00bcb2b4161`. Extract in a new private directory with `tar -xJf handoff.tar.xz`; verify the inner `SHA256SUMS`, then see reproduction.txt. All source is inert transport; apply only against verified joined R159 and under A1 integration. No activation.
