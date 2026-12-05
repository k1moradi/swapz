# Reproduction and missing prerequisites (compile/model only)

The original source is fully available through historical run 46170807374, not through a future CI result. See source-identities.json for all 18 artifact IDs and SHA256s; every outer ZIP digest and inner chunk digest was checked in this session. R160 archive is artifact 15902323705 from run 47450970120, job 145452340643. R126 config archive is 15311676273. Downloaded through GitHub connector, no owner transfer. Keep all work in a new private directory with umask 077; no publication of executable code in docs. This handoff's patch is against the original Linux tree, not the swapz repository root.

## Source restore

Use the pinned helper [round161-restore-joined-source.py](https://github.com/k1moradi/swapz/blob/0f2b4f3a9f69eae1f07b904e044e3fb0bf4b0c07/tests/tools/round161-restore-joined-source.py) (Git blob 5fa358fbddd5479186dee88f66cbeefc0aef2187) and [round119-pinned-source-transport.py](https://github.com/k1moradi/swapz/blob/020c8795a95fae777899ba3a70ce2efdb313900a/tests/tools/round119-pinned-source-transport.py) (Git blob aa36a89b28c02f92eddc0b6e369e59886cbe1082). The first was copied byte-for-byte, hash checked and actually executed; the second is the canonical equivalent of the independent restore actually performed (strict index-pack, checkout, clean status, fsck and source census). The following uses existing verified archive files, not a network install. Verify ZIP SHA256s from source-identities.json first. Extract manifest.json and exactly one named chunk per corresponding ZIP into transport/; reject extra or unexpected entries; the pinned restore validates inner length/hash and full pack. Verify manifest SHA256 9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336.

    umask 077
    test "$(git hash-object round161-restore-joined-source.py)" = 5fa358fbddd5479186dee88f66cbeefc0aef2187
    test "$(git hash-object round119-pinned-source-transport.py)" = aa36a89b28c02f92eddc0b6e369e59886cbe1082
    printf '%s  %s\n' df95cdcbed0e4e13667dcd6d778b7c7d7db20e11704da60680015b3ffee18e8d r160-joined.zip | sha256sum -c
    printf '%s  %s\n' 9648dd50e1966ec1f8a2afe9282638e404b0b44f4bba0d4888f8aa714ec6d336 transport/manifest.json | sha256sum -c
    python3 -B round161-restore-joined-source.py r160-joined.zip joined
    python3 -B round119-pinned-source-transport.py restore transport linux
    test "$(git -C linux rev-parse HEAD)" = c339f4010dea8b0d754f84ace70cd1b089878ef8
    test "$(git -C linux rev-parse 'HEAD^{tree}')" = 7494ea078a05b0b824c3f263260e45c1f78bcfd3
    printf '%s  %s\n' eba4b6da070a133e1f2ab70442624d536b51a2d84fa5ecdb0c107e394743051f r126.zip | sha256sum -c
    unzip -p r126.zip r126-evidence/on.config > original.config
    unzip -p r126.zip r126-evidence/results.json > r126-results.json
    printf '%s  %s\n' baa7cf07515c4b99940628ce10959efff5a01a04560e27cb8d10b602a0976a9d original.config 78828b51f79e60668ff1ba7e9e41df264cb7d9aa77228406b65191f7f97ca4e2 r126-results.json | sha256sum -c

The following scoped overlay was actually performed and verified for all 59 Linux manifest entries. It is not a claim that a full prior-stage combined link was replicated. For A1's complete integration, follow the prior native workflow's validated sequence, not a replacement of unrelated files. No product files are changed by this patch.

    python3 -B - <<'PY'
    import json,pathlib,shutil,hashlib
    p=pathlib.Path
    entries=[x for x in json.load(open('joined/manifest.json'))['entries'] if x['path'].startswith('linux/')]
    assert len(entries)==59
    for x in entries:
        src=p('joined')/x['path']; dest=p(x['path'])
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dest)
        dest.chmod(int(x['mode'][-3:],8))
        assert hashlib.sha256(dest.read_bytes()).hexdigest()==x['sha256']
    print('OVERLAY_VERIFIED',len(entries))
    PY
    test "$(git -C linux hash-object block/swapz-census-bio-kunit.c)" = 0ead9440f597468fe520ab43ca39fe9fb4a58092
    test "$(git -C linux hash-object block/Makefile)" = e7bd320e3d6971a8abf584f5de42776bb54e8216
    git -C linux apply --check ../kunit-kbuild.patch.txt
    git -C linux apply ../kunit-kbuild.patch.txt
    test "$(git -C linux hash-object block/Makefile)" = 9812c7e34ede09edee38a6150301f0a65bf2b986
    git -C linux apply --reverse --check ../kunit-kbuild.patch.txt
    git -C linux apply --reverse ../kunit-kbuild.patch.txt
    test "$(git -C linux hash-object block/Makefile)" = e7bd320e3d6971a8abf584f5de42776bb54e8216
    git -C linux apply --check ../kunit-kbuild.patch.txt
    git -C linux apply ../kunit-kbuild.patch.txt
    test "$(git -C linux hash-object block/Makefile)" = 9812c7e34ede09edee38a6150301f0a65bf2b986
    git -C linux diff --check -- block/Makefile

