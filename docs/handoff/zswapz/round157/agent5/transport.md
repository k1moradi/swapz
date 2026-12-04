# Exact archive transport

Four base64 parts in numeric order contain the complete inert handoff (14 files plus SHA256SUMS), including the exact full-index reversible linux.patch and product.patch, commands, raw initial/second/final compiler logs, guard-off script and output, patch check, report and source identities. No active source or provider registration.

From this directory, in a clean private staging directory, concatenate only the named parts; decode, verify archive SHA256 before extraction, and verify all 14 inner hashes after extraction. Do not execute anything from the archive without review.

    cat handoff.tar.xz.b64.part00 handoff.tar.xz.b64.part01 handoff.tar.xz.b64.part02 handoff.tar.xz.b64.part03 | base64 -d > handoff.tar.xz
    echo 'fc20f18cf5a3675e87de91b848235725afe0c87b826f9eb7397fdf773ac8c33d  handoff.tar.xz' | sha256sum -c -
    mkdir extracted
    tar -xJf handoff.tar.xz -C extracted
    (cd extracted && sha256sum -c SHA256SUMS)

Archive 15524 bytes; git blob SHA 25a8e776e72b4da14937066b8a86b2ff48bb7930. Four transport part lengths 5200, 5200, 5200, 5100 bytes. Exact part SHA256:
a825f1068516637c4c5dcc428b1245d77f1f733ddae0edb907a99a4ef7af4bdb part00
047724287b65d26811b09a8a12868b23478cf2e61c23c0fcd937fb4a5797fc8b part01
00517e8c53a3d8f812ed9ee77a175a3dbccc95bede915f157f5b2a9ce073c9d7 part02
a70d6817ed8e82c060a283371a18f91b09a5019a93968aa7ffe81e8cb0161fcf part03

Original archive SHA256SUMS applies to the extracted contents. Agent 1 owns all active engineering integration.
