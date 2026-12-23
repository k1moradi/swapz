#!/usr/bin/env bash
# Opt-in OFF/swapz comparison on two freshly owned RAM-backed null_blk devices.
# Never touches system swap, physical devices, or unrelated DM resources.
set -Eeuo pipefail
umask 077
VALIDATED_SOURCE=""
if [[ $# -ge 3 && $1 == --validated-source &&
      $2 =~ ^[0-9a-f]{40}$ ]]; then
    VALIDATED_SOURCE="$2"
    shift 2
fi
if [[ $# == 1 && $1 == --help ]]; then
    echo 'INTERNAL HELPER ONLY: the only official test/benchmark command is make test.'
    echo 'Internal flags: --run-owned-ram-pair --profile medium --retain-ms 2 --unpaced [exact make-test storage envelope] [--async-prepare] [--submitter-prepare 0|1] [--hand-records 8|16|64] [--read-coalesce 0|1] [--read-ahead 0|1] [--invalidate-cache-on-write-admit 0|1] [--resource-pressure-short] (private Make orchestration; production delta64+DELTA64_SHUF8+LZ4 is fixed on)'
    exit 0
fi
PROFILE=default
RETAIN_MS=0
RATE_MODE=paced
QD=8
WARMUP_OPS=256
MEASURE_OPS=1024
IOPS=500
ASYNC_PREPARE=0
SUBMITTER_PREPARE=1
SUBMITTER_PREPARE_EXPLICIT=0
HAND_RECORDS=8
HAND_RECORDS_EXPLICIT=0
# Required production defaults for every emulated-device pair. Do not pass
# module overrides: loading defaults and then checking status proves the default.
DELTA64_RESCUE=1
DELTA64_LZ4_ACCELERATION=4
READ_COALESCE=1
READ_AHEAD=1
INVALIDATE_CACHE_ON_WRITE_ADMIT=0
WRITE_ONLY_QD=0
MIXED_LANES=""
READ_PCT=25
PACKED_READ=1
RESOURCE_PRESSURE_SHORT=0
ID36_PAIR_READY="${SWAPZ_ID36_PAIR_READY:-}"
ID36_PAIR_GO="${SWAPZ_ID36_PAIR_GO:-}"
ID36_PAIR_STOP="${SWAPZ_ID36_PAIR_STOP:-}"
ID36_CGROUP="${SWAPZ_ID36_CGROUP:-}"
ID36_REPLAY_TIMEOUT_SECONDS="${SWAPZ_ID36_REPLAY_TIMEOUT_SECONDS:-}"
LOWER_MBPS=0
COMPLETION_NSEC=0
IRQMODE=1
QUEUE_MODE=2
SUBMIT_QUEUES=1
HW_QUEUE_DEPTH=0
NATIVE_REPLAY=0
NATIVE_PREFILL=0
REPLAY_SWAPZ_FIRST=0
# This final suffix is a development-only, explicit native-prefill experiment.
# It must never become an implicit part of ordinary loaded qualification.
if [[ $# -gt 1 && ${!#} == --native-prefill ]]; then
    NATIVE_PREFILL=1
    set -- "${@:1:$(( $# - 1 ))}"
fi
# The final internal suffix controls safe replay order only.
if [[ $# -gt 1 && ${!#} == --swapz-first ]]; then
    REPLAY_SWAPZ_FIRST=1
    set -- "${@:1:$(( $# - 1 ))}"
fi
LINEAR_CALIBRATION=0
TARGET_CANDIDATE=swapz
if [[ $# -gt 1 && ${!#} == --linear-calibration ]]; then
    LINEAR_CALIBRATION=1
    TARGET_CANDIDATE=linear
    set -- "${@:1:$(( $# - 1 ))}"
fi
SHARED_PLAN=""
# Only make test supplies its freshly made immutable workload directory.
if [[ $# -ge 3 && ${@: -2:1} == --shared-plan ]]; then
    SHARED_PLAN="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
PRIVATE_FIXTURE=0
if [[ $# -gt 1 && ${!#} == --private-fixture ]]; then
    PRIVATE_FIXTURE=1
    set -- "${@:1:$(( $# - 1 ))}"
fi
# ID36 uses a shorter immutable mixed trace because it qualifies bounded
# forward progress/correctness under pressure, not throughput promotion.
if [[ $# -gt 1 && ${!#} == --resource-pressure-short ]]; then
    RESOURCE_PRESSURE_SHORT=1
    set -- "${@:1:$(( $# - 1 ))}"
fi
# Delta64 + DELTA64_SHUF8 + LZ4 is fixed on for emulated-device benchmarks.
# The module retains debug parameters, but this helper intentionally exposes no
# selector for rescue state or the qualified second-LZ4 acceleration.
# Test-only policy controls. They are accepted only from make test's private
# orchestration and remain read-only module parameters after insertion.
if [[ $# -ge 3 && ${@: -2:1} == --invalidate-cache-on-write-admit &&
      ( ${!#} == 0 || ${!#} == 1 ) ]]; then
    INVALIDATE_CACHE_ON_WRITE_ADMIT="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Tests of one lower-READ mechanism need reads that reach the device. The small
# benchmark volume fits into the read-ahead copies, so they turn it off.
if [[ $# -ge 3 && ${@: -2:1} == --read-ahead &&
      ( ${!#} == 0 || ${!#} == 1 ) ]]; then
    READ_AHEAD="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Isolated ID63 A/B control. Kread may remain enabled while only the
# zero-extra adjacent-range merge is toggled.
if [[ $# -ge 3 && ${@: -2:1} == --read-coalesce &&
      ( ${!#} == 0 || ${!#} == 1 ) ]]; then
    READ_COALESCE="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Parse the development-only hand selector before the submitter policy.
if [[ $# -ge 3 && ${@: -2:1} == --hand-records &&
      ( ${!#} == 8 || ${!#} == 16 || ${!#} == 64 ) ]]; then
    HAND_RECORDS="${!#}"
    HAND_RECORDS_EXPLICIT=1
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Development-only selector for the existing submitter-context preparation
# path. Keep the actual asynchronous preparation policy separately enabled.
if [[ $# -ge 3 && ${@: -2:1} == --submitter-prepare &&
      ( ${!#} == 0 || ${!#} == 1 ) ]]; then
    SUBMITTER_PREPARE="${!#}"
    SUBMITTER_PREPARE_EXPLICIT=1
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Explicitly permit asynchronous preparation on the QD32 medium experiment.
# Nothing about an arbitrary extra flag may authorize RAM device creation.
if [[ $# -gt 1 && ${!#} == --async-prepare ]]; then
    ASYNC_PREPARE=1
    set -- "${@:1:$(( $# - 1 ))}"
fi
# Private write-only saturation pilot. Reject arbitrary QD before privilege.
if [[ $# -ge 3 && ${@: -2:1} == --write-only-qd &&
      ( ${!#} == 1 || ${!#} == 4 || ${!#} == 8 || ${!#} == 32 ) ]]; then
    WRITE_ONLY_QD="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Matched development traces only; never replace the official wave matrix.
if [[ $# -ge 3 && ${@: -2:1} == --mixed-lanes &&
      ( ${!#} == waves || ${!#} == persistent ) ]]; then
    MIXED_LANES="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# Exact private device-model suffixes. Never permit arbitrary device
# settings to authorize privileged block creation.
if [[ $# -ge 3 && ${@: -2:1} == --completion-nsec &&
      ( ${!#} == 14000 || ${!#} == 25000 || ${!#} == 100000 ||
        ${!#} == 150000 || ${!#} == 500000 || ${!#} == 1000000 ) ]]; then
    COMPLETION_NSEC="${!#}"
    IRQMODE=2
    set -- "${@:1:$(( $# - 2 ))}"
fi
if [[ $# -ge 3 && ${@: -2:1} == --hw-queue-depth &&
      ( ${!#} == 1 || ${!#} == 4 || ${!#} == 32 || ${!#} == 64 ) ]]; then
    HW_QUEUE_DEPTH="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
if [[ $# -ge 3 && ${@: -2:1} == --submit-queues &&
      ( ${!#} == 1 || ${!#} == 4 || ${!#} == 8 ) ]]; then
    SUBMIT_QUEUES="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
if [[ $# -ge 3 && ${@: -2:1} == --lower-mbps &&
      ( ${!#} == 10 || ${!#} == 80 || ${!#} == 100 || ${!#} == 500 ||
        ${!#} == 6500 || ${!#} == 12000 ) ]]; then
    LOWER_MBPS="${!#}"
    set -- "${@:1:$(( $# - 2 ))}"
fi
# All fixed unpaced RAM models use the already available native worker engine.
# This changes the measurement engine, not trace geometry, arm order, device
# admission or the byte-exact replay oracle. Never fall back to Python silently.
case "$LOWER_MBPS:$COMPLETION_NSEC:$SUBMIT_QUEUES:$HW_QUEUE_DEPTH" in
    10:1000000:1:1|80:150000:1:64|100:500000:1:4|500:100000:1:32|6500:25000:4:64|12000:14000:4:64)
        NATIVE_REPLAY=1
        ;;
    *) echo 'BLOCKED: unsupported owned-RAM storage service envelope' >&2; exit 2 ;;
esac
if (( NATIVE_REPLAY )) && [[ ! -x build/tests/native/io-replay-native ]]; then
    echo 'BLOCKED: native replay helper missing from the validated build' >&2
    exit 2
fi
if [[ $# == 1 && $1 == --run-owned-ram-pair ]]; then
    :
elif [[ $# == 3 && $1 == --run-owned-ram-pair &&
        $2 == --profile && $3 == medium ]]; then
    PROFILE=medium
elif [[ $# == 5 && $1 == --run-owned-ram-pair &&
        $2 == --profile && $3 == medium &&
        $4 == --retain-ms && $5 == 2 ]]; then
    PROFILE=medium
    RETAIN_MS=2
elif [[ $# == 6 && $1 == --run-owned-ram-pair &&
        $2 == --profile && $3 == medium &&
        $4 == --retain-ms && ( $5 == 1 || $5 == 2 ) &&
        $6 == --unpaced ]]; then
    # Same alpha.20 source, same immutable unpaced QD32 replay:
    # isolate 1ms vs 2ms window retention without a new kernel policy.
    # Only two exact retention values are admitted before provisioning.
    PROFILE=medium
    RETAIN_MS="$5"
    RATE_MODE=unpaced
    QD=32
    WARMUP_OPS=1024
    MEASURE_OPS=16384
    IOPS=0
else
    echo 'BLOCKED: explicit owned-RAM opt-in and supported profile required' >&2
    exit 2
fi
if (( PRIVATE_FIXTURE )) && [[ -z $SHARED_PLAN ]]; then
    echo 'BLOCKED: private fixture requires an immutable shared plan' >&2
    exit 2
fi
if (( SUBMITTER_PREPARE_EXPLICIT )) &&
   (( !ASYNC_PREPARE || RESOURCE_PRESSURE_SHORT || LINEAR_CALIBRATION )); then
    echo 'BLOCKED: submitter preparation control requires an ordinary async swapz pair' >&2
    exit 2
fi
if (( HAND_RECORDS_EXPLICIT )) &&
   (( !ASYNC_PREPARE || RESOURCE_PRESSURE_SHORT || LINEAR_CALIBRATION )); then
    echo 'BLOCKED: hand threshold requires an ordinary async swapz pair' >&2
    exit 2
fi
if (( RESOURCE_PRESSURE_SHORT )); then
    [[ $RATE_MODE == unpaced && $PROFILE == medium &&
       $ASYNC_PREPARE == 1 && $WRITE_ONLY_QD == 0 ]] || {
        echo 'BLOCKED: resource-pressure short trace requires async unpaced QD32 medium profile' >&2
        exit 2
    }
    [[ $ID36_REPLAY_TIMEOUT_SECONDS == 280 ]] || {
        echo 'BLOCKED: resource-pressure replay timeout contract mismatch' >&2
        exit 2
    }
    WARMUP_OPS=128
    MEASURE_OPS=2048
    IOPS=0
    # Under memory.high, the Python QD-wave dispatcher creates one Future
    # and WorkItem per I/O; per-wave allocation can be reclaim-throttled
    # for seconds while the block device itself continues to make progress.
    # Use the pre-created fixed-lane C engine for this correctness-only
    # pressure run. The immutable QD32 trace, O_DIRECT byte oracle and the
    # 280s fail-closed replay watchdog are unchanged.
    NATIVE_REPLAY=1
    [[ -x build/tests/native/io-replay-native ]] || {
        echo 'BLOCKED: ID36 allocation-bounded native replay helper missing' >&2
        exit 2
    }
fi
if (( WRITE_ONLY_QD )); then
    QD="$WRITE_ONLY_QD"
    WARMUP_OPS=256
    MEASURE_OPS=4096
    IOPS=0
    READ_PCT=0
    PACKED_READ=0
fi
if [[ -n $MIXED_LANES ]]; then
    [[ $RATE_MODE == unpaced && $PROFILE == medium &&
       $WRITE_ONLY_QD == 0 && $RESOURCE_PRESSURE_SHORT == 0 ]] || {
        echo 'BLOCKED: mixed lanes require an ordinary unpaced mixed profile' >&2
        exit 2
    }
    NATIVE_REPLAY=1
    [[ -x build/tests/native/io-replay-native ]] || {
        echo 'BLOCKED: mixed-lane native replay helper missing' >&2
        exit 2
    }
fi
if (( REPLAY_SWAPZ_FIRST )) &&
   [[ $RATE_MODE != unpaced || $PROFILE != medium ]]; then
    echo 'BLOCKED: swapz-first requires an owned unpaced QD32 profile' >&2
    exit 2
fi
if (( ASYNC_PREPARE || LOWER_MBPS || COMPLETION_NSEC )) &&
   [[ $RATE_MODE != unpaced || $PROFILE != medium ]]; then
    echo 'BLOCKED: async/rate-cap trials require an owned unpaced QD32 profile' >&2
    exit 2
fi
if (( LINEAR_CALIBRATION )) &&
   [[ $RATE_MODE != unpaced || $PROFILE != medium ||
      $RESOURCE_PRESSURE_SHORT != 0 ]]; then
    echo 'BLOCKED: linear calibration cannot substitute for product qualification' >&2
    exit 2
fi
if (( NATIVE_PREFILL )) &&
   [[ $RATE_MODE != unpaced || $PROFILE != medium ||
      $IOPS != 0 || $NATIVE_REPLAY != 1 ||
      $RESOURCE_PRESSURE_SHORT != 0 || $LINEAR_CALIBRATION != 0 ]]; then
    echo 'BLOCKED: native prefill requires ordinary unpaced owned medium native replay' >&2
    exit 2
fi
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "$ROOT/tests/tools/nullblk-identity.sh"
source "$ROOT/tests/tools/swap-inventory.sh"
cd "$ROOT"
# Git validation is completed by the unprivileged parent before sudo.
# Privileged code must never invoke Git inside the operator checkout.
MODULE="$ROOT/build/kernel/experimental/dm-swapz.ko"
CFGBASE=/sys/kernel/config/nullb
declare -a NAMES=() CONFIGS=() DISKS=() INDEXES=() DEVS=() LOWERS=()
COUNT=0
READY_COUNT=0
OWN_MODULE=0
OWN_DM=0
RESOURCE_PROOF_CREATED=0
RESOURCE_PROOF_ID=
RESOURCE_PROOF_SHA=
QUARANTINE=0
DMNAME=""
DMUUID=""
DMDEV=""
DMKNAME=""
note() { printf '%s\n' "$*"; }
fail() { note "BLOCKED: $*" >&2; exit 1; }

# Read Linux's monotonic uptime directly without spawning a timing process.
# All timing failures remain observational; ownership and replay verdicts win.
pair_elapsed_clock_ms() {
    local uptime unused
    IFS=' ' read -r uptime unused < /proc/uptime || return 1
    [[ $uptime =~ ^([0-9]{1,10})[.]([0-9]{2})[0-9]*$ ]] || return 1
    printf '%d\n' "$((10#${BASH_REMATCH[1]} * 1000 +
                         10#${BASH_REMATCH[2]} * 10))"
}
pair_timing_boundary() {
    local completed_phase=$1 current_ms
    [[ -n ${PAIR_TIMING_START_MS:-} ]] || return 0
    current_ms="$(pair_elapsed_clock_ms)" || {
        PAIR_TIMING_START_MS=
        return 0
    }
    if (( current_ms >= PAIR_TIMING_START_MS )); then
        printf 'OWNED_PAIR_PHASE_TIMING phase=%s elapsed_ms=%d\n' \
            "$completed_phase" "$((current_ms - PAIR_TIMING_START_MS))" || :
    fi
    PAIR_TIMING_START_MS=$current_ms
}
devno() {
    local encoded major minor
    encoded="$(stat -Lc '%t:%T' "$1")" || return 1
    IFS=: read -r major minor <<< "$encoded"
    printf '%d:%d\n' "0x$major" "0x$minor"
}
settle_udev() {
    command -v udevadm >/dev/null 2>&1 &&
        udevadm settle --timeout=3 2>/dev/null || true
}
dm_open_count() {
    local opens
    opens="$(dmsetup info -c --noheadings -o open "$DMNAME" 2>/dev/null |
        tr -d '[:space:]')" || return 1
    [[ "$opens" =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' "$opens"
}
owned_ram_poll_sleep() {
    local attempt=$1
    # Probe transient udev/configfs transitions at 10ms first. Every loop
    # retains its entire original 100ms retry budget after these ten probes,
    # so a slow host cannot lose time to finish device registration/removal.
    if (( attempt < 10 )); then
        sleep 0.01
    else
        sleep 0.1
    fi
}
wait_for_retired_dm_holder_release() {
    local attempt i holder holder_name
    local retired_holder unexpected_holder
    local -a holders=()

    # After the exact owned mapper has been removed, only its own former
    # dm-X holder is allowed to linger transiently. Any different holder is
    # new/foreign ownership and must quarantine immediately.
    for (( attempt=0; attempt<40; ++attempt )); do
        retired_holder=0
        unexpected_holder=0
        for (( i=0; i<READY_COUNT; ++i )); do
            [[ -d /sys/block/${DISKS[i]}/holders ]] || continue
            shopt -s nullglob
            holders=(/sys/block/${DISKS[i]}/holders/*)
            shopt -u nullglob
            for holder in "${holders[@]}"; do
                holder_name="${holder##*/}"
                if [[ -n "$DMKNAME" && "$holder_name" == "$DMKNAME" ]]; then
                    retired_holder=1
                else
                    unexpected_holder=1
                fi
            done
        done
        (( unexpected_holder )) && return 2
        (( retired_holder == 0 )) && return 0
        settle_udev
        owned_ram_poll_sleep "$attempt"
    done
    return 1
}
remove_owned_ram_config() {
    local i="$1" attempt

    echo 0 > "${CONFIGS[i]}/power" || return 1
    settle_udev
    for (( attempt=0; attempt<40; ++attempt )); do
        [[ ! -e /sys/block/${DISKS[i]} ]] && break
        owned_ram_poll_sleep "$attempt"
        settle_udev
    done
    [[ ! -e /sys/block/${DISKS[i]} ]] || return 2
    for (( attempt=0; attempt<40; ++attempt )); do
        rmdir "${CONFIGS[i]}" 2>/dev/null && return 0
        owned_ram_poll_sleep "$attempt"
        settle_udev
    done
    return 3
}
for program in insmod rmmod modprobe dmsetup modinfo blockdev readlink \
               findmnt mountpoint mount timeout sha256sum cmp od awk grep tr \
               mkdir rmdir stat tee cat ls sleep python3 sort cp dd; do
    command -v "$program" >/dev/null || fail "missing command $program"
done
[[ $(id -u) == 0 ]] || fail "root required for isolated RAM devices"
[[ "$VALIDATED_SOURCE" =~ ^[0-9a-f]{40}$ ]] ||
    fail "unprivileged parent did not provide a validated source revision"
version="$(< src/kernel/VERSION)"
[[ "$version" =~ ^3[.]0[.]0-alpha[.][0-9]+$ ]] ||
    fail "malformed canonical swapz version"
grep -Fxq "#define SWAPZ_ALPHA_VERSION \"$version\"" build/kernel/experimental/swapz-version.h ||
    fail "staged kernel version header does not match canonical VERSION"
[[ "$(modinfo -F version "$MODULE")" == "$version" ]] ||
    fail "built swapz module version does not match canonical VERSION"
[[ -s $MODULE && $(modinfo -F vermagic "$MODULE" | awk '{print $1}') == "$(uname -r)" ]] ||
    fail "swapz module missing or running-kernel vermagic mismatch"
for file in Makefile dm-target.c codec.c authority.c engine.c codec.h \
            authority.h engine.h flush-qual.h gc-cost.h preparation-slots.h; do
    cmp -s "src/kernel/$file" "build/kernel/experimental/$file" ||
        fail "staged kernel source mismatch: $file"
done
[[ ! -d /sys/module/dm_swapz && -r /proc/swaps ]] ||
    fail "another dm_swapz loaded or swap inventory unavailable"
SESSION="$(mktemp -d "${TMPDIR:-/tmp}/swapz-benchmark.XXXXXXXX")"
PAIR_TIMING_START_MS="$(pair_elapsed_clock_ms)" || PAIR_TIMING_START_MS=
printf 'pid=%s\nsource_sha=%s\n' "$$" "$VALIDATED_SOURCE" \
    > "$SESSION/.swapz-benchmark-owner"
exec > >(tee -a "$SESSION/session.log") 2>&1
SWAPS="$(< /proc/swaps)"
printf '%s\n' "$SWAPS" > "$SESSION/.swapz-benchmark-swaps"
chmod 0600 "$SESSION/.swapz-benchmark-swaps"
SWAPS_ID="$(printf '%s
' "$SWAPS" |
    swapz_swap_inventory_identity /dev/stdin)" ||
    fail "cannot parse initial host swap identity"
SOURCE="$VALIDATED_SOURCE"
note "SOURCE_HEAD=$SOURCE MODULE_SHA256=$(sha256sum "$MODULE")"
note "BENCH_PROFILE=$PROFILE RETAIN_MS=$RETAIN_MS ASYNC_PREPARE=$ASYNC_PREPARE SUBMITTER_PREPARE=$SUBMITTER_PREPARE HAND_RECORDS=$HAND_RECORDS DELTA64_RESCUE=$DELTA64_RESCUE DELTA64_LZ4_ACCELERATION=$DELTA64_LZ4_ACCELERATION PARALLEL_READS=1 READ_COALESCE=$READ_COALESCE K1_ALLOW_AFTER_READ_BYPASS=0 INVALIDATE_CACHE_ON_WRITE_ADMIT=$INVALIDATE_CACHE_ON_WRITE_ADMIT LOWER_MBPS=$LOWER_MBPS RATE_MODE=$RATE_MODE COMPLETION_NSEC=$COMPLETION_NSEC IRQMODE=$IRQMODE QD=$QD WARMUP_OPS=$WARMUP_OPS MEASURE_OPS=$MEASURE_OPS OFFERED_IOPS=$IOPS READ_PCT=$READ_PCT WRITE_ONLY=$(( WRITE_ONLY_QD != 0 ))"
note "RUNNING_KERNEL=$(uname -r)"
note "HOST_SWAPS_BEFORE:"
note "$SWAPS"
note "EVIDENCE_DIR=$SESSION"

# If an ID36 replay has already failed, stop only this pair's verified
# pressure helper before device cleanup. This cannot turn the failed replay
# into a PASS; successful runs retain memory.high and CPU pressure through
# byte verification and teardown.
id36_release_failed_pair_pressure() {
    local pair_result=$1
    (( pair_result != 0 && RESOURCE_PRESSURE_SHORT )) || return 0
    # Early failures have no proven private barrier. Their parent owns stop.
    [[ -n ${id36_pair_dir:-} &&
       $ID36_PAIR_READY == "$id36_pair_dir/pair.ready" &&
       $ID36_PAIR_GO == "$id36_pair_dir/pair.go" &&
       -d $id36_pair_dir && ! -L $id36_pair_dir &&
       -f $ID36_PAIR_READY && ! -L $ID36_PAIR_READY &&
       ! -L $id36_pair_dir/pressure.stop ]] || return 0
    : > "$id36_pair_dir/pressure.stop" || return 1
    note 'ID36_FAILED_PAIR_PRESSURE_RELEASE=1'
}

# Never force removal: first close the exact DM UUID, then prove every RAM
# config/index/rdev/holder is still ours. Partial setup is quarantined.
cleanup() {
    local result=$? i valid=1 end_swaps current_id
    local mapper_uuid open_before_remove open_after_remove holder_rc remove_rc
    trap - EXIT HUP INT TERM
    set +e
    # Preserve the failed verdict while allowing normal owned-device cleanup
    # to run without the pressure load that already defeated the replay bound.
    id36_release_failed_pair_pressure "$result" ||
        note 'FAIL: ID36 failed-pair pressure barrier could not be released'
    # Genuine inventory changes forbid teardown. Ignore ONLY volatile
    # swap Used; path/type/size/priority must remain exactly the same.
    if ! current_id="$(swapz_swap_inventory_identity /proc/swaps)" ||
       [[ "$current_id" != "$SWAPS_ID" ]]; then
        QUARANTINE=1
        note 'QUARANTINED: host swap changed during owned pair'
    fi
    if (( OWN_DM && !QUARANTINE )); then
        mapper_uuid="$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
            tr -d '[:space:]')"
        if [[ "$mapper_uuid" != "$DMUUID" ]]; then
            QUARANTINE=1
            note 'QUARANTINED: owned DM UUID changed before teardown'
        else
            open_before_remove="$(dm_open_count)" || open_before_remove=unknown
            # A block-node reference does not prove process ownership.
            # Never signal inferred holders; normal removal may wait or fail.
            settle_udev
            if timeout --signal=TERM --kill-after=2s 10s                     dmsetup remove --retry "$DMNAME"; then
                OWN_DM=0
                settle_udev
                wait_for_retired_dm_holder_release
                holder_rc=$?
                if (( holder_rc == 1 )); then
                    QUARANTINE=1
                    note 'QUARANTINED: retired owned DM holder did not settle'
                elif (( holder_rc == 2 )); then
                    QUARANTINE=1
                    note 'QUARANTINED: unexpected holder appeared after owned DM removal'
                fi
            else
                open_after_remove="$(dm_open_count)" || open_after_remove=unknown
                QUARANTINE=1
                note "QUARANTINED: owned DM removal failed open:$open_before_remove->$open_after_remove"
            fi
        fi
    fi
    if (( COUNT != READY_COUNT )); then
        QUARANTINE=1
        note 'QUARANTINED: partially initialized RAM identity'
    elif (( COUNT == 2 && !OWN_DM && !QUARANTINE )); then
        for (( i=0; i<2; ++i )); do
            # Bash's in-process single-file substitution avoids four
            # child cat processes for every owned-disk teardown check.
            # Suppress lookup diagnostics at the enclosing condition, not
            # inside $(< path): doing so would disable Bash's fast read.
            if [[ ! ${NAMES[i]} =~ ^nullb-swapz-[a-f0-9]{16}$ ||
                  ${CONFIGS[i]} != "$CFGBASE/${NAMES[i]}" ||
                  $(< "${CONFIGS[i]}/index") != "${INDEXES[i]}" ||
                  $(< "${CONFIGS[i]}/power") != 1 ||
                  $(< "${CONFIGS[i]}/memory_backed") != 1 ||
                  $(< "/sys/block/${DISKS[i]}/dev") != "${DEVS[i]}" ||
                  $(readlink -f "/sys/dev/block/${DEVS[i]}") != "$(readlink -f "/sys/block/${DISKS[i]}")" ||
                  $(devno "${LOWERS[i]}" 2>/dev/null) != "${DEVS[i]}" ||
                  ! -d /sys/block/${DISKS[i]}/holders ||
                  -n $(ls -A "/sys/block/${DISKS[i]}/holders" 2>/dev/null) ||
                  -n $(findmnt -rn -S "${LOWERS[i]}" 2>/dev/null) ]] 2>/dev/null; then
                valid=0
            fi
        done
        if (( valid )); then
            for (( i=1; i>=0; --i )); do
                remove_owned_ram_config "$i"
                remove_rc=$?
                if (( remove_rc != 0 )); then
                    QUARANTINE=1
                    case "$remove_rc" in
                    1) note 'QUARANTINED: owned RAM power-off failed' ;;
                    2) note 'QUARANTINED: owned RAM block device did not settle after power-off' ;;
                    *) note 'QUARANTINED: owned RAM configfs removal did not settle' ;;
                    esac
                    break
                fi
            done
        else
            QUARANTINE=1
            note 'QUARANTINED: backing identity/holders changed'
        fi
    fi
    if (( OWN_MODULE && !OWN_DM && !QUARANTINE )); then
        if rmmod dm_swapz; then
            OWN_MODULE=0
        else
            QUARANTINE=1
            note 'QUARANTINED: swapz module busy'
        fi
    fi
    end_swaps="$(< /proc/swaps)"
    note "HOST_SWAPS_AFTER:"
    note "$end_swaps"
    if ! current_id="$(printf '%s
' "$end_swaps" |
            swapz_swap_inventory_identity /dev/stdin)" ||
       [[ "$current_id" != "$SWAPS_ID" ]]; then
        (( result != 0 )) || result=1
        QUARANTINE=1
        note 'FAIL: system swap identity changed'
    fi
    if (( RESOURCE_PROOF_CREATED && !QUARANTINE && !OWN_DM && !OWN_MODULE )); then
        if [[ ! -L $SESSION/.swapz-benchmark-resources &&
              $(stat -Lc '%d:%i:%u:%a:%h' "$SESSION/.swapz-benchmark-resources") == "$RESOURCE_PROOF_ID" &&
              $(sha256sum "$SESSION/.swapz-benchmark-resources") == "$RESOURCE_PROOF_SHA" ]]; then
            rm -- "$SESSION/.swapz-benchmark-resources" || QUARANTINE=1
        else
            QUARANTINE=1
            note 'QUARANTINED: RAM resource proof changed before finalization'
        fi
    fi
    if (( QUARANTINE )); then
        (( result != 0 )) || result=1
        note 'BLOCKED: retain all remaining resources for read-only investigation'
    elif (( result == 0 )); then
        note 'PASS: isolated pair and ordinary teardown'
        # The resource-pressure gate may later discard large replay inputs
        # from this exact successful, fully torn-down session. Failed or
        # quarantined sessions never receive this marker and remain intact.
        printf 'pid=%s\nsource_sha=%s\n' "$$" "$SOURCE" \
            > "$SESSION/.swapz-benchmark-complete"
    fi
    pair_timing_boundary teardown
    note "EVIDENCE=$SESSION/session.log"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if ! mountpoint -q /sys/kernel/config; then
    modprobe configfs
    mount -t configfs configfs /sys/kernel/config ||
        fail 'cannot mount configfs'
fi
if [[ ! -d $CFGBASE ]]; then
    modprobe null_blk nr_devices=0 || fail 'null_blk configfs missing'
fi
[[ -d $CFGBASE ]] || fail 'null_blk configfs missing'
NULL_MAJOR="$(awk '/^Block devices:/{ok=1;next} ok && $2=="nullb"{print $1;exit}' /proc/devices)"
[[ $NULL_MAJOR =~ ^[0-9]+$ ]] || fail 'null_blk major absent'

create_owned_ram() {
    local token name config index disk="" dev lower n path rest
    token="$(od -An -N8 -tx1 /dev/urandom | tr -d '[:space:]')"
    [[ $token =~ ^[a-f0-9]{16}$ ]] || fail 'random identity invalid'
    name="nullb-swapz-$token"
    config="$CFGBASE/$name"
    [[ ! -e $config && ! -e /dev/$name ]] || fail 'RAM identity collision'
    mkdir "$config" || fail 'cannot create RAM config'
    NAMES[COUNT]="$name"
    CONFIGS[COUNT]="$config"
    (( COUNT += 1 ))
    for attr in size blocksize memory_backed power index; do
        [[ -e "$config/$attr" ]] || fail 'missing RAM config attribute'
    done
    echo 64 > "$config/size"
    echo 4096 > "$config/blocksize"
    echo 1 > "$config/memory_backed"
    # All model parameters are applied to the newly owned RAM instance
    # BEFORE power=1, and reread afterwards. A host without timer mode
    # is BLOCKED, never silently degraded into uncapped low-latency RAM.
    for attr in mbps irqmode completion_nsec queue_mode submit_queues hw_queue_depth; do
        [[ -e "$config/$attr" ]] ||
            fail "owned RAM lacks verifiable $attr config"
    done
    echo "$LOWER_MBPS" > "$config/mbps" ||
        fail 'owned RAM rejected bandwidth cap'
    echo "$COMPLETION_NSEC" > "$config/completion_nsec" ||
        fail 'owned RAM rejected completion delay'
    echo "$IRQMODE" > "$config/irqmode" ||
        fail 'owned RAM rejected completion mode'
    echo "$QUEUE_MODE" > "$config/queue_mode" || fail 'owned RAM rejected queue mode'
    echo "$SUBMIT_QUEUES" > "$config/submit_queues" || fail 'owned RAM rejected submission queue count'
    echo "$HW_QUEUE_DEPTH" > "$config/hw_queue_depth" || fail 'owned RAM rejected hardware queue depth'
    # Bash's $(< file) keeps sysfs verification in this shell instead of
    # starting a separate cat process for every attribute in each RAM pair.
    [[ $(< "$config/mbps") == "$LOWER_MBPS" &&
       $(< "$config/completion_nsec") == "$COMPLETION_NSEC" &&
       $(< "$config/irqmode") == "$IRQMODE" &&
       $(< "$config/queue_mode") == "$QUEUE_MODE" &&
       $(< "$config/submit_queues") == "$SUBMIT_QUEUES" &&
       $(< "$config/hw_queue_depth") == "$HW_QUEUE_DEPTH" ]] ||
        fail 'owned RAM storage-model settings differ from request'
    echo 1 > "$config/power"
    [[ $(< "$config/memory_backed") == 1 && $(< "$config/power") == 1 ]] ||
        fail 'RAM backing is not active'
    [[ $(< "$config/mbps") == "$LOWER_MBPS" &&
       $(< "$config/completion_nsec") == "$COMPLETION_NSEC" &&
       $(< "$config/irqmode") == "$IRQMODE" &&
       $(< "$config/queue_mode") == "$QUEUE_MODE" &&
       $(< "$config/submit_queues") == "$SUBMIT_QUEUES" &&
       $(< "$config/hw_queue_depth") == "$HW_QUEUE_DEPTH" ]] ||
        fail 'owned RAM powered model settings mismatch'
    index="$(< "$config/index")"
    [[ $index =~ ^(0|[1-9][0-9]*)$ ]] || fail 'configfs index invalid'
    for (( n=0; n<60; ++n )); do
        disk="$(swapz_resolve_owned_disk "$name" "$index" /sys/block)" && break
        owned_ram_poll_sleep "$n"
    done
    [[ -n $disk ]] || fail 'owned disk absent or ambiguous'
    dev="$(< "/sys/block/$disk/dev")"
    [[ $dev == "$NULL_MAJOR:$index" &&
       $(readlink -f "/sys/dev/block/$dev") == "$(readlink -f "/sys/block/$disk")" ]] ||
        fail 'RAM registered driver/index identity mismatch'
    lower="/dev/$disk"
    for (( n=0; n<60; ++n )); do
        [[ -b $lower ]] && break
        owned_ram_poll_sleep "$n"
    done
    [[ -b $lower && $(devno "$lower") == "$dev" &&
       $(blockdev --getsize64 "$lower") == 67108864 ]] ||
        fail 'RAM block node or size unexpected'
    [[ -d /sys/block/$disk/holders &&
       -z $(ls -A "/sys/block/$disk/holders") &&
       -z $(findmnt -rn -S "$lower") ]] || fail 'owned RAM lower in use'
    while read -r path rest; do
        [[ $path == Filename || ! -e $path ]] && continue
        [[ $(devno "$path") != "$dev" ]] || fail 'owned lower is active swap'
    done < /proc/swaps
    DISKS[COUNT-1]="$disk"
    INDEXES[COUNT-1]="$index"
    DEVS[COUNT-1]="$dev"
    LOWERS[COUNT-1]="$lower"
    (( READY_COUNT += 1 ))
    note "OWNED_RAM[$((COUNT-1))]=$lower DEVICE=$dev"
}
create_owned_ram  # bare uncompressed
create_owned_ram  # swapz backing, separate device
[[ ${DEVS[0]} != "${DEVS[1]}" ]] || fail 'pair backed by same RAM device'
note "PASS_RAM_MODEL_LOWER_MBPS=$LOWER_MBPS COMPLETION_NSEC=$COMPLETION_NSEC IRQMODE=$IRQMODE QUEUE_MODE=$QUEUE_MODE SUBMIT_QUEUES=$SUBMIT_QUEUES HW_QUEUE_DEPTH=$HW_QUEUE_DEPTH"
if (( RESOURCE_PRESSURE_SHORT )); then
    id36_pair_dir="${ID36_PAIR_READY%/*}"
    [[ -n $ID36_PAIR_READY && -n $ID36_PAIR_GO &&
       $ID36_PAIR_READY == "$id36_pair_dir/pair.ready" &&
       $ID36_PAIR_GO == "$id36_pair_dir/pair.go" &&
       $ID36_PAIR_STOP == "$id36_pair_dir/pressure.stop" &&
       -d $id36_pair_dir && ! -L $id36_pair_dir ]] ||
        fail 'ID36 start barrier is not an owned private directory'
    [[ -n $ID36_CGROUP &&
       $ID36_CGROUP == /sys/fs/cgroup/swapz-id36-* &&
       -d $ID36_CGROUP && ! -L $ID36_CGROUP &&
       -w $ID36_CGROUP/cgroup.procs ]] ||
        fail 'ID36 cgroup handoff is not an owned writable cgroup'
    for lower in "${LOWERS[@]}"; do
        dd if=/dev/zero of="$lower" bs=1M count=64 oflag=direct status=none ||
            fail 'ID36 null_blk backing prewarm failed'
    done
    note 'PASS_ID36_NULLBLK_PREWARM=devices:2 bytes:134217728'
    # Allocate/fault the lower backing before entering the constrained cgroup.
    # All later target construction, replay and teardown inherit this cgroup.
    printf '%s\n' "$$" > "$ID36_CGROUP/cgroup.procs" ||
        fail 'ID36 pair could not enter pressure cgroup'
    grep -Fxq "$$" "$ID36_CGROUP/cgroup.procs" ||
        fail 'ID36 pair cgroup migration was not observable'
    note "PASS_ID36_PAIR_CGROUP=pid:$$"
    printf 'pid=%s\n' "$$" > "$ID36_PAIR_READY"
    # Keep the pre-pressure cgroup membership exact while the parent prepares
    # the pressure helper. Polling with external sleep would briefly add a
    # second PID to this cgroup and look like foreign ownership. The parent
    # resumes this exact shell through a pidfd after verifying its identity.
    kill -STOP "$$"
    [[ -e $ID36_PAIR_GO ]] ||
        fail 'ID36 pressure barrier was cancelled before release'
fi
modprobe dm_mod
if (( !LINEAR_CALIBRATION )); then
modprobe lz4_compress || fail "kernel LZ4 compressor unavailable"
insmod "$MODULE" "async_prepare=$ASYNC_PREPARE" \
    "submitter_prepare=$SUBMITTER_PREPARE" \
    "work_conserving_hand_records=$HAND_RECORDS" \
    "read_coalesce=$READ_COALESCE" \
    "read_ahead=$READ_AHEAD" \
    "invalidate_cache_on_write_admit=$INVALIDATE_CACHE_ON_WRITE_ADMIT" ||
    fail 'swapz module insertion rejected'
OWN_MODULE=1
[[ $(< /sys/module/dm_swapz/parameters/read_ahead) == "$( (( READ_AHEAD )) && echo Y || echo N)" ]] ||
    fail 'loaded swapz read-ahead policy does not match selected benchmark arm'
dmsetup targets | grep -Eq '^swapz[[:space:]]' ||
    fail 'swapz target registration missing'
fi
token="$(od -An -N8 -tx1 /dev/urandom | tr -d '[:space:]')"
[[ $token =~ ^[a-f0-9]{16}$ ]] || fail 'mapper token invalid'
DMNAME="swapz-demo-$token"
DMUUID="SWAPZ-TEST-$token"
[[ ! -e /dev/mapper/$DMNAME ]] || fail 'DM name collision'
# 4MiB upper (1024 pages), verify=0, gc_policy=2, lower_bulk=1,
# both diagnostic fault knobs disabled.
# The explicit ninth policy field is 0 for default/control trials.
# Retained unpaced sessions permit --retain-ms 1 OR 2; only the original
# paced candidate permits 2. Both are pinned above before any setup.
target_table="0 8192 swapz ${LOWERS[1]} 0 64 0 2 0 1 0 $RETAIN_MS"
if (( LINEAR_CALIBRATION )); then
    target_table="0 8192 linear ${DEVS[1]} 0"
    PACKED_READ=0
    note 'CALIBRATION_ONLY=dm-linear; no swapz or unavoidable-DM-overhead claim'
fi
if ! dmsetup create "$DMNAME" --uuid "$DMUUID" \
    --table "$target_table"; then
    if [[ $(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
             tr -d '[:space:]') == "$DMUUID" ]]; then
        OWN_DM=1
    else
        QUARANTINE=1
    fi
    fail 'swapz DM creation failed'
fi
OWN_DM=1
[[ $(dmsetup info -c --noheadings -o uuid "$DMNAME" |
      tr -d '[:space:]') == "$DMUUID" ]] || fail 'owned DM UUID mismatch'
if (( !LINEAR_CALIBRATION )); then
# Capture the freshly created, UUID-verified target once before replay starts.
# Preserve every fixed-policy check against a consistent read-only snapshot.
# Do not repeat dmsetup status subprocesses in every fresh owned pair.
owned_dm_status="$(dmsetup status "$DMNAME")" ||
    fail 'owned DM target status unavailable'
check_owned_dm_status() {
    local expected_pattern=$1 failure_message=$2
    [[ $owned_dm_status =~ $expected_pattern ]] ||
        fail "$failure_message"
}
check_owned_dm_status "(^|[[:space:]])retain_ms=$RETAIN_MS([[:space:]]|$)" \
    'unexpected swapz retained policy after owned DM creation'
check_owned_dm_status '(^|[[:space:]])lz4_acceleration=1([[:space:]]|$)' \
    'loaded target ordinary LZ4 policy is not fixed at acceleration 1'
check_owned_dm_status "(^|[[:space:]])delta64_lz4_acceleration=$DELTA64_LZ4_ACCELERATION([[:space:]]|$)" \
    'loaded target delta64 second-LZ4 acceleration mismatch'
check_owned_dm_status '(^|[[:space:]])write_pipeline_depth=1([[:space:]]|$)' \
    'loaded target lower-WRITE pipeline depth is not fixed at one'
check_owned_dm_status "(^|[[:space:]])async_prepare=$ASYNC_PREPARE([[:space:]]|$)" \
    'loaded swapz async preparation does not match selected benchmark arm'
expected_submitter_prepare=$(( ASYNC_PREPARE && SUBMITTER_PREPARE ))
check_owned_dm_status "(^|[[:space:]])submitter_prepare=$expected_submitter_prepare([[:space:]]|$)" \
    'loaded swapz submitter preparation does not match selected benchmark arm'
    check_owned_dm_status "(^|[[:space:]])work_conserving_hand_records=$HAND_RECORDS([[:space:]]|$)" \
    'loaded swapz hand threshold does not match selected benchmark arm'
check_owned_dm_status "(^|[[:space:]])delta64_rescue=$DELTA64_RESCUE([[:space:]]|$)" \
    'loaded swapz delta64 rescue is not the required production default'
expected_delta64_workers=$ASYNC_PREPARE
check_owned_dm_status "(^|[[:space:]])delta64_prepare_workers=$expected_delta64_workers([[:space:]]|$)" \
    'loaded swapz delta64 preparation width does not match selected arm'
check_owned_dm_status "(^|[[:space:]])guard_inflight_zero_shrink=0([[:space:]]|$)" \
    'retired ID64 compatibility token must remain zero'
check_owned_dm_status "(^|[[:space:]])packed_placement=1([[:space:]]|$)" \
    'loaded swapz packed-placement invariant is not canonical'
check_owned_dm_status "(^|[[:space:]])logical_open_balance=0([[:space:]]|$)" \
    'logical-open balance must remain off in placement A/B'
expected_grouping=1
expected_coalescing=$READ_COALESCE
expected_parallel=1
check_owned_dm_status "(^|[[:space:]])read_grouping_enabled=$expected_grouping([[:space:]]|$)" \
    'loaded swapz read-grouping gate does not match selected benchmark arm'
check_owned_dm_status "(^|[[:space:]])read_coalescing_enabled=$expected_coalescing([[:space:]]|$)" \
    'loaded swapz read-coalescing gate does not match selected benchmark arm'
check_owned_dm_status '(^|[[:space:]])read_coalesce_max_blocks=8([[:space:]]|$)' \
    'loaded swapz READ coalescing cap is not fixed at eight blocks'
check_owned_dm_status '(^|[[:space:]])k1_allow_after_read_bypass=0([[:space:]]|$)' \
    'retired K=1 read-bypass override compatibility token is not zero'
check_owned_dm_status "(^|[[:space:]])invalidate_cache_on_write_admit=$INVALIDATE_CACHE_ON_WRITE_ADMIT([[:space:]]|$)" \
    'loaded swapz write-admission cache policy does not match selected benchmark arm'
check_owned_dm_status "(^|[[:space:]])parallel_reads_enabled=$expected_parallel([[:space:]]|$)" \
    'loaded swapz independent lower-READ fan-out gate does not match selected benchmark arm'
fi
dmsetup deps -o devname "$DMNAME" | grep -Fq "${DISKS[1]}" ||
    fail 'owned DM backing dependency mismatch'
for (( n=0; n<60; ++n )); do
    [[ -b /dev/mapper/$DMNAME ]] && break
    owned_ram_poll_sleep "$n"
done
[[ -b /dev/mapper/$DMNAME ]] || fail 'owned DM block node missing'
DMDEV="$(devno "/dev/mapper/$DMNAME")"
dm_sysfs="$(readlink -f "/sys/dev/block/$DMDEV")"
DMKNAME="${dm_sysfs##*/}"
[[ "$DMKNAME" =~ ^dm-[0-9]+$ ]] ||
    fail 'owned DM kernel identity is ambiguous'
# Persist exact creation proofs while this process still owns the creation
# flags, before replay can be interrupted. Legacy PID/source-only records
# never acquire this authority retroactively.
(( OWN_DM && COUNT == 2 && READY_COUNT == 2 )) || fail 'RAM creation proof incomplete'
python3 -I -B tests/tools/owned-ram-resources.py record \
    "$SESSION" "$$" "$SOURCE" "$DMNAME" "$DMUUID" "$OWN_MODULE" \
    "$(modinfo -F swapz_build_source_sha "$MODULE")" \
    "${NAMES[@]}" || fail 'cannot persist owned RAM creation proof'
RESOURCE_PROOF_ID="$(stat -Lc '%d:%i:%u:%a:%h' "$SESSION/.swapz-benchmark-resources")" ||
    fail 'cannot pin owned RAM resource proof'
RESOURCE_PROOF_CREATED=1
RESOURCE_PROOF_SHA="$(sha256sum "$SESSION/.swapz-benchmark-resources")" ||
    fail 'cannot bind owned RAM resource proof bytes'
pair_timing_boundary setup
FIXTURE_PATH="$SESSION/fixture.bin"
if [[ -n $SHARED_PLAN ]]; then
    plan_dir="$SHARED_PLAN/plan"
    if [[ -n $MIXED_LANES ]]; then
        plan_dir="$SHARED_PLAN/plan-mixed-lanes-$MIXED_LANES"
    fi
    if (( RESOURCE_PRESSURE_SHORT )); then
        plan_dir="$SHARED_PLAN/plan-id36"
    fi
    if (( WRITE_ONLY_QD )); then
        plan_dir="$SHARED_PLAN/plan-write-qd$QD"
    fi
    [[ $SHARED_PLAN == "$ROOT/build/tests/benchmark-plan."* &&
       -d $SHARED_PLAN && ! -L $SHARED_PLAN &&
       -f $SHARED_PLAN/fixture.bin && ! -L $SHARED_PLAN/fixture.bin &&
       -f $SHARED_PLAN/fixture.json && ! -L $SHARED_PLAN/fixture.json &&
       -d $plan_dir && ! -L $plan_dir &&
       -f $plan_dir/trace.jsonl &&
       -f $plan_dir/manifest.json ]] ||
        fail 'shared immutable replay plan missing or outside owned build root'
    mkdir -p "$SESSION/plan"
    cp -- "$SHARED_PLAN/fixture.json" "$SESSION/fixture.json"
    # Preserve the original immutable snapshot semantics without letting a
    # generic copy process read representative bytes outside the privacy gate.
    private_copy_args=()
    (( PRIVATE_FIXTURE )) && private_copy_args+=(--private)
    # The copy helper already loads the fixture's privacy metadata. Ask it
    # to classify the snapshotted manifest too, avoiding a second interpreter.
    fixture_class="$(python3 -B tests/runtime/benchmark/private_memory.py copy-fixture \
        --source "$SHARED_PLAN/fixture.bin" \
        --destination "$SESSION/fixture.bin" \
        --report-all-raw "${private_copy_args[@]}")" ||
        fail 'fixture snapshot or content classification failed'
    case "$fixture_class" in
        ALL_RAW_FIXTURE=0) ;;
        ALL_RAW_FIXTURE=1)
            # All-RAW pages have no packed representation to qualify; the
            # complete image and mixed trace still receive their exact oracle.
            PACKED_READ=0
            note 'PACKED_READ_OMITTED=all_raw_fixture'
            ;;
        *) fail 'fixture copy emitted invalid content classification' ;;
    esac
    FIXTURE_PATH="$SESSION/fixture.bin"
    (( PRIVATE_FIXTURE )) && export SWAPZ_PRIVATE_FIXTURE=1
    cp -- "$plan_dir/trace.jsonl" "$SESSION/plan/trace.jsonl"
    cp -- "$plan_dir/manifest.json" "$SESSION/plan/manifest.json"
    # Cache is optional for legacy and other plans. Never follow a linked
    # cache or allow a substituted nonregular artifact into the owned session.
    # Each arm still validates JSONL, the SHA-bound binary and every event.
    if [[ -e $plan_dir/native-plan.bin || -L $plan_dir/native-plan.bin ]]; then
        [[ -f $plan_dir/native-plan.bin && ! -L $plan_dir/native-plan.bin ]] ||
            fail 'shared native plan cache is unsafe'
        cp -- "$plan_dir/native-plan.bin" "$SESSION/plan/native-plan.bin" ||
            fail 'cannot snapshot shared native plan cache'
    fi
    note 'IMMUTABLE_PLAN_REUSED=1'
else
if [[ $PROFILE == medium ]]; then
    python3 -B tests/runtime/benchmark/anon-page-fixture.py \
        --output-prefix "$SESSION/fixture" --pages 128 \
        --seed 0x51a0a9 --weights medium=100
    # Reject the fixture before any replay unless actual host liblz4
    # outputs meet the predeclared medium nonzero-page size range.
    python3 -B - "$SESSION/fixture.json" <<'PY'
import json
import sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
assert manifest["pages"] == 128
assert manifest["profile_pages"] == {"medium": 128}
assert manifest["lz4_size_buckets"] == {"2049_3072": 128}
assert manifest["raw_pages"] == 0
assert 2049 <= manifest["lz4_min_accepted_payload_bytes"] <= manifest["lz4_max_accepted_payload_bytes"] <= 2200
assert 128 * 2049 <= manifest["lz4_accepted_payload_bytes"] <= 128 * 2200
print("MEDIUM_FIXTURE_MEASURED_LZ4_BYTES=" +
      str(manifest["lz4_accepted_payload_bytes"]))
PY
else
    python3 -B tests/runtime/benchmark/anon-page-fixture.py \
        --output-prefix "$SESSION/fixture" --pages 128 --seed 0x51a0a9
fi
prepare_replay_args=()
(( WRITE_ONLY_QD )) &&
    prepare_replay_args+=(--sustained-write)
[[ -n $MIXED_LANES ]] &&
    prepare_replay_args+=(--mixed-lanes "$MIXED_LANES")
python3 -B tests/runtime/benchmark/io-replay.py prepare \
    --fixture "$FIXTURE_PATH" --output-dir "$SESSION/plan" \
    --logical-pages 1024 --writer-pages 256 --reader-start 512 \
    --reader-pages 256 --qd "$QD" --read-pct "$READ_PCT" \
    --warmup-ops "$WARMUP_OPS" --measure-ops "$MEASURE_OPS" --iops "$IOPS" \
    "${prepare_replay_args[@]}"
fi
if [[ -n $MIXED_LANES ]]; then
    python3 -B - "$SESSION/plan/manifest.json" "$MIXED_LANES" <<'PYLANES'
import json
import sys
from pathlib import Path
manifest = json.loads(Path(sys.argv[1]).read_text())
expected = "persistent-mixed" if sys.argv[2] == "persistent" else "lane-mixed-waves"
if (manifest.get("replay_mode") != expected or manifest.get("qd") != 32 or
        manifest.get("iops") != 0 or manifest.get("layout") != "disjoint"):
    raise SystemExit("FAIL: mixed-lane shared plan policy mismatch")
PYLANES
fi
note "SWAPZ_STATUS_BEFORE=$(dmsetup status "$DMNAME")"
PACKED_ARGS=()
(( PACKED_READ )) && PACKED_ARGS+=(--packed-read)
REPLAY_ARGS=()
if (( NATIVE_REPLAY )); then
    REPLAY_ARGS+=(--native-replay)
    note 'REPLAY_ENGINE=native-c'
else
    note 'REPLAY_ENGINE=python-threaded'
fi
if (( NATIVE_PREFILL )); then
    REPLAY_ARGS+=(--native-prefill)
    note 'PREFILL_ENGINE=native-c-opt-in'
else
    note 'PREFILL_ENGINE=python-default'
fi
REPLAY_TIMEOUT=120s
if (( RESOURCE_PRESSURE_SHORT )); then
    REPLAY_TIMEOUT="${ID36_REPLAY_TIMEOUT_SECONDS}s"
    REPLAY_ARGS+=(--allocation-bounded-packed-read)
fi
replay_off() {
    local rc

    if timeout --signal=TERM --kill-after=5s "$REPLAY_TIMEOUT" python3 -B \
        tests/runtime/benchmark/io-replay.py run \
        --fixture "$FIXTURE_PATH" \
        --trace "$SESSION/plan/trace.jsonl" \
        --manifest "$SESSION/plan/manifest.json" \
        --candidate off --source-sha "$SOURCE" \
        --device "${LOWERS[0]}" --result "$SESSION/off.json" \
        "${PACKED_ARGS[@]}" "${REPLAY_ARGS[@]}" \
        --owned-nullblk-name "${NAMES[0]}" \
        --expected-dev "${DEVS[0]}" --expected-lower-dev "${DEVS[0]}"; then
        return 0
    else
        rc=$?
    fi
    (( rc == 124 || rc == 137 )) &&
        fail 'uncompressed replay exceeded bounded timeout'
    return "$rc"
}
replay_swapz() {
    local rc

    if timeout --signal=TERM --kill-after=5s "$REPLAY_TIMEOUT" python3 -B \
        tests/runtime/benchmark/io-replay.py run \
        --fixture "$FIXTURE_PATH" \
        --trace "$SESSION/plan/trace.jsonl" \
        --manifest "$SESSION/plan/manifest.json" \
        --candidate "$TARGET_CANDIDATE" --source-sha "$SOURCE" \
        --device "/dev/mapper/$DMNAME" --result "$SESSION/swapz.json" \
        "${PACKED_ARGS[@]}" "${REPLAY_ARGS[@]}" \
        --owned-nullblk-name "${NAMES[1]}" \
        --expected-dev "$DMDEV" --expected-lower-dev "${DEVS[1]}" \
        --expected-dm-uuid "$DMUUID"; then
        return 0
    else
        rc=$?
    fi
    (( rc == 124 || rc == 137 )) &&
        fail 'swapz replay exceeded bounded timeout'
    return "$rc"
}
pair_timing_boundary fixture
if (( REPLAY_SWAPZ_FIRST )); then
    note 'REPLAY_ORDER=swapz-first'
    replay_swapz
    replay_off
else
    note 'REPLAY_ORDER=off-first'
    replay_off
    replay_swapz
fi
pair_timing_boundary replay
swapz_status_after="$(dmsetup status "$DMNAME")"
note "SWAPZ_STATUS_AFTER=$swapz_status_after"
if (( !LINEAR_CALIBRATION )); then
# Delta64 rescue is required even when ordinary content produces no adoption.
[[ "$swapz_status_after" =~ delta64_prepare_active_max=([0-9]+) ]] ||
    fail 'delta64 status did not expose preparation concurrency'
active_max=${BASH_REMATCH[1]}
(( active_max <= expected_delta64_workers )) ||
    fail 'delta64 preparation exceeded configured concurrency'
# ID150 async preparation activity gate: background producer overlap is not
# submitter-context preparation. Require real work on at least one path without
# misreporting producer-only overlap as a property of submitter preparation.
if (( ASYNC_PREPARE && !WRITE_ONLY_QD )); then
    [[ "$swapz_status_after" =~ prep_lower_write_overlap_starts=([0-9]+) ]] ||
        fail 'loaded swapz did not expose background preparation overlap'
    producer_lower_write_overlap="${BASH_REMATCH[1]}"
    [[ "$swapz_status_after" =~ submitter_prepare=([01]) ]] ||
        fail 'loaded swapz did not expose submitter preparation policy'
    submitter_enabled="${BASH_REMATCH[1]}"
    [[ "$swapz_status_after" =~ submitter_prepare_claims=([0-9]+) ]] ||
        fail 'loaded swapz did not expose submitter preparation claims'
    submitter_claims="${BASH_REMATCH[1]}"
    [[ "$swapz_status_after" =~ submitter_prepare_pages=([0-9]+) ]] ||
        fail 'loaded swapz did not expose completed submitter preparation'
    submitter_pages="${BASH_REMATCH[1]}"
    [[ "$swapz_status_after" =~ submitter_prepare_active=([0-9]+) ]] ||
        fail 'loaded swapz did not expose active submitter ownership'
    submitter_active="${BASH_REMATCH[1]}"
    if ! (( submitter_active == 0 && submitter_pages <= submitter_claims &&
            (!submitter_pages || submitter_enabled) &&
            (producer_lower_write_overlap > 0 ||
             (submitter_enabled && submitter_pages > 0)) )); then
        fail "async preparation activity mismatch: producer_lower_write_overlap=$producer_lower_write_overlap submitter_enabled=$submitter_enabled claims=$submitter_claims pages=$submitter_pages active=$submitter_active"
    fi
    note "PASS_ASYNC_PREPARATION_ACTIVITY=producer_lower_write_overlap:$producer_lower_write_overlap submitter_pages:$submitter_pages"
fi
fi
COMPARE_ARGS=()
(( LINEAR_CALIBRATION )) && COMPARE_ARGS+=(--linear-calibration)
python3 -B tests/runtime/benchmark/io-replay.py compare \
    "${COMPARE_ARGS[@]}" \
    --reports "$SESSION/off.json" "$SESSION/swapz.json" |
    tee "$SESSION/pair.json" || fail 'pair verification rejected'
pair_timing_boundary verification
note 'PASS: bounded owned-RAM same-work pilot; not physical SD, full-card, real-swap or sustained qualification'