The patch was applied, reversed, reapplied and both blobs matched. Actual GNU make expansion of the upstream block/Makefile with the patch:

    cp check-kbuild.mk.txt check-kbuild.mk
    for enable in '' 0 1; do
        for kunit in n m y; do
            printf 'optin=%s KUNIT=%s ' "$enable" "$kunit"
            make -s -f check-kbuild.mk SWAPZ_R161_CENSUS_KUNIT="$enable" CONFIG_KUNIT="$kunit" check
        done
    done

Check against kbuild-optin.log. This is make selection evidence, NOT object compilation.

## First attempted native build (actual)

    mkdir -m700 kbuild
    cp original.config kbuild/.config
    linux/scripts/config --file kbuild/.config -e KUNIT -d KUNIT_ALL_TESTS -d KUNIT_AUTORUN_ENABLED
    sha256sum kbuild/.config
    make -C linux O="$PWD/kbuild" ARCH=x86_64 CC=gcc SWAPZ_R161_CENSUS_KUNIT=1 olddefconfig > olddefconfig.log 2>&1

Actual requested configuration SHA256 b2f760a51da654dcff7789ce55c875a9f840d62689b8da3149418e6bdff303ba. Actual exit 2, first error at scripts/kconfig/lexer.lex.c: flex not found (underlying exit 127). No effective config, object or KTAP. Local gcc 14.2.0, GNU Make 4.4.1, binutils 2.44, Clang 17.0.0, git 2.47.3. Original config compiler identity gcc Ubuntu 13.3.0; this is a separate compiler lane, not historical reproducibility. Also absent bison, bc, gelf.h and herd7/opam. Rootless apt-get download had no candidates; DNS probe to Debian mirror failed; no system package changes, no privileged operations. Do not reuse the 6.12 headers or its generated conf as the 7.3 result.

## Continuation in a private environment with preinstalled prerequisites (NOT_RUN)

