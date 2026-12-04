# Exact artifact transport

Four immutable ASCII base64 parts encode a single 19196-byte tar.xz (no newlines needed). Archive includes report.md, numeric-results.json, source-identities.json, commands.txt, Linux/product full-index patches, initial/final raw logs, guard-off script, two unexecuted LKMM candidates and SHA256SUMS (16 entries). Direct copies of report and manifest are also supplied. A1 restores directly from this GitHub directory, no owner transfer.

```sh
cat handoff.tar.xz.b64.part00 handoff.tar.xz.b64.part01 handoff.tar.xz.b64.part02 handoff.tar.xz.b64.part03 | base64 -d > /tmp/a5-r158.tar.xz
printf '%s\n' 'bbd021594ce95ae574401dd98f63e092fceba4c88a6cdeba0a34b5fa1bbb194d  /tmp/a5-r158.tar.xz' | sha256sum -c -
mkdir -p /tmp/a5-r158
tar -xJf /tmp/a5-r158.tar.xz -C /tmp/a5-r158
(cd /tmp/a5-r158 && sha256sum -c SHA256SUMS)
```

Part identities (git blob / SHA256 / bytes):
- 00 e7dd7f06cb74741cafe5fd40db130ea6c639c208 / fdf9fba36867123bdfd67c89a50e97767aaab7a241afc9f33c2322b013694928 / 6500
- 01 a36e7cca07d6ddb15e2bdf86be376e31aff7f1f9 / 6c237d7f93bc0d2682b81afed5bcde7de8e86ea09d31964a220a6235803d860a / 6500
- 02 c9e0702973318fc4f3ddcd187c4e6e613d43bd01 / 47ea80b8e0e3890d672cf133176398b49049bcc6514150a272badaa54634de80 / 6500
- 03 3505194c78454e685b26db1c0f27549a9b652eb5 / 12de6f32dcae1132230911b8366fe4c6b7f74be87ed0c7753ff9371db97a7fd3 / 6096

Linux patch is relative to linux/, product patch to product/. Apply with git apply --directory=linux or --directory=product from scoped projection root. Baseline tree adfd4e82a57068e95af6885d2798b0f5d71da462 and candidate tree d14cff21a4229976ccd2f3798c2bdc2ea08e37cd exactly verified in both directions. No active-source edits to remote main.
