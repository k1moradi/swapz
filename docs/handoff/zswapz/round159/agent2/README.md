# Transport (inert handoff)
Concatenate parts 00, 01, 02 in order without separators, decode and unpack in an empty staging directory. Never apply the patches to active source without A1 review.
```sh
cat handoff.tar.xz.b64.part00 handoff.tar.xz.b64.part01 handoff.tar.xz.b64.part02 > handoff.tar.xz.b64
echo '24728da52d7fbb1b6f4ba60e5c3615fe8e92b416fce5123a98807de8f3f1280e  handoff.tar.xz.b64' | sha256sum -c
base64 -d handoff.tar.xz.b64 > handoff.tar.xz
echo 'd725db3463bf6c6bd9eec7387f3269a75c6e67ab5a0c7b5a78452d2b543181d8  handoff.tar.xz' | sha256sum -c
mkdir handoff
tar -xJf handoff.tar.xz -C handoff
(cd handoff && sha256sum -c SHA256SUMS)
```
Archive is 13024 bytes; encoded length 17368. Linux and product patches are separate full-index domain-relative diffs against the exact joined R158 source. See commands.txt and source-identities.json inside.