Use flex, bison, bc, libelf development headers, libssl development headers, compiler/binutils, make, perl, Python 3 and necessary kernel build dependencies (see pinned prior workflow). Keep no-install/no-load/no-boot. Use an environment already provisioned with the required tools, not owner action. After prerequisites are available, use fresh per-lane output dirs. For guarded flags derive from verified r126-results.json on_flags, replacing the include path with the restored linux/mm/round098-swapz path, source SHA with the R160 engineering commit, and CLEAN=0 as the private overlay is not a canonical clean commit; append exactly the R160 flags listed in the pinned workflow. Never present these flags as evidence of actual runtime registration. The following future commands are a focused object compile, not full vmlinux or modpost replay.

    python3 -B - <<'PY' > flags-on.txt
    import json,re
    from pathlib import Path
    flags=json.loads(Path('r126-results.json').read_text())['on_flags']
    assert '-DSWAPZ_ROUND121_ORDINARY_ORIGIN_TEST' in flags and '-Werror' in flags
    flags=re.sub(r'-I\S+/mm/round098-swapz','-I'+str(Path('linux/mm/round098-swapz').resolve()),flags)
    flags=re.sub(r'-DSWAPZ_BUILD_SOURCE_SHA=\S+',lambda _:r'-DSWAPZ_BUILD_SOURCE_SHA=\"dfa9869c2e6289738773a797f2200d9da9873b29\"',flags)
    flags=flags.replace('-DSWAPZ_BUILD_SOURCE_CLEAN=1','-DSWAPZ_BUILD_SOURCE_CLEAN=0')
    print(flags+' -DSWAPZ_ROUND152_ORDINARY_LOWER_TEST -DSWAPZ_ROUND153_ORDINARY_EXPORT_TEST -DSWAPZ_ROUND152_OWNER_TEST -DSWAPZ_ROUND153_NATIVE_OWNER_TEST -DSWAPZ_ROUND154_NATIVE_JOIN_TEST -DSWAPZ_ROUND152_LIVE_CENSUS_TEST -DSWAPZ_ROUND153_LIVE_CENSUS_TEST -DSWAPZ_ROUND154_JOINED_CENSUS_TEST -DSWAPZ_ALLOCATION_LEDGER_TEST -DSWAPZ_ROUND152_MM_FIXTURE -DSWAPZ_COOPERATIVE_OWNER_TEST -DSWAPZ_ROUND155_CENSUS_BYTE_OWNER_TEST')
    PY
    set -Eeuo pipefail
    for lane in on off; do
        out="$PWD/kbuild-$lane"
        mkdir -m700 "$out"
        cp original.config "$out/.config"
        linux/scripts/config --file "$out/.config" -e KUNIT -d KUNIT_ALL_TESTS -d KUNIT_AUTORUN_ENABLED
        if [ "$lane" = on ]; then
            flags="$(cat flags-on.txt)"
        else
            linux/scripts/config --file "$out/.config" -d SWAPZ_ORIGINAL_MM_CARRIER_TEST
            flags="-Werror"
        fi
        cmd=(make -C "$PWD/linux" "O=$out" ARCH=x86_64 CC=gcc "KCFLAGS=$flags" SWAPZ_R161_CENSUS_KUNIT=1)
        timeout 1200s "${cmd[@]}" olddefconfig > "$out/olddefconfig.log" 2>&1
        grep -Fxq 'CONFIG_KUNIT=y' "$out/.config"
        grep -Fxq '# CONFIG_KUNIT_ALL_TESTS is not set' "$out/.config"
        grep -Fxq '# CONFIG_KUNIT_AUTORUN_ENABLED is not set' "$out/.config"
        if [ "$lane" = on ]; then
            grep -Fxq 'CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST=y' "$out/.config"
        else
            grep -Fxq '# CONFIG_SWAPZ_ORIGINAL_MM_CARRIER_TEST is not set' "$out/.config"
        fi
        cp "$out/.config" "$out/effective.config"
        timeout 1200s "${cmd[@]}" -j2 modules_prepare > "$out/prepare.log" 2>&1
        timeout 1200s "${cmd[@]}" -j2 W=1 block/swapz-census-bio-kunit.o block/bio.o > "$out/kunit-build.log" 2>&1
        test -s "$out/block/swapz-census-bio-kunit.o"
        test -s "$out/block/bio.o"
        sha256sum "$out/effective.config" "$out/block/swapz-census-bio-kunit.o" "$out/block/bio.o" "$out/block/.swapz-census-bio-kunit.o.cmd"
        nm "$out/block/swapz-census-bio-kunit.o" > "$out/kunit-symbols.txt"
    done

Retain first failed command log, exit status, compiler/linker versions and effective config. Stop if any required setting is absent. A1 owns combined build; no native execution or device actions.

## Exact LKMM

The exact model belongs to the verified original Linux tree, not a distro substitute. SHA256s of linux-kernel.cat, cfg, bell, def and lock.cat are in source-identities.json. The original README requires herd7 7.58 or newer; prefer the documented 7.58 tool release and retain tool version/hash, not a prediction. No klitmus module generation/load. Copy the two inert litmus files into private scratch with .litmus suffix and verify their hashes.

    cp R160-fixed-recovery-epoch.litmus.txt R160-fixed-recovery-epoch.litmus
    cp R160-scope-less-invalidation.litmus.txt R160-scope-less-invalidation.litmus
    (cd linux/tools/memory-model && herd7 -conf linux-kernel.cfg ../../../R160-fixed-recovery-epoch.litmus) > herd7.log 2>&1

Actual invocation exited 127 (herd7 unavailable); second model NOT_RUN. When preinstalled tool is available, retain herd7 -version and both raw logs plus exit status and exact Observation lines; run the second with the same cwd/config. No expected or predicted outcome is reported as actual.
