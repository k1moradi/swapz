#!/usr/bin/env bash
# Ephemeral deployment of the exact swapz module onto a NEW, RAM-backed null_blk.
# NEVER alter current swap, unrelated DM mappings or physical storage.
set -Eeuo pipefail
umask 077
VALIDATED_SOURCE=""
MAX_BOUNDARY_PROBE=0
GC_RECOVERY_FAULT_PROBE=0
if [[ ( $# == 2 || $# == 3 ) &&
      ${1:-} == --validated-source &&
      ${2:-} =~ ^[0-9a-f]{40}$ ]]; then
    VALIDATED_SOURCE="$2"
    case "${3:-}" in
        "") ;;
        --max-boundary-probe) MAX_BOUNDARY_PROBE=1 ;;
        --gc-recovery-fault-probe) GC_RECOVERY_FAULT_PROBE=1 ;;
        *)
            printf '%s\n' 'BLOCKED: unsupported owned null_blk probe mode' >&2
            exit 2
            ;;
    esac
else
    printf '%s\n' \
        'BLOCKED: validated source revision and optional owned probe required' >&2
    exit 2
fi
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
source "$ROOT/tests/tools/nullblk-identity.sh"
source "$ROOT/tests/tools/quiet-lower-io.sh"
source "$ROOT/tests/tools/swap-inventory.sh"
cd "$ROOT"
# Git validation is completed by the unprivileged parent before sudo.
# Privileged code must never invoke Git inside the operator checkout.
MODULE="$ROOT/build/kernel/experimental/dm-swapz.ko"
ORACLE="$ROOT/build/tests/device-roundtrip"
WRITE_PROBE="$ROOT/build/tests/direct-write-probe"
READ_PROBE="$ROOT/build/tests/direct-read-probe"
CONFIG=""
CONFIGNAME=""
DISK=""
DEVNO=""
INDEX=""
LOWER=""
DMNAME=""
UUID=""
OWN_NULL=0
OWN_DM=0
OWN_MODULE=0
QUARANTINE=0
SUSPENDED=0
SESSION_BOOT_ID=""
BOOT_ID_PRODUCER_PHASE="session_capture"
BOOT_ID_PRODUCER_OBSERVED="withheld"
fail() { echo "BLOCKED: $*" >&2; exit 1; }
note() { printf '%s\n' "$*"; }
status_u64() {
    local line="$1" key="$2"
    [[ $line =~ (^|[[:space:]])${key}=([0-9]+)($|[[:space:]]) ]] ||
        return 1
    printf '%s\n' "${BASH_REMATCH[2]}"
}

# Report the kernel's exact Device Mapper refusal during a failed owned
# constructor, rather than asking the operator to inspect journalctl later.
# This is read-only and fail-only; a missing kernel log is never treated as PASS.
swapz_dm_constructor_kernel_reason() {
    local since_epoch="$1" kernel_reason=""
    if command -v journalctl >/dev/null 2>&1; then
        kernel_reason="$(journalctl -k -b --since="@$since_epoch" \
            --no-pager -o cat 2>/dev/null |
            grep -E 'device-mapper: table:.*: swapz:' | tail -n 1)" ||
            kernel_reason=""
    fi
    if [[ -z "$kernel_reason" ]] && command -v dmesg >/dev/null 2>&1; then
        kernel_reason="$(dmesg --notime --since \
            "$(date -d "@$since_epoch" '+%Y-%m-%d %H:%M:%S')" 2>/dev/null |
            grep -E 'device-mapper: table:.*: swapz:' | tail -n 1)" ||
            kernel_reason=""
    fi
    if [[ -n "$kernel_reason" ]]; then
        # Drop the unrelated DM table/device prefix so the original kernel
        # refusal remains visible in the bounded make-test failure summary.
        kernel_reason="${kernel_reason##*swapz: }"
        printf '%.350s' "$kernel_reason"
    else
        printf '%s' 'kernel-refusal-unavailable'
    fi
}

# The kernel boot identity is the only authority for this execution marker.
# Read exactly one 36-byte lowercase UUID plus newline, with at most one
# extra byte to reject duplicate/extended records without unbounded input.
swapz_read_session_boot_id() {
    local boot_identity_path="$1" boot_identity_fd boot_record="" extra_byte=""
    local boot_identity=""
    BOOT_ID_READ=""
    BOOT_ID_OBSERVED_CATEGORY="missing"
    if ! { exec {boot_identity_fd}< "$boot_identity_path"; } 2>/dev/null; then
        return 1
    fi
    if ! IFS= read -r -N 37 boot_record <&"$boot_identity_fd"; then
        [[ -n "$boot_record" ]] && BOOT_ID_OBSERVED_CATEGORY="malformed"
    elif IFS= read -r -N 1 extra_byte <&"$boot_identity_fd"; then
        BOOT_ID_OBSERVED_CATEGORY="duplicate_or_extra"
    else
        boot_identity="${boot_record%$'\n'}"
        if [[ "$boot_record" == "$boot_identity"$'\n' &&
              "$boot_identity" =~ ^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$ ]]; then
            BOOT_ID_READ="$boot_identity"
            BOOT_ID_OBSERVED_CATEGORY="valid"
        else
            BOOT_ID_OBSERVED_CATEGORY="malformed"
        fi
    fi
    exec {boot_identity_fd}<&-
    [[ "$BOOT_ID_OBSERVED_CATEGORY" == valid ]]
}

# A repeated dmsetup remove/create can reassign the DM minor while udev is
# still updating /dev/mapper. Before ANY owned I/O, prove that the actual
# block node's major:minor resolves to this phase's exact DM UUID and name.
# Checking dmsetup's name alone does not authenticate the path opened by dd.
swapz_owned_node_poll_sleep() {
    local attempt=$1
    # A fast 10ms probe avoids the fixed 100ms startup penalty. Retain all
    # fifty original 100ms attempts after the first ten, including on slow
    # hosts where udev/configfs publication genuinely takes longer.
    if (( attempt <= 10 )); then
        sleep 0.01
    else
        sleep 0.1
    fi
}

swapz_verify_owned_dm_node() {
    local mapper_node="/dev/mapper/$DMNAME"
    local node_hex node_major node_minor node_dev
    local sysfs_device

    if command -v udevadm >/dev/null 2>&1; then
        udevadm settle --timeout=10 ||
            fail "udev queue did not settle before owned DM node verification"
    fi
    [[ -b "$mapper_node" ]] ||
        fail "owned DM block node is absent: $DMNAME"
    node_hex="$(stat -Lc '%t:%T' "$mapper_node")" ||
        fail "cannot stat owned DM block node"
    IFS=: read -r node_major node_minor <<< "$node_hex"
    [[ "$node_major" =~ ^[[:xdigit:]]+$ &&
       "$node_minor" =~ ^[[:xdigit:]]+$ ]] ||
        fail "owned DM block node has invalid major:minor"
    printf -v node_dev '%d:%d' "0x$node_major" "0x$node_minor"
    sysfs_device="/sys/dev/block/$node_dev/dm"
    [[ -r "$sysfs_device/uuid" && -r "$sysfs_device/name" &&
       "$(< "$sysfs_device/uuid")" == "$UUID" &&
       "$(< "$sysfs_device/name")" == "$DMNAME" ]] ||
        fail "owned DM node points to a different mapping: $DMNAME"
}

# The synthetic READ-fault mapper has a one-shot pre-submission failure
# armed at creation. After pending udev node updates settle, restore only its
# missing dedicated /dev/mapper entry. Never replace an occupied path or
# change another mapper. The ordinary identity verifier still decides.
swapz_publish_read_fault_node() {
    local mapper_node="/dev/mapper/$DMNAME"

    if command -v udevadm >/dev/null 2>&1; then
        udevadm settle --timeout=10 ||
            fail "udev queue did not settle before READ-fault node publication"
    fi
    if [[ ! -b "$mapper_node" ]]; then
        [[ ! -e "$mapper_node" && ! -L "$mapper_node" ]] ||
            fail "READ-fault mapper path is occupied by an unexpected node"
        dmsetup mknodes "$DMNAME" ||
            fail "cannot publish owned READ-fault mapper node"
    fi
    swapz_verify_owned_dm_node
}

for cmd in insmod rmmod modprobe dmsetup modinfo blockdev readlink \
           findmnt mountpoint mount timeout sha256sum cmp od awk grep tr \
           tee mktemp ls sleep cat id rmdir stat sort dd; do
	command -v "$cmd" >/dev/null || fail "missing required tool $cmd"
done
[[ $(id -u) == 0 ]] || fail "sudo is required for isolated module loading"
version="$(< src/kernel/VERSION)"
[[ "$version" =~ ^3[.]0[.]0-alpha[.][0-9]+$ ]] ||
    fail "malformed canonical swapz version"
grep -Fxq "#define SWAPZ_ALPHA_VERSION \"$version\"" build/kernel/experimental/swapz-version.h ||
    fail "staged kernel version header does not match canonical VERSION"
[[ "$(modinfo -F version "$MODULE")" == "$version" ]] ||
    fail "built swapz module version does not match canonical VERSION"
[[ -s "$MODULE" && -x "$ORACLE" && -x "$WRITE_PROBE" &&
   -x "$READ_PROBE" ]] ||
    fail "swapz/oracle/direct I/O probes not compiled"
[[ $(modinfo -F vermagic "$MODULE" | awk '{print $1}') == "$(uname -r)" ]] ||
	fail "swapz vermagic does not match running kernel"
for file in Makefile dm-target.c codec.c authority.c engine.c codec.h \
	    authority.h engine.h flush-qual.h gc-cost.h preparation-slots.h; do
	cmp -s "src/kernel/$file" "build/kernel/experimental/$file" ||
		fail "staged module source mismatch: $file"
done
[[ ! -d /sys/module/dm_swapz ]] ||
	fail "another dm_swapz module already loaded; do not touch it"
[[ -r /proc/swaps ]] || fail "cannot audit host swap"
SESSION="$(mktemp -d "${TMPDIR:-/tmp}/swapz-deploy.XXXXXXXX")"
# Record the exact owner/source identity before the log producer starts.
# A failed or interrupted run never publishes its matching completion marker.
if ! printf 'pid=%s\nsource_sha=%s\n' "$$" "$VALIDATED_SOURCE" \
        > "$SESSION/.swapz-deploy-owner"; then
    fail "cannot preserve private deployment ownership proof"
fi
# Keep the caller output descriptor so terminal evidence can be published only
# after the asynchronous session-log fanout has drained.
exec {SESSION_OUTPUT_FD}>&1
exec > >(tee -a "$SESSION/session.log" >&"$SESSION_OUTPUT_FD") 2>&1
SESSION_TEE_PID=$!
SOURCE_HEAD="$VALIDATED_SOURCE"
note "SOURCE_HEAD=$SOURCE_HEAD"
note "RUNNING_KERNEL=$(uname -r)"
note "MODULE_SHA256=$(sha256sum "$MODULE")"
SWAPS_BEFORE="$(< /proc/swaps)"
SWAPS_ID_BEFORE="$(printf '%s
' "$SWAPS_BEFORE" |
    swapz_swap_inventory_identity /dev/stdin)" ||
    fail "cannot parse initial host swap identity"
note "HOST_SWAPS_BEFORE:"
printf '%s\n' "$SWAPS_BEFORE"
cleanup() {
	local rc=$? current_id tee_rc=0 quarantine_failure=0 terminal_success=""
	trap - EXIT HUP INT TERM
	set +e
	# Inventory changes could make the owned mapper/lower host swap.
	# Quarantine BEFORE teardown; ordinary Used fluctuations are safe.
	if ! current_id="$(swapz_swap_inventory_identity /proc/swaps)" ||
	   [[ "$current_id" != "$SWAPS_ID_BEFORE" ]]; then
		QUARANTINE=1
		note "QUARANTINED: host swap identity changed before teardown"
	fi
	if (( OWN_DM && SUSPENDED && !QUARANTINE )); then
		if [[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
		          tr -d '[:space:]')" == "$UUID" ]] &&
		   dmsetup resume "$DMNAME" >/dev/null 2>&1; then
			SUSPENDED=0
		else
			note "QUARANTINED: suspended owned mapping could not resume"
			QUARANTINE=1
		fi
	fi
	if (( OWN_DM && !QUARANTINE )); then
		if [[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null | tr -d '[:space:]')" == "$UUID" ]]; then
			timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME"
			if [[ $? == 0 ]]; then
				OWN_DM=0
			else
				note "QUARANTINED: owned mapping still busy, not force-removing"
				QUARANTINE=1
			fi
		else
			note "QUARANTINED: mapping UUID changed, no deletion"
			QUARANTINE=1
		fi
	fi
	if (( OWN_NULL )); then
		if (( OWN_DM || QUARANTINE )); then
			note "QUARANTINED: preserving RAM lower for investigation"
		elif [[ "$CONFIGNAME" =~ ^nullb-swapz-[a-f0-9]{16}$ &&
		        "$CONFIG" == "$CFGBASE/$CONFIGNAME" &&
		        -n "$DISK" && -n "$DEVNO" && -n "$INDEX" &&
		        -d "$CONFIG" && -r "$CONFIG/index" &&
		        "$(cat "$CONFIG/index" 2>/dev/null)" == "$INDEX" &&
		        -r "/sys/block/$DISK/dev" &&
		        "$(cat "/sys/block/$DISK/dev" 2>/dev/null)" == "$DEVNO" &&
		        "$(readlink -f "/sys/dev/block/$DEVNO")" == "$(readlink -f "/sys/block/$DISK")" &&
		        "$(cat "$CONFIG/memory_backed" 2>/dev/null)" == 1 &&
		        -d "/sys/block/$DISK/holders" &&
		        -z "$(ls -A "/sys/block/$DISK/holders" 2>/dev/null)" &&
		        -z "$(findmnt -rn -S "$LOWER" 2>/dev/null)" ]]; then
			echo 0 > "$CONFIG/power" && rmdir "$CONFIG" ||
				{ note "QUARANTINED: cannot remove owned null_blk safely"; QUARANTINE=1; }
		else
			note "QUARANTINED: lower identity/holders changed"
			QUARANTINE=1
		fi
	fi
	if (( OWN_MODULE && ! QUARANTINE && ! OWN_DM )); then
		rmmod dm_swapz ||
			{ note "QUARANTINED: test module remains loaded"; QUARANTINE=1; }
	fi
	note "HOST_SWAPS_AFTER:"
	local swaps_after
	swaps_after="$(< /proc/swaps)"
	printf '%s\n' "$swaps_after"
	if ! current_id="$(printf '%s
' "$swaps_after" |
	        swapz_swap_inventory_identity /dev/stdin)" ||
	   [[ "$current_id" != "$SWAPS_ID_BEFORE" ]]; then
		note "FAIL: system swap identity changed during isolated run"
		rc=1
		QUARANTINE=1
	fi
	local expected_boot_marker="BOOT_ID=<uuid>"
	[[ -n "$SESSION_BOOT_ID" ]] && expected_boot_marker="BOOT_ID=$SESSION_BOOT_ID"
	if (( QUARANTINE )); then
		note "BLOCKED_KERNEL_DEBUG_PRODUCER phase=teardown expected=$expected_boot_marker observed=quarantined evidence_retained=yes"
		note "BLOCKED: resource retained, never forced; session log retained"
		rc=1
		quarantine_failure=1
	fi
	# Only after safe teardown can the producer attest the execution boot.
	if (( ! quarantine_failure && rc == 0 )); then
		BOOT_ID_PRODUCER_PHASE="publication_capture"
		BOOT_ID_PRODUCER_OBSERVED="withheld"
		if ! swapz_read_session_boot_id /proc/sys/kernel/random/boot_id; then
			BOOT_ID_PRODUCER_OBSERVED="$BOOT_ID_OBSERVED_CATEGORY"
			rc=1
		elif [[ "$BOOT_ID_READ" != "$SESSION_BOOT_ID" ]]; then
			BOOT_ID_PRODUCER_PHASE="publication_match"
			BOOT_ID_PRODUCER_OBSERVED="different_valid_boot"
			rc=1
		fi
	fi
	if (( rc != 0 && ! quarantine_failure )); then
		note "BLOCKED_KERNEL_DEBUG_PRODUCER phase=$BOOT_ID_PRODUCER_PHASE expected=$expected_boot_marker observed=$BOOT_ID_PRODUCER_OBSERVED evidence_retained=yes"
	fi
	if (( rc == 0 )); then
		if (( MAX_BOUNDARY_PROBE )); then
			terminal_success="PASS: loaded maximum-capacity constructor and boundary roundtrip, clean teardown"
		elif (( GC_RECOVERY_FAULT_PROBE )); then
			terminal_success="PASS: loaded GC roll-forward fault recovery, clean teardown"
		else
			terminal_success="PASS: loaded isolated swapz byte-exact I/O, clean teardown"
		fi
	elif (( ! quarantine_failure )); then
		note "FAIL: test exit $rc; safe teardown attempted"
	fi

	# The wrapper reads execution.log immediately after this helper returns.
	# Close the tee input and join the owned fanout before committing terminal
	# BOOT_ID/PASS evidence. This prevents a successful helper exit from racing
	# the validator's read of a still-incomplete execution log.
	exec 1>&- 2>&-
	wait "$SESSION_TEE_PID" || tee_rc=$?
	if (( tee_rc != 0 )); then
		rc=1
		printf '%s\n' "BLOCKED_KERNEL_DEBUG_PRODUCER phase=evidence_flush expected=$expected_boot_marker observed=retention_flush_failed evidence_retained=unknown" >&"$SESSION_OUTPUT_FD"
	elif (( rc == 0 )); then
		# First commit the terminal success and session-specific evidence locator
		# to the retained log, then publish the same complete success record to the
		# caller. Only after both writes succeed may the completion marker grant
		# future cleanup authority. A failed publication therefore remains
		# unverified and is retained.
		if ! printf 'BOOT_ID=%s\n%s\nEVIDENCE=%s/session.log\n' \
                "$SESSION_BOOT_ID" "$terminal_success" "$SESSION" >> "$SESSION/session.log"; then
			rc=1
			printf '%s\n' "BLOCKED_KERNEL_DEBUG_PRODUCER phase=evidence_commit expected=$expected_boot_marker observed=retention_write_failed evidence_retained=partial" >&"$SESSION_OUTPUT_FD"
		elif ! printf 'BOOT_ID=%s\n%s\nEVIDENCE=%s/session.log\n' \
                "$SESSION_BOOT_ID" "$terminal_success" "$SESSION" >&"$SESSION_OUTPUT_FD"; then
			rc=1
		elif ! printf 'pid=%s\nsource_sha=%s\n' "$$" "$SOURCE_HEAD" \
                > "$SESSION/.swapz-deploy-complete"; then
			rc=1
			printf '%s\n' "BLOCKED_KERNEL_DEBUG_PRODUCER phase=completion_commit expected=$expected_boot_marker observed=retention_write_failed evidence_retained=partial" >&"$SESSION_OUTPUT_FD"
		fi
	fi
	exec {SESSION_OUTPUT_FD}>&-
	exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Capture before provisioning, but do not publish until a clean owned teardown.
BOOT_ID_PRODUCER_PHASE="session_capture"
BOOT_ID_PRODUCER_OBSERVED="withheld"
if ! swapz_read_session_boot_id /proc/sys/kernel/random/boot_id; then
    BOOT_ID_PRODUCER_OBSERVED="$BOOT_ID_OBSERVED_CATEGORY"
    fail "kernel boot identity unavailable for owned session"
fi
SESSION_BOOT_ID="$BOOT_ID_READ"
BOOT_ID_PRODUCER_PHASE="owned_execution"
BOOT_ID_PRODUCER_OBSERVED="withheld"
if ! mountpoint -q /sys/kernel/config; then
	modprobe configfs
	mount -t configfs configfs /sys/kernel/config ||
		fail "could not mount configfs"
fi
CFGBASE=/sys/kernel/config/nullb
if [[ ! -d "$CFGBASE" ]]; then
	modprobe null_blk nr_devices=0 || fail "cannot load null_blk"
fi
[[ -d "$CFGBASE" ]] || fail "configfs null_blk support unavailable"
TOKEN="$(od -An -N8 -tx1 /dev/urandom | tr -d '[:space:]')"
[[ "$TOKEN" =~ ^[a-f0-9]{16}$ ]] || fail "bad random test token"
CONFIGNAME="nullb-swapz-$TOKEN"
CONFIG="$CFGBASE/$CONFIGNAME"
DMNAME="swapz-demo-$TOKEN"
UUID="SWAPZ-TEST-$TOKEN"
[[ ! -e "$CONFIG" && ! -e "/dev/mapper/$DMNAME" ]] ||
	fail "unique test identity already exists"
mkdir "$CONFIG" || fail "cannot create owned null_blk"
OWN_NULL=1
note "OWNED_CONFIG=$CONFIG UUID=$UUID"
for attr in size memory_backed blocksize power index queue_mode submit_queues hw_queue_depth discard irqmode completion_nsec; do
	[[ -e "$CONFIG/$attr" ]] || fail "missing configfs attribute $attr"
done
# Linux null_blk configfs size unit is MiB. Never use the module default!
# The maximum-boundary probe advertises the exact full-partition data geometry
# (16383 MiB after the SWZ header/segment boundary), then writes and reads only
# the first and last logical pages. Userspace discovery may first issue reads.
NULLBLK_SIZE_MIB=64
if (( MAX_BOUNDARY_PROBE )); then
	NULLBLK_SIZE_MIB=16383
elif (( GC_RECOVERY_FAULT_PROBE )); then
	NULLBLK_SIZE_MIB=5
fi
echo "$NULLBLK_SIZE_MIB" > "$CONFIG/size"
echo 4096 > "$CONFIG/blocksize"
echo 1 > "$CONFIG/memory_backed"
echo 1 > "$CONFIG/discard"
echo 2 > "$CONFIG/queue_mode"
echo 1 > "$CONFIG/submit_queues"
echo 1 > "$CONFIG/hw_queue_depth"
echo 2 > "$CONFIG/irqmode"
echo 14000 > "$CONFIG/completion_nsec"
[[ "$(< "$CONFIG/queue_mode")" == 2 &&
   "$(< "$CONFIG/submit_queues")" == 1 &&
   "$(< "$CONFIG/hw_queue_depth")" == 1 &&
   "$(< "$CONFIG/irqmode")" == 2 &&
   "$(< "$CONFIG/completion_nsec")" == 14000 ]] ||
    fail "owned RAM serial queue geometry rejected"
echo 1 > "$CONFIG/power"
[[ "$(< "$CONFIG/memory_backed")" == 1 &&
   "$(< "$CONFIG/discard")" == 1 &&
   "$(< "$CONFIG/power")" == 1 ]] ||
	fail "RAM backing/discard not active"
INDEX="$(< "$CONFIG/index")"
[[ "$INDEX" =~ ^(0|[1-9][0-9]*)$ ]] || fail "invalid configfs index"
# New null_blk names the block disk after configfs; old kernels use nullbN.
# Only a disk with EXACT expected name or index is permitted.
for i in {1..60}; do
    DISK="$(swapz_resolve_owned_disk "$CONFIGNAME" "$INDEX" "/sys/block")" && break
    swapz_owned_node_poll_sleep "$i"
done
[[ -n "$DISK" ]] || fail "owned configfs disk missing or ambiguous: $CONFIG index=$INDEX"
DEVNO="$(< "/sys/block/$DISK/dev")"
[[ "$DEVNO" =~ ^[0-9]+:[0-9]+$ ]] || fail "invalid device identity"
MAJOR="$(printf '%s' "$DEVNO" | cut -d: -f1)"
MINOR="$(printf '%s' "$DEVNO" | cut -d: -f2)"
NULL_MAJOR="$(awk '/^Block devices:/{b=1;next} b && $2=="nullb"{print $1;exit}' /proc/devices)"
[[ -n "$NULL_MAJOR" && "$MAJOR" == "$NULL_MAJOR" && "$MINOR" == "$INDEX" ]] ||
    fail "sysfs device is not owned null_blk index: $DEVNO"
[[ "$(readlink -f "/sys/dev/block/$DEVNO")" == "$(readlink -f "/sys/block/$DISK")" ]] ||
    fail "sysfs major:minor points elsewhere"
LOWER="/dev/$DISK"
for i in {1..60}; do
    [[ -b "$LOWER" ]] && break
    swapz_owned_node_poll_sleep "$i"
done
[[ -b "$LOWER" ]] ||
    fail "udev node $LOWER missing (configfs=$CONFIG dev=$DEVNO); refusing alternate disk"
NODEHEX="$(stat -Lc '%t:%T' "$LOWER")" || fail "cannot stat owned node"
IFS=: read -r HMAJ HMIN <<< "$NODEHEX"
printf -v NODEDEV '%d:%d' "0x$HMAJ" "0x$HMIN"
[[ "$NODEDEV" == "$DEVNO" ]] || fail "block node does not match sysfs"
EXPECTED_LOWER_BYTES=$((NULLBLK_SIZE_MIB * 1024 * 1024))
[[ "$(blockdev --getsize64 "$LOWER")" == "$EXPECTED_LOWER_BYTES" ]] ||
	fail "owned RAM lower size mismatch"
[[ -d "/sys/block/$DISK/holders" && -z "$(ls -A "/sys/block/$DISK/holders")" ]] ||
    fail "unexpected lower holders"
[[ -z "$(findmnt -rn -S "$LOWER")" ]] || fail "owned RAM lower is mounted"
while read -r SWAP_PATH rest; do
    [[ "$SWAP_PATH" == Filename || ! -e "$SWAP_PATH" ]] && continue
    SWAPHEX="$(stat -Lc '%t:%T' "$SWAP_PATH")" || fail "active swap stat failed"
    IFS=: read -r SMAJ SMIN <<< "$SWAPHEX"
    printf -v SWAPDEV '%d:%d' "0x$SMAJ" "0x$SMIN"
    [[ "$SWAPDEV" != "$DEVNO" ]] || fail "owned lower is active swap"
done < /proc/swaps
note "OWNED_RAM_LOWER=$LOWER CONFIG=$CONFIG DISK=$DISK DEVICE=$DEVNO UUID=$UUID"
modprobe dm_mod || fail "device mapper core unavailable"
modprobe lz4_compress || fail "kernel LZ4 compressor unavailable"

# Exercise constructor cleanup after every major ownership/allocation milestone.
# The module parameter is null_blk-only and every create must fail before target
# admission. No failed constructor may retain a mapper, lower holder, lower I/O
# accounting, workqueue/module reference, or other resource that blocks unload.
if (( ! MAX_BOUNDARY_PROBE && ! GC_RECOVERY_FAULT_PROBE )); then
	note "START_LOADED_CONSTRUCTOR_FAILURE_CLEANUP"
	constructor_lower_before="$(< "/sys/block/$DISK/stat")" ||
		fail "cannot read lower statistics before constructor failure matrix"
	for constructor_stage in {1..8}; do
		UUID="SWAPZ-TEST-$TOKEN-ctor-$constructor_stage"
		insmod "$MODULE" test_fail_constructor_stage="$constructor_stage" ||
			fail "cannot load constructor failure stage $constructor_stage"
		OWN_MODULE=1
		dmsetup targets | grep -Eq '^swapz[[:space:]]' ||
			fail "swapz target missing during constructor failure stage $constructor_stage"
		if dmsetup create "$DMNAME" --uuid "$UUID" 		    --table "0 32768 swapz $LOWER 0 64 1 2 0 1 0" 		    >/dev/null 2>&1; then
			OWN_DM=1
			fail "constructor failure stage $constructor_stage unexpectedly created a mapper"
		fi
		if dmsetup info "$DMNAME" >/dev/null 2>&1; then
			constructor_uuid="$(dmsetup info -c --noheadings -o uuid 				"$DMNAME" 2>/dev/null | tr -d '[:space:]')"
			if [[ "$constructor_uuid" == "$UUID" ]]; then
				OWN_DM=1
			else
				QUARANTINE=1
			fi
			fail "constructor failure stage $constructor_stage left a mapper"
		fi
		constructor_configured_stage="$(
			cat /sys/module/dm_swapz/parameters/test_fail_constructor_stage
		)" || fail "cannot read configured constructor failure stage"
		constructor_hits="$(
			cat /sys/module/dm_swapz/parameters/test_fail_constructor_hits
		)" || fail "cannot read constructor failure hit count"
		[[ "$constructor_configured_stage" == "$constructor_stage" &&
		   "$constructor_hits" == 1 ]] ||
			fail "constructor failure stage $constructor_stage was not injected exactly once"
		[[ -z "$(ls -A "/sys/block/$DISK/holders" 2>/dev/null)" ]] ||
			fail "constructor failure stage $constructor_stage left a lower holder"
		constructor_lower_after="$(< "/sys/block/$DISK/stat")" ||
			fail "cannot read lower statistics after constructor failure stage $constructor_stage"
		[[ "$constructor_lower_after" == "$constructor_lower_before" ]] ||
			fail "constructor failure stage $constructor_stage issued lower I/O"
		rmmod dm_swapz ||
			fail "constructor failure stage $constructor_stage leaked a module reference"
		OWN_MODULE=0
		[[ ! -d /sys/module/dm_swapz ]] ||
			fail "constructor failure stage $constructor_stage left the module loaded"
	done
	UUID="SWAPZ-TEST-$TOKEN"
	note "PASS_LOADED_CONSTRUCTOR_FAILURE_CLEANUP=stages:8 lower_io_delta:0"
fi

insmod "$MODULE" || fail "swapz kernel module rejected"
OWN_MODULE=1
dmsetup targets | grep -Eq '^swapz[[:space:]]' ||
	fail "swapz target registration missing"
if (( MAX_BOUNDARY_PROBE )); then
	MAX_LOGICAL_PAGES=3727616
	MAX_LOGICAL_SECTORS=29820928
	MAX_LOGICAL_BYTES=15268315136
	EXPECTED_PHYSICAL_BLOCKS=4194048
	EXPECTED_SEGMENTS=16383
	[[ "$EXPECTED_LOWER_BYTES" == 17178820608 ]] ||
		fail "maximum-boundary null_blk lower geometry mismatch"
	note "START_LOADED_MAXIMUM_CAPACITY=logical_pages:$MAX_LOGICAL_PAGES"
	lower_stats_before="$(< "/sys/block/$DISK/stat")" ||
		fail "cannot read capacity-probe lower statistics before create"
	# Capture the failure's own kernel-log window before creating the mapper.
	capacity_create_since_epoch="$(date +%s)"
	if dmsetup create "$DMNAME" --uuid "$UUID" \
		--table "0 $MAX_LOGICAL_SECTORS swapz $LOWER 0 64 1 2 0 1 0"; then
		OWN_DM=1
	else
		capacity_create_rc=$?
		capacity_create_reason="$(swapz_dm_constructor_kernel_reason \
			"$capacity_create_since_epoch")"
		fail "maximum-capacity DM mapping creation failed; dmsetup_rc=$capacity_create_rc kernel_reason=$capacity_create_reason"
	fi
	[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
	      tr -d '[:space:]')" == "$UUID" ]] ||
		fail "maximum-capacity DM UUID mismatch"
	swapz_verify_owned_dm_node
	capacity_table="$(dmsetup table "$DMNAME")" ||
		fail "cannot inspect maximum-capacity DM table"
	read -r table_start table_sectors table_target table_lower \
		table_budget table_window table_verify table_gc table_flush \
		table_bulk table_write_fail table_retain table_extra <<< "$capacity_table"
	[[ "$table_start" == 0 && "$table_sectors" == "$MAX_LOGICAL_SECTORS" &&
	   "$table_target" == swapz &&
	   ( "$table_lower" == "$LOWER" || "$table_lower" == "$DEVNO" ||
	     "$table_lower" == "$DISK" ) &&
	   "$table_budget" == 0 && "$table_window" == 64 &&
	   "$table_verify" == 1 && "$table_gc" == 2 &&
	   "$table_flush" == 0 && "$table_bulk" == 1 &&
	   "$table_write_fail" == 0 && "$table_retain" == 0 &&
	   -z "${table_extra:-}" ]] ||
		fail "maximum-capacity DM table mismatch"
	[[ "$(blockdev --getsize64 "/dev/mapper/$DMNAME")" == \
	   "$MAX_LOGICAL_BYTES" ]] ||
		fail "maximum-capacity mapper geometry mismatch"
	dmsetup deps -o devname "$DMNAME" | grep -Fq "$DISK" ||
		fail "maximum-capacity mapper dependency mismatch"
	capacity_status="$(dmsetup status "$DMNAME")" ||
		fail "cannot read maximum-capacity target status"
	capacity_logical_read_bytes="$(status_u64 "$capacity_status" logical_read)" ||
		fail "maximum-capacity logical READ counter is malformed"
	for key in logical_write physical_write physical_write_reqs \
		   physical_read physical_read_reqs; do
		[[ "$(status_u64 "$capacity_status" "$key")" == 0 ]] ||
			fail "maximum-capacity constructor issued writes or lower I/O: $key"
	done
	lower_stats_after="$(< "/sys/block/$DISK/stat")" ||
		fail "cannot read capacity-probe lower statistics after create"
	[[ "$lower_stats_after" == "$lower_stats_before" ]] ||
		fail "maximum-capacity constructor changed lower I/O counters"
	verify_maximum_capacity_mapping() {
		local current_uuid current_table current_size current_deps
		current_uuid="$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
			tr -d '[:space:]')" ||
			fail "cannot re-read maximum-capacity mapper UUID"
		[[ "$current_uuid" == "$UUID" ]] ||
			fail "maximum-capacity mapper UUID changed"
		swapz_verify_owned_dm_node
		current_table="$(dmsetup table "$DMNAME")" ||
			fail "cannot re-read maximum-capacity mapper table"
		[[ "$current_table" == "$capacity_table" ]] ||
			fail "maximum-capacity mapper table changed"
		current_size="$(blockdev --getsize64 "/dev/mapper/$DMNAME")" ||
			fail "cannot re-read maximum-capacity mapper size"
		[[ "$current_size" == "$MAX_LOGICAL_BYTES" ]] ||
			fail "maximum-capacity mapper size changed"
		current_deps="$(dmsetup deps -o devname "$DMNAME")" ||
			fail "cannot re-read maximum-capacity mapper dependency"
		grep -Fq "$DISK" <<< "$current_deps" ||
			fail "maximum-capacity mapper lower identity changed"
	}
	capacity_status_delta() {
		local before="$1" after="$2" key="$3" old_value new_value
		old_value="$(status_u64 "$before" "$key")" ||
			fail "maximum-capacity status missing pre-I/O $key"
		new_value="$(status_u64 "$after" "$key")" ||
			fail "maximum-capacity status missing post-I/O $key"
		(( new_value >= old_value )) ||
			fail "maximum-capacity status $key regressed"
		printf '%s\n' "$((new_value - old_value))"
	}
	capacity_status_before_io="$(dmsetup status "$DMNAME")" ||
		fail "cannot snapshot maximum-capacity status before boundary I/O"
	capacity_lower_before_io="$(< "/sys/block/$DISK/stat")" ||
		fail "cannot snapshot maximum-capacity lower before boundary I/O"
	verify_maximum_capacity_mapping
	timeout --signal=TERM --kill-after=5s 30s \
		"$ORACLE" "/dev/mapper/$DMNAME" --maximum-capacity-boundary "$UUID" ||
		fail "maximum-capacity first/last logical-page roundtrip failed or timed out"
	verify_maximum_capacity_mapping
	capacity_status_after_io="$(dmsetup status "$DMNAME")" ||
		fail "cannot snapshot maximum-capacity status after boundary I/O"
	capacity_lower_after_io="$(< "/sys/block/$DISK/stat")" ||
		fail "cannot snapshot maximum-capacity lower after boundary I/O"
	read -r -a capacity_lower_before_fields <<< "$capacity_lower_before_io"
	read -r -a capacity_lower_after_fields <<< "$capacity_lower_after_io"
	(( ${#capacity_lower_before_fields[@]} >= 7 &&
	   ${#capacity_lower_after_fields[@]} >= 7 )) ||
		fail "maximum-capacity lower statistics are malformed"
	for stat_field in 0 2 4 6; do
		(( capacity_lower_after_fields[stat_field] >=
		   capacity_lower_before_fields[stat_field] )) ||
			fail "maximum-capacity lower statistics regressed"
	done
	boundary_lower_read_bytes="$(((capacity_lower_after_fields[2] -
		capacity_lower_before_fields[2]) * 512))"
	boundary_lower_write_bytes="$(((capacity_lower_after_fields[6] -
		capacity_lower_before_fields[6]) * 512))"
	boundary_logical_write_bytes="$(capacity_status_delta \
		"$capacity_status_before_io" "$capacity_status_after_io" logical_write)"
	boundary_logical_read_bytes="$(capacity_status_delta \
		"$capacity_status_before_io" "$capacity_status_after_io" logical_read)"
	boundary_target_write_bytes="$(capacity_status_delta \
		"$capacity_status_before_io" "$capacity_status_after_io" physical_write)"
	boundary_target_read_bytes="$(capacity_status_delta \
		"$capacity_status_before_io" "$capacity_status_after_io" physical_read)"
	boundary_failed_count="$(status_u64 "$capacity_status_after_io" failed)" ||
		fail "maximum-capacity status missing post-I/O failure counter"
	(( boundary_logical_write_bytes == 8192 &&
	   boundary_logical_read_bytes >= 8192 &&
	   boundary_lower_read_bytes > 0 &&
	   boundary_lower_write_bytes > 0 &&
	   boundary_target_read_bytes == boundary_lower_read_bytes &&
	   boundary_target_write_bytes == boundary_lower_write_bytes &&
	   boundary_failed_count == 0 )) ||
		fail "maximum-capacity boundary I/O accounting mismatch"
	# Overwriting compressed pages must not cost a full-map scan per released
	# extent. Small fixtures hide that: at this geometry the three rounds take
	# under a second, and took 18 seconds with one scan per extent.
	timeout --signal=TERM --kill-after=5s 10s bash -c '
		for round in 1 2 3; do
			"$1" "$2" --parallel-write-series 4096 "$round" "$3" || exit
		done' _ "$ORACLE" "/dev/mapper/$DMNAME" "$MAX_LOGICAL_BYTES" ||
		fail "maximum-capacity compressed overwrite failed or exceeded 10s"
	timeout --signal=TERM --kill-after=5s 30s "$ORACLE" "/dev/mapper/$DMNAME" \
		--verify-series 4096 3 "$MAX_LOGICAL_BYTES" ||
		fail "maximum-capacity compressed overwrite readback failed"
	capacity_status="$(dmsetup status "$DMNAME")" ||
		fail "cannot read maximum-capacity status after overwrite"
	[[ "$(status_u64 "$capacity_status" failed)" == 0 ]] &&
		(( $(status_u64 "$capacity_status" compressed) > 4096 )) ||
		fail "maximum-capacity overwrite did not exercise compressed extents"
	# One scan of the whole map proves every free segment. A scan for each
	# opened segment would cost about 10 ms per MiB written at this geometry.
	# This disk supports DISCARD, so TRIM passes scan too, once per batch.
	(( $(status_u64 "$capacity_status" segment_program_sum) >= 8 &&
	   $(status_u64 "$capacity_status" full_map_proofs) * 8 <=
	       $(status_u64 "$capacity_status" segment_program_sum) )) ||
		fail "maximum-capacity overwrite repeated the full-map proof: opened=$(status_u64 "$capacity_status" segment_program_sum) proofs=$(status_u64 "$capacity_status" full_map_proofs)"
	verify_maximum_capacity_mapping
	timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
		fail "cannot remove maximum-capacity DM mapping"
	OWN_DM=0
	[[ -z "$(ls -A "/sys/block/$DISK/holders" 2>/dev/null)" ]] ||
		fail "maximum-capacity mapper left an unexpected lower holder"
	note "PASS_LOADED_MAXIMUM_CAPACITY=logical_pages:$MAX_LOGICAL_PAGES logical_bytes:$MAX_LOGICAL_BYTES lower_bytes:$EXPECTED_LOWER_BYTES physical_blocks:$EXPECTED_PHYSICAL_BLOCKS segments:$EXPECTED_SEGMENTS initial_mapper_read_bytes:$capacity_logical_read_bytes constructor_lower_io_delta:0 boundary_pages:2 boundary_page_bytes:4096 boundary_lower_read_bytes:$boundary_lower_read_bytes boundary_lower_write_bytes:$boundary_lower_write_bytes"
	exit 0
fi
if (( GC_RECOVERY_FAULT_PROBE )); then
	GC_LOGICAL_PAGES=512
	GC_LOGICAL_SECTORS=4096
	GC_LOGICAL_BYTES=2097152
	GC_FOREGROUND_WRITES=768
	GC_FAULT_WRITE=769
	[[ "$EXPECTED_LOWER_BYTES" == 5242880 ]] ||
		fail "GC recovery null_blk lower geometry mismatch"
	note "START_LOADED_GC_ROLL_FORWARD_RECOVERY"
	dmsetup create "$DMNAME" --uuid "$UUID" \
		--table "0 $GC_LOGICAL_SECTORS swapz $LOWER 0 1 0 2 0 0 $GC_FAULT_WRITE 0" ||
		fail "cannot create GC roll-forward recovery mapping"
	OWN_DM=1
	[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" 2>/dev/null |
	      tr -d '[:space:]')" == "$UUID" ]] ||
		fail "GC recovery DM UUID mismatch"
	swapz_verify_owned_dm_node
	[[ "$(blockdev --getsize64 "/dev/mapper/$DMNAME")" == "$GC_LOGICAL_BYTES" ]] ||
		fail "GC recovery mapper geometry mismatch"
	gc_recovery_table="$(dmsetup table "$DMNAME")" ||
		fail "cannot inspect GC recovery DM table"
	read -r table_start table_sectors table_target table_lower \
		table_budget table_window table_verify table_gc table_flush \
		table_bulk table_write_fail table_retain table_extra <<< "$gc_recovery_table"
	[[ "$table_start" == 0 && "$table_sectors" == "$GC_LOGICAL_SECTORS" &&
	   "$table_target" == swapz &&
	   ( "$table_lower" == "$LOWER" || "$table_lower" == "$DEVNO" ||
	     "$table_lower" == "$DISK" ) &&
	   "$table_budget" == 0 && "$table_window" == 1 &&
	   "$table_verify" == 0 && "$table_gc" == 2 &&
	   "$table_flush" == 0 && "$table_bulk" == 0 &&
	   "$table_write_fail" == "$GC_FAULT_WRITE" &&
	   "$table_retain" == 0 && -z "${table_extra:-}" ]] ||
		fail "GC recovery DM table mismatch"
	gc_recovery_before="$(dmsetup status "$DMNAME")" ||
		fail "cannot read GC recovery status before I/O"
	(( $(status_u64 "$gc_recovery_before" failed) == 0 &&
	   $(status_u64 "$gc_recovery_before" write_fault_nth) == GC_FAULT_WRITE &&
	   $(status_u64 "$gc_recovery_before" write_fault_calls) == 0 &&
	   $(status_u64 "$gc_recovery_before" write_fault_injected) == 0 &&
	   $(status_u64 "$gc_recovery_before" gc_roll_forwards) == 0 &&
	   $(status_u64 "$gc_recovery_before" gc_destination_advances) == 0 &&
	   $(status_u64 "$gc_recovery_before" gc_reserve_segments_initial) == 2 &&
	   $(status_u64 "$gc_recovery_before" gc_reserve_segments_current) == 2 )) ||
		fail "GC recovery initial status mismatch"
	if ! gc_recovery_oracle_output="$(timeout --signal=TERM --kill-after=5s 120s \
		"$ORACLE" "/dev/mapper/$DMNAME" --gc-roll-forward-fault "$UUID" 2>&1)"; then
		printf '%s\n' "$gc_recovery_oracle_output"
		fail "GC roll-forward fault oracle failed or timed out"
	fi
	printf '%s\n' "$gc_recovery_oracle_output"
	gc_recovery_oracle_line="$(printf '%s\n' "$gc_recovery_oracle_output" |
		awk '/^GC_ROLL_FORWARD_FAULT_ORACLE=/ {
			count++; line=$0
		} END { if (count == 1) print line }')" ||
		fail "cannot parse GC recovery oracle evidence"
	[[ "$gc_recovery_oracle_line" == \
	   "GC_ROLL_FORWARD_FAULT_ORACLE=foreground_writes:768 fault_write:769 retry_attempts:2 verified_pages:512" ]] ||
		fail "GC recovery oracle did not prove exact bounded retry sequence"
	gc_recovery_after="$(dmsetup status "$DMNAME")" ||
		fail "cannot read GC recovery status after I/O"
	gc_recovery_pages="$(status_u64 "$gc_recovery_after" gc_pages)" ||
		fail "GC recovery status lacks relocated-page count"
	gc_recovery_roll_forwards="$(status_u64 "$gc_recovery_after" gc_roll_forwards)" ||
		fail "GC recovery status lacks roll-forward count"
	gc_recovery_advances="$(status_u64 "$gc_recovery_after" gc_destination_advances)" ||
		fail "GC recovery status lacks destination-advance count"
	gc_recovery_reserve_initial="$(status_u64 "$gc_recovery_after" gc_reserve_segments_initial)" ||
		fail "GC recovery status lacks initial reserve count"
	gc_recovery_reserve_current="$(status_u64 "$gc_recovery_after" gc_reserve_segments_current)" ||
		fail "GC recovery status lacks current reserve count"
	(( $(status_u64 "$gc_recovery_after" failed) == 0 &&
	   $(status_u64 "$gc_recovery_after" write_fault_calls) > GC_FAULT_WRITE &&
	   $(status_u64 "$gc_recovery_after" write_fault_injected) == 1 &&
	   gc_recovery_roll_forwards == 1 &&
	   gc_recovery_advances == 0 &&
	   gc_recovery_reserve_initial == 2 &&
	   gc_recovery_reserve_current == 2 &&
	   gc_recovery_pages == 510 &&
	   $(status_u64 "$gc_recovery_after" gc_role_rotations) >= 1 )) ||
		fail "GC recovery did not prove bounded full-destination roll-forward"
	note "PASS_LOADED_GC_ROLL_FORWARD_RECOVERY=foreground_writes:$GC_FOREGROUND_WRITES fault_nth:$GC_FAULT_WRITE injected:1 retry_attempts:2 roll_forwards:$gc_recovery_roll_forwards destination_advances:$gc_recovery_advances reserve_initial:$gc_recovery_reserve_initial reserve_current:$gc_recovery_reserve_current relocated_pages:$gc_recovery_pages verified_pages:$GC_LOGICAL_PAGES"
	timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
		fail "cannot remove GC roll-forward recovery mapping"
	OWN_DM=0
	exit 0
fi

# 16 MiB upper table; current constructor arguments, no injected errors.
dmsetup create "$DMNAME" --uuid "$UUID" \
	--table "0 32768 swapz $LOWER 0 64 1 2 0 1 0" ||
	fail "test-only DM mapping creation failed"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
	fail "owned DM UUID mismatch"
swapz_verify_owned_dm_node
default_status="$(dmsetup status "$DMNAME")" ||
	fail "cannot read default-policy target status"
grep -Eq '(^|[[:space:]])async_prepare=1([[:space:]]|$)' <<< "$default_status" ||
	fail "bare module load did not activate async_prepare=1"
grep -Eq '(^|[[:space:]])delta64_rescue=1([[:space:]]|$)' <<< "$default_status" ||
	fail "bare module load did not activate delta64_rescue=1"
note "PASS_DEFAULT_ASYNC_PREPARE=1"
note "PASS_DEFAULT_DELTA64_RESCUE=1"
dmsetup table "$DMNAME" | grep -Eq '^0 32768 swapz ' ||
	fail "DM table unexpected"
dmsetup deps -o devname "$DMNAME" | grep -Fq "$DISK" ||
	fail "DM dependency does not match owned RAM lower"
for i in {1..60}; do
	[[ -b "/dev/mapper/$DMNAME" ]] && break
	swapz_owned_node_poll_sleep "$i"
done
[[ -b "/dev/mapper/$DMNAME" ]] || fail "test-only DM device node absent"
# The target status and independent backing counters are not atomic.
# Require two unchanging paired samples around the oracle; this does
# NOT excuse external traffic during the oracle or weaken equality.
# Null_blk stat: read requests [0], 512B sectors [2], write [4]/[6].
if command -v udevadm >/dev/null 2>&1; then
    udevadm settle --timeout=10 ||
        fail "udev queue did not settle before owned oracle"
fi
swapz_capture_quiescent_io "$DMNAME" "/sys/block/$DISK/stat" 12 0.2 ||
    fail "target/backing not quiescent before oracle: $SWAPZ_QUIET_LAST_FAILURE"
status_before="$SWAPZ_QUIET_STATUS"
lower_before=("${SWAPZ_QUIET_LOWER[@]}")
note "QUIESCENT_BEFORE=attempt:$SWAPZ_QUIET_ATTEMPTS"
note "TARGET_STATUS_BEFORE=$status_before"
note "LOWER_STATS_BEFORE=${lower_before[*]}"
timeout --signal=TERM --kill-after=5s 40s "$ORACLE" "/dev/mapper/$DMNAME" ||
    fail "loaded test roundtrip failed or timed out"
swapz_capture_quiescent_io "$DMNAME" "/sys/block/$DISK/stat" 12 0.2 ||
    fail "target/backing not quiescent after oracle: $SWAPZ_QUIET_LAST_FAILURE"
status_after="$SWAPZ_QUIET_STATUS"
lower_after=("${SWAPZ_QUIET_LOWER[@]}")
note "QUIESCENT_AFTER=attempt:$SWAPZ_QUIET_ATTEMPTS"
note "TARGET_STATUS_AFTER=$status_after"
note "LOWER_STATS=${lower_after[*]}"

# Exact-zero write savings must appear BOTH in swapz's completed media
# counters and in the separate owned lower-device accounting. Reject
# a future C regression that merely increments a status counter.
# The fixed C oracle submits 128 initial + 64 overwrite pages; of
# those, initial page 0 and eight second-pass pages are ALL zero.
status_delta() {
    local key="$1" before_value after_value
    before_value="$(status_u64 "$status_before" "$key")" ||
        fail "target status missing pre-oracle $key"
    after_value="$(status_u64 "$status_after" "$key")" ||
        fail "target status missing post-oracle $key"
    (( after_value >= before_value )) || fail "target status $key regressed"
    printf '%s\n' "$((after_value - before_value))"
}
# Delta64 rescue is the production default: a bare load must enable it and
# the classifier must have scored ordinary oracle pages. Adoption depends on
# content and is not required here.
require_delta64_default() {
    local line="$1" value
    value="$(status_u64 "$line" delta64_rescue)" ||
        fail "default target status missing delta64_rescue"
    [[ $value == 1 ]] || fail "default target did not enable delta64 rescue"
    value="$(status_u64 "$line" delta64_eligible)" ||
        fail "default target status missing delta64_eligible"
    (( value > 0 )) || fail "default target never ran the delta64 classifier"
}
require_delta64_default "$status_after"
logical_writes="$(status_delta logical_write)"
zero_writes="$(status_delta zero_elided)"
target_write_bytes="$(status_delta physical_write)"
target_write_reqs="$(status_delta physical_write_reqs)"
target_read_bytes="$(status_delta physical_read)"
target_read_reqs="$(status_delta physical_read_reqs)"
(( lower_after[0] >= lower_before[0] &&
   lower_after[2] >= lower_before[2] &&
   lower_after[4] >= lower_before[4] &&
   lower_after[6] >= lower_before[6] )) ||
    fail "owned lower stat counters regressed"
lower_read_reqs="$((lower_after[0] - lower_before[0]))"
lower_read_bytes="$(((lower_after[2] - lower_before[2]) * 512))"
lower_write_reqs="$((lower_after[4] - lower_before[4]))"
lower_write_bytes="$(((lower_after[6] - lower_before[6]) * 512))"
(( logical_writes == 192 * 4096 )) ||
    fail "unexpected completed logical work: $logical_writes"
(( zero_writes == 9 )) ||
    fail "zero-write recognition changed: $zero_writes (expected 9)"
(( target_write_bytes <= logical_writes - zero_writes * 4096 )) ||
    fail "zero elisions did not reduce completed lower bytes"
(( lower_write_bytes == target_write_bytes )) ||
    fail "independent lower write sectors disagree with swapz"
# Alpha.9 diagnostic conservation: every *nonempty* swapz write window
# increments exactly one primary closing reason. Never sum GC pressure
# encounters or admission coalescing into this independent invariant.
close_total=0
for close_reason in close_unknown close_full close_duplicate close_zero \
                    close_fua close_raw close_read_conflict \
                    close_read_unrelated close_discard close_preflush \
                    close_quantum close_idle close_deadline close_pack_ready close_shutdown close_other; do
    close_delta="$(status_delta "$close_reason")"
    (( close_total += close_delta )) || true
done
window_delta="$(status_delta windows)"
(( close_total == window_delta )) ||
    fail "window close reasons disagree with actual swapz windows: reasons=$close_total windows=$window_delta"
note "PASS_WINDOW_CLOSE_REASONS=windows:$window_delta accounted:$close_total gc_pressure:$(status_delta window_gc_pressure)"
age_total="$(( $(status_delta age_le100us) + $(status_delta age_101_1000us) + $(status_delta age_gt1000us) ))"
(( age_total == window_delta )) ||
    fail "window age bins disagree with actual swapz windows: ages=$age_total windows=$window_delta"
note "PASS_WINDOW_OPEN_AGE=windows:$window_delta bins:$age_total sum_ns:$(status_delta age_sum_ns) max_ns:$(status_delta age_max_ns)"
if (( lower_read_bytes != target_read_bytes )); then
    # Lower disk stats include readers outside swapz; do not assume that an
    # 8KiB excess is an innocent probe or allow a hidden tolerance.
    note "UNATTRIBUTED_LOWER_READ=target_bytes:$target_read_bytes lower_bytes:$lower_read_bytes extra_bytes:$((lower_read_bytes-target_read_bytes)) target_reqs:$target_read_reqs lower_reqs:$lower_read_reqs"
    fail "independent lower read sectors disagree with swapz"
fi
(( target_write_reqs > 0 && lower_write_reqs > 0 &&
   target_read_reqs > 0 && lower_read_reqs > 0 )) ||
    fail "expected oracle lower read/write requests missing"
# Front-end dm_io calls need not equal lower queue requests after splits or
# merges, so report each read/write request pair instead of assuming equality.
note "PASS_ZERO_WRITE_LOWER_IO=logical_bytes:$logical_writes zero_pages:$zero_writes target_write_bytes:$target_write_bytes lower_write_bytes:$lower_write_bytes target_write_reqs:$target_write_reqs lower_write_reqs:$lower_write_reqs"
note "PASS_ORACLE_LOWER_READ=target_read_bytes:$target_read_bytes lower_read_bytes:$lower_read_bytes target_read_reqs:$target_read_reqs lower_read_reqs:$lower_read_reqs"

# Make the oracle's existing RAW and explicit barrier coverage a loaded
# contract instead of relying on the fixture shape implicitly.
raw_writes="$(status_delta raw)"
flush_calls="$(status_delta flush_calls)"
flush_ok="$(status_delta flush_ok)"
flush_err="$(status_delta flush_err)"
flush_injected="$(status_delta flush_injected)"
(( raw_writes == 64 )) ||
    fail "loaded oracle RAW fallback count changed: $raw_writes (expected 64)"
(( flush_calls >= 2 && flush_ok == flush_calls &&
   flush_err == 0 && flush_injected == 0 )) ||
    fail "loaded oracle flush/barrier accounting changed"
# Production delta64 + DELTA64_SHUF8 + LZ4 positive path (correctness only,
# never an off/on benchmark). After the exact oracle accounting above, write
# 128 counter-sequence pages that the classifier and direct rescue must adopt,
# then read them back: every non-RAW read decompresses the stored extent and
# runs the DELTA64_SHUF8 inverse, so this proves encode, store and decode on
# the loaded kernel's selected transform backend.
delta64_before="$(dmsetup status "$DMNAME")" ||
    fail "cannot read status before delta64 positive path"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --delta64-write-series 128 1 ||
    fail "delta64 positive-path write series failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --delta64-verify-series 128 1 ||
    fail "delta64 positive-path byte-exact readback failed"
delta64_after="$(dmsetup status "$DMNAME")" ||
    fail "cannot read status after delta64 positive path"
delta64_counter_delta() {
    local before_value after_value
    before_value="$(status_u64 "$delta64_before" "$1")" ||
        fail "status missing pre-delta64 $1"
    after_value="$(status_u64 "$delta64_after" "$1")" ||
        fail "status missing post-delta64 $1"
    (( after_value >= before_value )) || fail "status $1 regressed"
    printf '%s\n' "$((after_value - before_value))"
}
delta64_pass="$(delta64_counter_delta delta64_classifier_pass)"
delta64_adopted="$(delta64_counter_delta delta64_adopted)"
(( delta64_pass >= 128 && delta64_adopted >= 128 &&
   $(status_u64 "$delta64_after" delta64_rescue) == 1 &&
   $(status_u64 "$delta64_after" failed) == 0 )) ||
    fail "delta64 positive path not adopted: classifier_pass=$delta64_pass adopted=$delta64_adopted"
note "PASS_LOADED_DELTA64_POSITIVE=pages:128 classifier_pass:$delta64_pass adopted:$delta64_adopted"
note "PASS_LOADED_ORACLE_PROFILE=raw_pages:$raw_writes zero_pages:$zero_writes flush_calls:$flush_calls"

# Compound/folio multi-bvec and non-zero bv_offset BIO qualification.
# Tests asymmetric multi-segment bvecs, 3-segment and 4-segment splits,
# page-straddling non-zero bv_offsets, and explicit THP compound folio backing.
note "START_LOADED_COMPOUND_BIO"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --segmented-write-series 128 5 || \
    fail "segmented multi-bvec write failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --segmented-verify-series 128 5 || \
    fail "segmented multi-bvec verify failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --verify-series 128 5 || \
    fail "single-bvec cross-read of segmented writes failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --write-series 128 6 || \
    fail "single-bvec write before segmented read failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --segmented-verify-series 128 6 || \
    fail "segmented multi-bvec cross-read of single-bvec writes failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --thp-write-series 128 7 || \
    fail "THP compound-folio write series failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --thp-verify-series 128 7 || \
    fail "THP compound-folio verify series failed"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --verify-series 128 7 || \
    fail "single-bvec cross-read of THP writes failed"
compound_status="$(dmsetup status "$DMNAME")"
segs_gt1="$(status_u64 "$compound_status" bio_segments_gt1)" || fail "missing bio_segments_gt1"
segs_max="$(status_u64 "$compound_status" bio_segments_max)" || fail "missing bio_segments_max"
nonzero_off="$(status_u64 "$compound_status" bio_nonzero_offset)" || fail "missing bio_nonzero_offset"
compound_pages="$(status_u64 "$compound_status" bio_compound_folio_pages)" || fail "missing bio_compound_folio_pages"
copy_fallbacks="$(status_u64 "$compound_status" bio_copy_fallback_pages)" || fail "missing bio_copy_fallback_pages"
(( $(status_u64 "$compound_status" failed) == 0 &&
   segs_gt1 > 0 && segs_max >= 2 && nonzero_off > 0 &&
   compound_pages >= 128 && copy_fallbacks > 0 )) || \
    fail "compound/segmented BIO observation counters invariant mismatch: segs_gt1=$segs_gt1 segs_max=$segs_max nonzero_off=$nonzero_off compound=$compound_pages copy_fallbacks=$copy_fallbacks"
note "PASS_LOADED_COMPOUND_BIO=written_pages:384 verified_pages:384 segs_gt1:$segs_gt1 segs_max:$segs_max nonzero_off:$nonzero_off compound_pages:$compound_pages copy_fallbacks:$copy_fallbacks failed:0"

# Force real loaded GC before lifecycle/fault phases. Recreate authority on
# the same positively identified RAM lower, then write five logical generations
# while cumulatively preserving one page from every prior generation per 1MiB
# logical stripe. With 64MiB physical backing and the authority's four 1MiB
# reserve segments, dead-segment reuse alone cannot satisfy capacity pressure.
note "START_LOADED_LIVE_GC"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove ordinary owned mapping before GC phase"
OWN_DM=0
UUID="SWAPZ-TEST-$TOKEN-gc"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2" ||
    fail "cannot create live-GC qualification mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "live-GC DM UUID mismatch"
swapz_verify_owned_dm_node
gc_before="$(dmsetup status "$DMNAME")"
if ! gc_oracle_output="$(timeout --signal=TERM --kill-after=5s 90s "$ORACLE" \
    "/dev/mapper/$DMNAME" --gc-stress 5 2>&1)"; then
    printf '%s\n' "$gc_oracle_output"
    fail "loaded live-GC stress or byte-exact verification failed"
fi
printf '%s\n' "$gc_oracle_output"
gc_round_count="$(printf '%s\n' "$gc_oracle_output" |
    awk '/^GC_PRESSURE_ROUND=/ { count++ } END { print count + 0 }')"
gc_write_wall_ns="$(printf '%s\n' "$gc_oracle_output" |
    awk '/^GC_PRESSURE_ROUND=/ {
        for (i = 1; i <= NF; ++i)
            if ($i ~ /^write_wall_ns:/) {
                split($i, value, ":"); total += value[2]
            }
    } END { printf "%.0f\n", total + 0 }')"
gc_baseline_p99_ns="$(printf '%s\n' "$gc_oracle_output" |
    awk '/^GC_PRESSURE_ROUND=0 / {
        for (i = 1; i <= NF; ++i)
            if ($i ~ /^write_p99_ns:/) {
                split($i, value, ":"); print value[2]; found = 1
            }
    } END { if (!found) print 0 }')"
gc_pressure_p99_ns="$(printf '%s\n' "$gc_oracle_output" |
    awk '/^GC_PRESSURE_ROUND=[1-9][0-9]* / {
        for (i = 1; i <= NF; ++i)
            if ($i ~ /^write_p99_ns:/) {
                split($i, value, ":")
                if (value[2] + 0 > maximum + 0) maximum = value[2]
            }
    } END { printf "%.0f\n", maximum + 0 }')"
gc_after="$(dmsetup status "$DMNAME")"
gc_victims="$(status_u64 "$gc_after" gc_victims)" ||
    fail "live-GC status lacks victim count"
gc_rotations="$(status_u64 "$gc_after" gc_role_rotations)" ||
    fail "live-GC status lacks role rotations"
gc_distinct="$(status_u64 "$gc_after" gc_distinct_victims)" ||
    fail "live-GC status lacks distinct victim count"
gc_victim_min="$(status_u64 "$gc_after" gc_victim_min_evictions)" ||
    fail "live-GC status lacks victim minimum eviction count"
gc_victim_max="$(status_u64 "$gc_after" gc_victim_max_evictions)" ||
    fail "live-GC status lacks victim maximum eviction count"
gc_pages="$(status_u64 "$gc_after" gc_pages)" ||
    fail "live-GC status lacks relocated page count"
gc_read="$(status_u64 "$gc_after" gc_read)" ||
    fail "live-GC status lacks read bytes"
gc_write="$(status_u64 "$gc_after" gc_write)" ||
    fail "live-GC status lacks write bytes"
gc_read_reqs="$(status_u64 "$gc_after" gc_read_reqs)" ||
    fail "live-GC status lacks read requests"
gc_write_reqs="$(status_u64 "$gc_after" gc_write_reqs)" ||
    fail "live-GC status lacks write requests"
gc_victim="$(status_u64 "$gc_after" last_gc_victim)" ||
    fail "live-GC status lacks last victim"
gc_destination="$(status_u64 "$gc_after" last_gc_destination)" ||
    fail "live-GC status lacks last destination"
gc_dead_reuses="$(status_u64 "$gc_after" dead_segment_reuses)" ||
    fail "live-GC status lacks dead-segment reuse count"
gc_no_headroom="$(status_u64 "$gc_after" gc_no_headroom_skips)" ||
    fail "live-GC status lacks no-headroom skip count"
gc_wall_before="$(status_u64 "$gc_before" gc_wall_ns)" ||
    fail "live-GC baseline lacks GC wall"
gc_wall_after="$(status_u64 "$gc_after" gc_wall_ns)" ||
    fail "live-GC status lacks GC wall"
gc_choose_wall_before="$(status_u64 "$gc_before" gc_choose_wall_ns)" ||
    fail "live-GC baseline lacks choose wall"
gc_choose_wall_after="$(status_u64 "$gc_after" gc_choose_wall_ns)" ||
    fail "live-GC status lacks choose wall"
gc_choose_calls_before="$(status_u64 "$gc_before" gc_choose_calls)" ||
    fail "live-GC baseline lacks choose calls"
gc_choose_calls_after="$(status_u64 "$gc_after" gc_choose_calls)" ||
    fail "live-GC status lacks choose calls"
gc_choose_map_before="$(status_u64 "$gc_before" gc_choose_map_entries)" ||
    fail "live-GC baseline lacks choose map entries"
gc_choose_map_after="$(status_u64 "$gc_after" gc_choose_map_entries)" ||
    fail "live-GC status lacks choose map entries"
gc_choose_segment_before="$(status_u64 "$gc_before" gc_choose_segment_entries)" ||
    fail "live-GC baseline lacks choose segment entries"
gc_choose_segment_after="$(status_u64 "$gc_after" gc_choose_segment_entries)" ||
    fail "live-GC status lacks choose segment entries"
gc_relocation_map_before="$(status_u64 "$gc_before" gc_relocation_map_entries)" ||
    fail "live-GC baseline lacks relocation map entries"
gc_relocation_map_after="$(status_u64 "$gc_after" gc_relocation_map_entries)" ||
    fail "live-GC status lacks relocation map entries"
gc_wall_ns=$((gc_wall_after - gc_wall_before))
gc_choose_wall_ns=$((gc_choose_wall_after - gc_choose_wall_before))
gc_choose_calls=$((gc_choose_calls_after - gc_choose_calls_before))
gc_choose_map_entries=$((gc_choose_map_after - gc_choose_map_before))
gc_choose_segment_entries=$((gc_choose_segment_after - gc_choose_segment_before))
gc_relocation_map_entries=$((gc_relocation_map_after - gc_relocation_map_before))
if (( gc_write_wall_ns > 0 )); then
    gc_fraction_ppm=$((gc_wall_ns * 1000000 / gc_write_wall_ns))
else
    gc_fraction_ppm=0
fi
gc_discards_eligible="$(status_u64 "$gc_after" segment_discards_eligible)" ||
    fail "live-GC status lacks discard eligibility count"
gc_discards_issued="$(status_u64 "$gc_after" segment_discards_issued)" ||
    fail "live-GC status lacks discard issued count"
gc_discards_completed="$(status_u64 "$gc_after" segment_discards_completed)" ||
    fail "live-GC status lacks discard completion count"
gc_discards_unsupported="$(status_u64 "$gc_after" segment_discards_unsupported)" ||
    fail "live-GC status lacks discard unsupported count"
gc_discards_failed="$(status_u64 "$gc_after" segment_discards_failed)" ||
    fail "live-GC status lacks discard failure count"
gc_discard_sectors="$(status_u64 "$gc_after" segment_discard_sectors)" ||
    fail "live-GC status lacks discard sector count"
gc_discard_skipped="$(status_u64 "$gc_after" segment_discards_skipped_already_trimmed)" ||
    fail "live-GC status lacks duplicate-discard skip count"
alignment_hole_fg="$(status_u64 "$gc_after" alignment_hole_blocks_foreground)" ||
    fail "live-GC status lacks foreground alignment-hole count"
alignment_hole_gc="$(status_u64 "$gc_after" alignment_hole_blocks_gc)" ||
    fail "live-GC status lacks GC alignment-hole count"
tail_waste_fg="$(status_u64 "$gc_after" segment_tail_waste_blocks_foreground)" ||
    fail "live-GC status lacks foreground segment-tail waste"
tail_waste_gc="$(status_u64 "$gc_after" segment_tail_waste_blocks_gc)" ||
    fail "live-GC status lacks GC segment-tail waste"
run_splits_by_hole="$(status_u64 "$gc_after" run_splits_by_hole)" ||
    fail "live-GC status lacks hole-split count"
alloc_probe_segments="$(status_u64 "$gc_after" alloc_probe_segments)" ||
    fail "live-GC status lacks allocator-probe segment count"
alloc_probe_full_scans="$(status_u64 "$gc_after" alloc_probe_full_scans)" ||
    fail "live-GC status lacks allocator full-scan count"
alloc_probe_wall_ns="$(status_u64 "$gc_after" alloc_probe_wall_ns)" ||
    fail "live-GC status lacks allocator-probe wall time"
segment_program_min="$(status_u64 "$gc_after" segment_program_min)" ||
    fail "live-GC status lacks segment-open minimum"
segment_program_sum="$(status_u64 "$gc_after" segment_program_sum)" ||
    fail "live-GC status lacks segment-open sum"
segment_program_max="$(status_u64 "$gc_after" segment_program_max)" ||
    fail "live-GC status lacks segment-open maximum"
segment_program_segments="$(status_u64 "$gc_after" segment_program_segments)" ||
    fail "live-GC status lacks segment-open population"
note "LIVE_GC_EVIDENCE=victims:$gc_victims rotations:$gc_rotations distinct:$gc_distinct victim_min:$gc_victim_min victim_max:$gc_victim_max pages:$gc_pages read_reqs:$gc_read_reqs write_reqs:$gc_write_reqs dead_reuses:$gc_dead_reuses no_headroom:$gc_no_headroom last:$gc_victim->$gc_destination"
note "LIVE_GC_PRESSURE=rounds:$gc_round_count write_wall_ns:$gc_write_wall_ns baseline_p99_ns:$gc_baseline_p99_ns pressure_p99_ns:$gc_pressure_p99_ns gc_wall_ns:$gc_wall_ns gc_fraction_ppm:$gc_fraction_ppm choose_wall_ns:$gc_choose_wall_ns choose_calls:$gc_choose_calls choose_map_entries:$gc_choose_map_entries choose_segment_entries:$gc_choose_segment_entries relocation_map_entries:$gc_relocation_map_entries no_headroom_skips:$gc_no_headroom"
(( $(status_u64 "$gc_after" failed) == 0 &&
   gc_victims >= 2 && gc_rotations == gc_victims &&
   gc_distinct >= 3 && gc_victim_min > 0 &&
   gc_victim_max >= gc_victim_min && gc_victim_max <= gc_victims &&
   gc_pages > 0 && gc_read > 0 && gc_write > 0 &&
   gc_read_reqs > 0 && gc_write_reqs > 0 &&
   gc_victim != gc_destination &&
   gc_discards_eligible >= gc_discards_completed &&
   gc_discards_issued > 0 && gc_discards_issued <= gc_discards_completed &&
   gc_discards_unsupported == 0 && gc_discards_failed == 0 &&
   gc_discard_sectors == gc_discards_completed * 2048 &&
   gc_round_count == 5 && gc_write_wall_ns > 0 &&
   gc_baseline_p99_ns > 0 && gc_pressure_p99_ns > 0 &&
   gc_wall_ns > 0 && gc_choose_wall_ns > 0 &&
   gc_choose_calls >= gc_victims &&
   gc_choose_map_entries == 0 &&
   gc_choose_segment_entries > 0 &&
   gc_relocation_map_entries == gc_pages &&
   tail_waste_fg == alignment_hole_fg &&
   tail_waste_gc == alignment_hole_gc &&
   run_splits_by_hole == 0 &&
   alloc_probe_segments > 0 &&
   alloc_probe_full_scans > 0 &&
   alloc_probe_full_scans <= alloc_probe_segments &&
   segment_program_segments > 0 &&
   segment_program_min <= segment_program_max &&
   segment_program_sum >= segment_program_max &&
   gc_discard_skipped <= gc_discards_eligible )) ||
    fail "loaded live-GC did not prove repeated distributed live evacuation and rotation"
note "PASS_LOADED_LIVE_GC=victims:$gc_victims rotations:$gc_rotations pages:$gc_pages read_bytes:$gc_read write_bytes:$gc_write read_reqs:$gc_read_reqs write_reqs:$gc_write_reqs distinct:$gc_distinct victim_min:$gc_victim_min victim_max:$gc_victim_max last:$gc_victim->$gc_destination discards:$gc_discards_completed discard_sectors:$gc_discard_sectors discard_unsupported:$gc_discards_unsupported discard_failed:$gc_discards_failed verified_pages:4096"
note "PASS_LOADED_GC_PRESSURE=rounds:$gc_round_count write_wall_ns:$gc_write_wall_ns baseline_p99_ns:$gc_baseline_p99_ns pressure_p99_ns:$gc_pressure_p99_ns gc_wall_ns:$gc_wall_ns gc_fraction_ppm:$gc_fraction_ppm choose_wall_ns:$gc_choose_wall_ns choose_calls:$gc_choose_calls choose_map_entries:$gc_choose_map_entries choose_segment_entries:$gc_choose_segment_entries relocation_map_entries:$gc_relocation_map_entries no_headroom_skips:$gc_no_headroom alignment_hole_fg:$alignment_hole_fg alignment_hole_gc:$alignment_hole_gc tail_waste_fg:$tail_waste_fg tail_waste_gc:$tail_waste_gc run_splits_by_hole:$run_splits_by_hole alloc_probe_segments:$alloc_probe_segments alloc_probe_full_scans:$alloc_probe_full_scans alloc_probe_wall_ns:$alloc_probe_wall_ns trim_skipped:$gc_discard_skipped segment_program_min:$segment_program_min segment_program_sum:$segment_program_sum segment_program_max:$segment_program_max segment_program_segments:$segment_program_segments"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove live-GC qualification mapping"
OWN_DM=0

# Swap-in often reads pages back in the order in which they left. A device that
# executes one command at a time needs whole neighbourhoods per command then;
# one small command per page or two made swap-in slower than ordinary swap.
note "START_LOADED_READ_AHEAD"
UUID="SWAPZ-TEST-$TOKEN-readahead"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2" ||
    fail "cannot create read-ahead mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "read-ahead DM UUID mismatch"
swapz_verify_owned_dm_node
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --write-series 4096 5 ||
    fail "read-ahead setup write failed"
ahead_before="$(dmsetup status "$DMNAME")"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --verify-series 4096 5 ||
    fail "read-ahead ordered readback failed"
ahead_after="$(dmsetup status "$DMNAME")"
ahead_reads=$(( $(status_u64 "$ahead_after" physical_read_reqs) -
                $(status_u64 "$ahead_before" physical_read_reqs) ))
ahead_chunks="$(status_u64 "$ahead_after" readahead_chunks)" ||
    fail "read-ahead status lacks chunk count"
ahead_hits="$(status_u64 "$ahead_after" readahead_hits)" ||
    fail "read-ahead status lacks hit count"
(( ahead_chunks > 0 && ahead_hits > 0 && ahead_reads > 0 &&
   ahead_reads * 16 <= 4096 &&
   $(status_u64 "$ahead_after" readahead_failed) == 0 &&
   $(status_u64 "$ahead_after" failed) == 0 )) ||
    fail "ordered readback needs too many device commands: pages:4096 commands:$ahead_reads chunks:$ahead_chunks hits:$ahead_hits"
note "LOADED_READ_AHEAD=pages:4096 commands:$ahead_reads chunks:$ahead_chunks hits:$ahead_hits command_ns:$(status_u64 "$ahead_after" readahead_command_ns) chunk_ns:$(status_u64 "$ahead_after" readahead_chunk_ns)"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
    fail "cannot remove read-ahead mapping"
OWN_DM=0

# The largest admitted size, every page in use and none compressible at first.
# No WRITE may be refused, and GC has to find victims that are worth moving. It
# moves about 4 pages per overwrite. With the admission margin left idle it moved
# 16, one command each, and WRITEs failed for lack of space.
note "START_LOADED_FULL_DEVICE"
# The test program accepts exactly this name in its --full-device mode.
UUID="SWAPZ-TEST-$TOKEN"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 114688 swapz $LOWER 0 64 0 2 0 1 0 2" ||
    fail "cannot create full-device mapping"
OWN_DM=1
swapz_verify_owned_dm_node
timeout --signal=TERM --kill-after=5s 180s "$ORACLE" \
    "/dev/mapper/$DMNAME" --full-device "$UUID" ||
    fail "full-device test failed or timed out"
full_after="$(dmsetup status "$DMNAME")"
full_moved="$(status_u64 "$full_after" gc_pages)" ||
    fail "full-device status lacks moved page count"
full_victims="$(status_u64 "$full_after" gc_victims)" ||
    fail "full-device status lacks victim count"
full_commands="$(status_u64 "$full_after" gc_write_reqs)" ||
    fail "full-device status lacks GC command count"
full_reserve="$(status_u64 "$full_after" gc_reserve_segments_current)" ||
    fail "full-device status lacks reserve count"
# One scan of the map must serve several GC passes: every reserve segment that
# died since the last scan is proven by the next one.
full_scans="$(status_u64 "$full_after" full_map_proofs)" ||
    fail "full-device status lacks map scan count"
(( full_scans * 2 <= full_victims )) ||
    fail "full device repeated the full-map proof: victims:$full_victims scans:$full_scans reserve:$full_reserve"
(( full_victims > 0 && full_moved <= 71680 * 6 &&
   full_commands * 16 <= full_moved && full_reserve >= 2 &&
   $(status_u64 "$full_after" upper_write_completed_err) == 0 &&
   $(status_u64 "$full_after" failed) == 0 )) ||
    fail "full device made GC too expensive: overwrites:71680 moved:$full_moved commands:$full_commands victims:$full_victims reserve:$full_reserve"
note "LOADED_FULL_DEVICE=pages:14336 overwrites:71680 moved:$full_moved commands:$full_commands victims:$full_victims reserve:$full_reserve scans:$full_scans"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
    fail "cannot remove full-device mapping"
OWN_DM=0

# TRIM is sent in quiet moments only: first for everything that the device still
# holds from before this mapping, then once for a segment that upper DISCARD
# empties, and never in front of an overwrite.
note "START_LOADED_DISCARD_TRIM"
UUID="SWAPZ-TEST-$TOKEN-discardtrim"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 1 2 0 1 0" ||
    fail "cannot create discard-time TRIM mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "discard-time TRIM DM UUID mismatch"
swapz_verify_owned_dm_node
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --raw-write-series 257 0 ||
    fail "discard-time TRIM setup write failed"
# The first pass covers the free segments. Wait out its share of the time.
sleep 1
trim_before="$(dmsetup status "$DMNAME")"
trim_completed_before="$(status_u64 "$trim_before" segment_discards_completed)" ||
    fail "discard-time TRIM status lacks completion count"
trim_sectors_before="$(status_u64 "$trim_before" segment_discard_sectors)" ||
    fail "discard-time TRIM status lacks sector count"
trim_issued_before="$(status_u64 "$trim_before" segment_discards_issued)" ||
    fail "discard-time TRIM status lacks command count"
trim_opened_before="$(status_u64 "$trim_before" segment_program_sum)" ||
    fail "discard-time TRIM status lacks segment-open sum"
discard_pages_before="$(status_u64 "$trim_before" discarded)" ||
    fail "discard-time TRIM status lacks upper discard count"
timeout --signal=TERM --kill-after=5s 20s "$ORACLE" \
    "/dev/mapper/$DMNAME" --discard-pages 0 256 ||
    fail "owned upper DISCARD failed"
sleep 1
trim_after_discard="$(dmsetup status "$DMNAME")"
trim_completed_after="$(status_u64 "$trim_after_discard" segment_discards_completed)" ||
    fail "discard-time TRIM post-discard completion count missing"
trim_sectors_after="$(status_u64 "$trim_after_discard" segment_discard_sectors)" ||
    fail "discard-time TRIM post-discard sector count missing"
trim_skips_after="$(status_u64 "$trim_after_discard" segment_discards_skipped_already_trimmed)" ||
    fail "discard-time TRIM post-discard skip count missing"
trim_issued_after="$(status_u64 "$trim_after_discard" segment_discards_issued)" ||
    fail "discard-time TRIM post-discard command count missing"
discard_pages_after="$(status_u64 "$trim_after_discard" discarded)" ||
    fail "discard-time TRIM post-discard upper count missing"
(( trim_completed_before >= 32 && trim_issued_before <= 4 &&
   trim_completed_after - trim_completed_before == 1 &&
   trim_issued_after - trim_issued_before == 1 &&
   trim_sectors_after - trim_sectors_before == 2048 &&
   discard_pages_after - discard_pages_before == 256 &&
   $(status_u64 "$trim_after_discard" failed) == 0 )) ||
    fail "TRIM did not cover the free segments once and then exactly the emptied one: segments:$trim_completed_before->$trim_completed_after commands:$trim_issued_before->$trim_issued_after sectors:$trim_sectors_before->$trim_sectors_after"
for trim_round in 1 2 3 4; do
    timeout --signal=TERM --kill-after=5s 60s "$ORACLE" \
        "/dev/mapper/$DMNAME" --raw-write-series 4096 "$trim_round" ||
        fail "discard-time TRIM reuse round failed"
done
timeout --signal=TERM --kill-after=5s 60s "$ORACLE" \
    "/dev/mapper/$DMNAME" --raw-verify-series 4096 4 ||
    fail "discard-time TRIM reuse verification failed"
trim_after_reuse="$(dmsetup status "$DMNAME")"
trim_skips_reuse="$(status_u64 "$trim_after_reuse" segment_discards_skipped_already_trimmed)" ||
    fail "discard-time TRIM reuse skip count missing"
trim_reuse_delta=$((trim_skips_reuse - trim_skips_after))
trim_completed_reuse="$(status_u64 "$trim_after_reuse" segment_discards_completed)" ||
    fail "discard-time TRIM reuse completion count missing"
trim_opened_reuse="$(status_u64 "$trim_after_reuse" segment_program_sum)" ||
    fail "discard-time TRIM reuse segment-open sum missing"
# Each segment can die at most once per opening, so more TRIMs than openings
# would mean that the device was told the same thing twice.
(( trim_completed_reuse - trim_completed_after <= trim_opened_reuse - trim_opened_before &&
   trim_reuse_delta >= 1 &&
   $(status_u64 "$trim_after_reuse" failed) == 0 &&
   $(status_u64 "$trim_after_reuse" segment_discards_failed) == 0 )) ||
    fail "TRIM repeated itself during reuse: segments:$trim_completed_after->$trim_completed_reuse openings:$trim_opened_before->$trim_opened_reuse"
note "LOADED_TRIM_POLICY=first_segments:$trim_completed_before first_commands:$trim_issued_before reuse_segments:$((trim_completed_reuse - trim_completed_after)) reuse_openings:$((trim_opened_reuse - trim_opened_before))"
note "PASS_LOADED_DISCARD_TRIM=pages:256 immediate_discards:1 immediate_sectors:2048 reuse_skips:$trim_reuse_delta verified_pages:4096"
trim_open_before_remove="$(dmsetup info -c --noheadings -o open "$DMNAME" 2>/dev/null |
    tr -d '[:space:]')" || trim_open_before_remove=unknown
if ! timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME"; then
    trim_open_after_remove="$(dmsetup info -c --noheadings -o open "$DMNAME" 2>/dev/null |
        tr -d '[:space:]')" || trim_open_after_remove=unknown
    fail "cannot remove discard-time TRIM mapping open:$trim_open_before_remove->$trim_open_after_remove"
fi
OWN_DM=0

# Retained lifecycle qualification. Use a null_blk-only 64ms observation
# interval so even very slow SSE2-era hosts can complete one dmsetup status
# round-trip while the retained window is still open. Physical/production
# retain_ms remains capped at 4ms, and the real performance policy remains
# owner-qualified retain_ms=2. The private writer
# deliberately omits O_SYNC/FUA so a successful timer arm can represent a
# genuinely retained upper write.
note "START_LOADED_SUSPEND_DRAIN"
UUID="SWAPZ-TEST-$TOKEN-suspend"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 1 2 0 1 0 64" ||
    fail "cannot create retained suspend mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "retained suspend DM UUID mismatch"
swapz_verify_owned_dm_node
suspend_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$suspend_before" retain_ms) == 64 &&
   $(status_u64 "$suspend_before" failed) == 0 )) ||
    fail "retained suspend mapping policy mismatch"
# Arm the status sampler before releasing the bounded private writer. Starting
# the writer first can let a child consume the initial retained window
# before the separately scheduled sampler runs. The writer therefore blocks on
# a private FIFO until the sampler has completed one valid status read and
# announced READY. Poll without sleep so adaptive singleton fast-close cannot
# hide the initial full-retention opportunity; timer_arms > windows still
# proves a window is open NOW rather than historical timer activity.
lifecycle_probe="$SESSION/retained-open-probe"
lifecycle_ready="$SESSION/retained-probe-ready"
lifecycle_start="$SESSION/retained-writer-start"
: >"$lifecycle_probe"
mkfifo "$lifecycle_ready" "$lifecycle_start" ||
    fail "cannot create retained lifecycle synchronization FIFOs"
(
    lifecycle_start_token="$(cat "$lifecycle_start")" || exit 5
    [[ "$lifecycle_start_token" == START ]] || exit 6
    exec timeout --signal=TERM --kill-after=2s 30s "$ORACLE" \
        "/dev/mapper/$DMNAME" --write-series 128 2
) >"$SESSION/suspend-writer.log" 2>&1 &
writer_pid=$!
(
    ready_sent=0
    while kill -0 "$writer_pid" 2>/dev/null; do
        lifecycle_status="$(dmsetup status "$DMNAME")" || exit 2
        timer_arms="$(status_u64 "$lifecycle_status" retain_timer_arms)" || exit 3
        lifecycle_windows="$(status_u64 "$lifecycle_status" windows)" || exit 4
        if (( !ready_sent )); then
            printf 'READY\n' >"$lifecycle_ready" || exit 5
            ready_sent=1
        fi
        if (( timer_arms > lifecycle_windows )); then
            printf 'OPEN\n' >"$lifecycle_probe"
            exit 0
        fi
    done
    exit 1
) &
probe_pid=$!
# Both limits only guard against a hang. Starting a program can wait for a slow
# root disk.
probe_ready="$(timeout --signal=TERM --kill-after=1s 180s cat "$lifecycle_ready")" || {
    kill "$probe_pid" "$writer_pid" 2>/dev/null || true
    wait "$probe_pid" "$writer_pid" 2>/dev/null || true
    fail "retained lifecycle sampler did not become ready"
}
if [[ "$probe_ready" != READY ]] ||
   ! kill -0 "$probe_pid" 2>/dev/null ||
   ! kill -0 "$writer_pid" 2>/dev/null; then
    kill "$probe_pid" "$writer_pid" 2>/dev/null || true
    wait "$probe_pid" "$writer_pid" 2>/dev/null || true
    fail "retained lifecycle synchronization failed before writer release"
fi
if ! timeout --signal=TERM --kill-after=1s 180s sh -c \
    'printf "START\\n" >"$1"' sh "$lifecycle_start"; then
    kill "$probe_pid" "$writer_pid" 2>/dev/null || true
    wait "$probe_pid" "$writer_pid" 2>/dev/null || true
    fail "retained lifecycle writer release failed"
fi
rm -f "$lifecycle_ready" "$lifecycle_start"
probe_rc=0
wait "$probe_pid" || probe_rc=$?
open_window=0
if (( probe_rc == 0 )) && [[ $(cat "$lifecycle_probe") == OPEN ]]; then
    open_window=1
fi
if (( !open_window )); then
    wait "$writer_pid" 2>/dev/null || true
    fail "retained lifecycle writer never exposed an open timed window"
fi
timeout --signal=TERM --kill-after=2s 10s dmsetup suspend "$DMNAME" ||
    fail "owned retained mapping did not suspend/drain"
SUSPENDED=1
timeout --signal=TERM --kill-after=2s 10s dmsetup resume "$DMNAME" ||
    fail "owned retained mapping did not resume"
SUSPENDED=0
writer_rc=0
wait "$writer_pid" || writer_rc=$?
if (( writer_rc != 0 )); then
    [[ -f "$SESSION/suspend-writer.log" ]] && cat "$SESSION/suspend-writer.log" >&2
    lifecycle_failure_status="$(dmsetup status "$DMNAME" 2>/dev/null || true)"
    fail "retained lifecycle writer failed across suspend/resume: writer_rc=$writer_rc status=$lifecycle_failure_status"
fi
timeout --signal=TERM --kill-after=2s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --verify-series 128 2 ||
    fail "retained lifecycle bytes changed across suspend/resume"
suspend_after="$(dmsetup status "$DMNAME")"
lifecycle_failed="$(status_u64 "$suspend_after" failed)" ||
    fail "retained lifecycle status lacks fail state"
(( lifecycle_failed == 0 )) ||
    fail "suspend/resume left retained lifecycle target failed"
# The sampled open lifecycle window can legally expire between the status
# command and the separate dmsetup suspend process. Do not require a particular close
# reason across that userspace race. The safety contract is that an open
# retained window was observed, suspend/resume completed, every accepted write
# completed exactly once, and all 128 pages verify byte-exact afterwards.
note "PASS_LOADED_SUSPEND_DRAIN=retain_ms:64 observed_open:$open_window verified_pages:128"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove retained suspend mapping"
OWN_DM=0

# Retained-policy synthetic WRITE failure qualification. Reuse only this
# already-owned RAM lower, but recreate the DM target so fault counters and
# fail-closed state are isolated from the ordinary byte-exact oracle.
note "START_LOADED_RETAINED_WRITE_FAULT"
UUID="SWAPZ-TEST-$TOKEN-writefault"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 1 2 0 1 1 2" ||
    fail "cannot create retained WRITE-fault mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "retained WRITE-fault DM UUID mismatch"
swapz_verify_owned_dm_node
write_fault_status_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$write_fault_status_before" retain_ms) == 2 &&
   $(status_u64 "$write_fault_status_before" write_fault_nth) == 1 &&
   $(status_u64 "$write_fault_status_before" failed) == 0 )) ||
    fail "retained WRITE-fault mapping policy mismatch"
read -r -a write_fault_lower_before < "/sys/block/$DISK/stat"
# Use an exact syscall oracle rather than a utility's process-level exit policy.
# The helper exits zero ONLY when one aligned O_DIRECT pwrite(2) returns
# -1/EIO. Any success, partial result, different errno, setup error or timeout
# remains a hard BLOCKED qualification with the numeric syscall outcome.
set +e
write_fault_probe_output="$(timeout --signal=TERM --kill-after=5s 20s \
    "$WRITE_PROBE" "/dev/mapper/$DMNAME" 2>&1)"
write_fault_probe_rc=$?
set -e
if (( write_fault_probe_rc != 0 )); then
    write_fault_unexpected_status="$(dmsetup status "$DMNAME")" ||
        fail "cannot read status after unexpected direct WRITE syscall result"
    write_fault_probe_output="${write_fault_probe_output//$'\n'/;}"
    fail "synthetic retained WRITE syscall probe did not observe EIO: probe_rc=$write_fault_probe_rc probe=$write_fault_probe_output calls=$(status_u64 "$write_fault_unexpected_status" write_fault_calls) injected=$(status_u64 "$write_fault_unexpected_status" write_fault_injected) failed=$(status_u64 "$write_fault_unexpected_status" failed) zero_pages=$(status_u64 "$write_fault_unexpected_status" zero_elided) upper_write_ok=$(status_u64 "$write_fault_unexpected_status" upper_write_completed_ok) upper_write_err=$(status_u64 "$write_fault_unexpected_status" upper_write_completed_err) endio_seen_ok=$(status_u64 "$write_fault_unexpected_status" endio_write_seen_ok) endio_seen_err=$(status_u64 "$write_fault_unexpected_status" endio_write_seen_err) endio_forced_err=$(status_u64 "$write_fault_unexpected_status" endio_write_forced_err) logical_write_bytes=$(status_u64 "$write_fault_unexpected_status" logical_write)"
fi
write_fault_status_after="$(dmsetup status "$DMNAME")"
read -r -a write_fault_lower_after < "/sys/block/$DISK/stat"
(( $(status_u64 "$write_fault_status_after" failed) == 1 &&
   $(status_u64 "$write_fault_status_after" write_fault_calls) == 1 &&
   $(status_u64 "$write_fault_status_after" write_fault_injected) == 1 &&
   $(status_u64 "$write_fault_status_after" upper_write_completed_ok) == 0 &&
   $(status_u64 "$write_fault_status_after" upper_write_completed_err) == 1 &&
   $(status_u64 "$write_fault_status_after" endio_write_seen_err) +
   $(status_u64 "$write_fault_status_after" endio_write_forced_err) == 1 )) ||
    fail "retained WRITE fault did not fail-close exactly once"
(( write_fault_lower_after[4] == write_fault_lower_before[4] &&
   write_fault_lower_after[6] == write_fault_lower_before[6] )) ||
    fail "pre-submission WRITE fault reached the owned lower device"
note "PASS_RETAINED_SYNTHETIC_WRITE_FAULT=retain_ms:2 injected:1 syscall_errno:EIO lower_write_delta:0"

timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove retained WRITE-fault mapping"
OWN_DM=0

# Pre-submission lower READ failure qualification. Seed one committed nonzero
# high logical page without verify-after-write. Suppress only the ordinary
# udev rule processing for this disposable null_blk mapper: external blkid/
# filesystem probes can otherwise consume the one-shot READ fault between
# mapper publication and the explicitly controlled O_DIRECT verification.
# --addnodeoncreate requests the node, but udev can still remove it while
# processing queued events. Restore only this missing owned node with named
# dmsetup mknodes AFTER bounded settle, then verify exact sysfs DM identity.
# No READ or synthetic fault is suppressed or treated as success.
# Do not disable rules for primary or physical swap devices.
# The aligned O_DIRECT verification must fail, the target must fail closed,
# and neither submitted-read accounting nor lower READ sectors may advance.
note "START_LOADED_SYNTHETIC_READ_FAULT"
UUID="SWAPZ-TEST-$TOKEN-readfault"
dmsetup --noudevrules create "$DMNAME" --uuid "$UUID" --addnodeoncreate \
    --table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2 0 1" ||
    fail "cannot create retained READ-fault mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "retained READ-fault DM UUID mismatch"
swapz_publish_read_fault_node
read_fault_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$read_fault_before" retain_ms) == 2 &&
   $(status_u64 "$read_fault_before" read_fault_nth) == 1 &&
   $(status_u64 "$read_fault_before" read_fault_calls) == 0 &&
   $(status_u64 "$read_fault_before" read_fault_injected) == 0 &&
   $(status_u64 "$read_fault_before" failed) == 0 )) ||
    fail "retained READ-fault mapping policy mismatch"
read_fault_token_low="${TOKEN: -3}"
read_fault_seed_page=$((2048 + (16#$read_fault_token_low % 2048)))
read -r -a read_fault_lower_preseed < "/sys/block/$DISK/stat"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --write-page "$read_fault_seed_page" 73 ||
    fail "READ-fault seed WRITE failed"
read_fault_seeded="$(dmsetup status "$DMNAME")" ||
    fail "cannot read READ-fault status after seed WRITE"
read -r -a read_fault_lower_seeded < "/sys/block/$DISK/stat"
read_fault_seed_calls="$(status_u64 "$read_fault_seeded" read_fault_calls)" ||
    fail "READ-fault status lacks seeded call count"
read_fault_seed_injected="$(status_u64 "$read_fault_seeded" read_fault_injected)" ||
    fail "READ-fault status lacks seeded injection count"
read_fault_seed_failed="$(status_u64 "$read_fault_seeded" failed)" ||
    fail "READ-fault status lacks seeded failure state"
read_fault_seed_logical="$(status_u64 "$read_fault_seeded" logical_read)" ||
    fail "READ-fault status lacks seeded logical READ bytes"
read_fault_seed_submitted="$(status_u64 "$read_fault_seeded" read_submitted_reqs)" ||
    fail "READ-fault status lacks seeded submitted-read count"
read_fault_seed_physical="$(status_u64 "$read_fault_seeded" physical_read_reqs)" ||
    fail "READ-fault status lacks seeded physical-read count"
(( read_fault_lower_seeded[0] >= read_fault_lower_preseed[0] &&
   read_fault_lower_seeded[2] >= read_fault_lower_preseed[2] )) ||
    fail "owned lower READ counters regressed during READ-fault seed"
read_fault_seed_lower_reqs=$((read_fault_lower_seeded[0] - read_fault_lower_preseed[0]))
read_fault_seed_lower_sectors=$((read_fault_lower_seeded[2] - read_fault_lower_preseed[2]))
if (( read_fault_seed_calls != 0 || read_fault_seed_injected != 0 ||
      read_fault_seed_failed != 0 )); then
    note "READ_FAULT_SEED calls:$read_fault_seed_calls injected:$read_fault_seed_injected failed:$read_fault_seed_failed logical:$read_fault_seed_logical"
    note "READ_FAULT_SEED submitted:$read_fault_seed_submitted physical:$read_fault_seed_physical lower:req$read_fault_seed_lower_reqs sectors:$read_fault_seed_lower_sectors"
    # Keep the same fail-closed boundary, but surface its immutable numeric
    # snapshot in the ordinary make-test failure summary. The stage reporter
    # strips private paths and retains at most 155 diagnostic characters.
    fail "READ-fault fired before verification READ; calls=$read_fault_seed_calls inj=$read_fault_seed_injected fail=$read_fault_seed_failed logical=$read_fault_seed_logical sub=$read_fault_seed_submitted phys=$read_fault_seed_physical lower=$read_fault_seed_lower_reqs:$read_fault_seed_lower_sectors"
fi
read_fault_submitted_before="$(status_u64 "$read_fault_seeded" read_submitted_reqs)" ||
    fail "READ-fault status lacks submitted-read count"
read -r -a read_fault_lower_before < "/sys/block/$DISK/stat"
set +e
read_fault_probe_output="$(timeout --signal=TERM --kill-after=5s 20s \
    "$READ_PROBE" "/dev/mapper/$DMNAME" "$read_fault_seed_page" 2>&1)"
read_fault_probe_rc=$?
set -e
if (( read_fault_probe_rc != 0 )); then
    read_fault_unexpected_status="$(dmsetup status "$DMNAME")" ||
        fail "cannot read status after unexpected direct READ syscall result"
    read_fault_probe_output="${read_fault_probe_output//$'\n'/ }"
    fail "READ-fault probe did not observe EIO: rc=$read_fault_probe_rc output=$read_fault_probe_output calls=$(status_u64 "$read_fault_unexpected_status" read_fault_calls) injected=$(status_u64 "$read_fault_unexpected_status" read_fault_injected) failed=$(status_u64 "$read_fault_unexpected_status" failed)"
fi
read_fault_after="$(dmsetup status "$DMNAME")" ||
    fail "cannot read status after synthetic READ fault"
read_fault_submitted_after="$(status_u64 "$read_fault_after" read_submitted_reqs)" ||
    fail "READ-fault status lacks post-fault submitted-read count"
read -r -a read_fault_lower_after < "/sys/block/$DISK/stat"
(( $(status_u64 "$read_fault_after" read_fault_calls) == 1 &&
   $(status_u64 "$read_fault_after" read_fault_injected) == 1 &&
   $(status_u64 "$read_fault_after" failed) == 1 )) ||
    fail "retained READ fault did not fail-close"
(( read_fault_lower_after[0] == read_fault_lower_before[0] &&
   read_fault_lower_after[2] == read_fault_lower_before[2] )) ||
    fail "pre-submission READ fault reached the owned lower device"
read_fault_submitted_delta=$((read_fault_submitted_after - read_fault_submitted_before))
(( read_fault_submitted_delta == 0 )) ||
    fail "pre-submission READ fault was counted as submitted lower I/O"
note "PASS_LOADED_SYNTHETIC_READ_FAULT=page:$read_fault_seed_page injected:1 syscall_errno:EIO lower_read_delta:0 submitted_delta:$read_fault_submitted_delta"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
    fail "cannot remove retained READ-fault mapping"
OWN_DM=0

# Retained-policy synthetic FLUSH failure qualification. The data WRITE must
# reach the owned RAM lower first; only the subsequent explicit fsync/PREFLUSH
# is injected. This is not a device-originated or torn-completion test.
note "START_LOADED_RETAINED_FLUSH_FAULT"
UUID="SWAPZ-TEST-$TOKEN-flushfault"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 1 2 1 1 0 2" ||
    fail "cannot create retained FLUSH-fault mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "retained FLUSH-fault DM UUID mismatch"
swapz_verify_owned_dm_node
flush_fault_status_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$flush_fault_status_before" retain_ms) == 2 &&
   $(status_u64 "$flush_fault_status_before" flush_fault_nth) == 1 &&
   $(status_u64 "$flush_fault_status_before" failed) == 0 )) ||
    fail "retained FLUSH-fault mapping policy mismatch"
read -r -a flush_fault_lower_before < "/sys/block/$DISK/stat"
if timeout --signal=TERM --kill-after=5s 20s dd if=/dev/urandom \
        of="/dev/mapper/$DMNAME" bs=4096 count=1 oflag=direct conv=fsync status=none; then
    fail "synthetic retained FLUSH fault unexpectedly completed successfully"
fi
flush_fault_status_after="$(dmsetup status "$DMNAME")"
read -r -a flush_fault_lower_after < "/sys/block/$DISK/stat"
(( $(status_u64 "$flush_fault_status_after" failed) == 1 &&
   $(status_u64 "$flush_fault_status_after" flush_injected) == 1 &&
   $(status_u64 "$flush_fault_status_after" flush_err) == 1 &&
   $(status_u64 "$flush_fault_status_after" write_fault_injected) == 0 )) ||
    fail "retained FLUSH fault did not propagate and fail-close"
(( flush_fault_lower_after[6] > flush_fault_lower_before[6] )) ||
    fail "retained FLUSH-fault setup did not first complete a lower data WRITE"
note "PASS_RETAINED_SYNTHETIC_FLUSH_FAULT=retain_ms:2 injected:1 data_write_reached_lower:1"

timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove retained FLUSH-fault mapping"
OWN_DM=0

# Codec errno injection exercises the three real foreground compression owners.
# It is a null_blk-only constructor seam and returns -EIO before compression;
# each case must reach the normal target error path, fail the upper BIO, and
# never turn that negative result into RAW fallback.
CODEC_FAULT_LAST_LOWER_DELTA=0
run_codec_fault_direct_case() {
	local owner="$1" label="$2"
	shift 2
	local probe_rc status
	local -a before after

	rmmod dm_swapz || fail "cannot reload swapz for $label codec-fault qualification"
	OWN_MODULE=0
	insmod "$MODULE" "$@" || fail "swapz $label codec-fault module reload rejected"
	OWN_MODULE=1
	UUID="SWAPZ-TEST-$TOKEN-codec-$label"
	dmsetup create "$DMNAME" --uuid "$UUID" --table "0 32768 swapz $LOWER 0 64 1 2 0 1 0 2 $owner" ||
		fail "cannot create $label codec-fault mapping"
	OWN_DM=1
	swapz_verify_owned_dm_node
	status="$(dmsetup status "$DMNAME")" ||
		fail "cannot read $label codec-fault status before WRITE"
	(( $(status_u64 "$status" codec_fault_owner) == owner &&
	   $(status_u64 "$status" codec_fault_calls) == 0 &&
	   $(status_u64 "$status" codec_fault_injected) == 0 &&
	   $(status_u64 "$status" failed) == 0 )) ||
		fail "$label codec-fault mapping policy mismatch"
	read -r -a before < "/sys/block/$DISK/stat"
	set +e
	timeout --signal=TERM --kill-after=5s 20s "$WRITE_PROBE" "/dev/mapper/$DMNAME" >/dev/null 2>&1
	probe_rc=$?
	set -e
	if (( probe_rc != 0 )); then
		status="$(dmsetup status "$DMNAME")" ||
			fail "cannot read $label codec-fault status after unexpected probe result"
		fail "$label codec-fault probe did not observe EIO: rc=$probe_rc calls=$(status_u64 "$status" codec_fault_calls) injected=$(status_u64 "$status" codec_fault_injected) failed=$(status_u64 "$status" failed)"
	fi
	status="$(dmsetup status "$DMNAME")" ||
		fail "cannot read $label codec-fault status after WRITE"
	read -r -a after < "/sys/block/$DISK/stat"
	(( $(status_u64 "$status" codec_fault_owner) == owner &&
	   $(status_u64 "$status" codec_fault_calls) == 1 &&
	   $(status_u64 "$status" codec_fault_injected) == 1 &&
	   $(status_u64 "$status" failed) == 1 &&
	   $(status_u64 "$status" upper_write_completed_ok) == 0 &&
	   $(status_u64 "$status" upper_write_completed_err) == 1 )) ||
		fail "$label codec-fault path did not fail-close exactly once"
	(( after[4] == before[4] && after[6] == before[6] )) ||
		fail "$label codec-fault page reached the owned lower device"
	CODEC_FAULT_LAST_LOWER_DELTA=$((after[6] - before[6]))
	timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
		fail "cannot remove $label codec-fault mapping"
	OWN_DM=0
}

note "START_LOADED_CODEC_ERROR_PATHS"
run_codec_fault_direct_case 3 inline async_prepare=0
inline_codec_lower_delta="$CODEC_FAULT_LAST_LOWER_DELTA"
run_codec_fault_direct_case 1 submitter async_prepare=1 submitter_prepare=1
submitter_codec_lower_delta="$CODEC_FAULT_LAST_LOWER_DELTA"

# With submitter preparation disabled, a parallel accepted backlog lets the
# bounded background producer own real preparation work. Its first selected
# compression returns the synthetic errno and must terminally fail the target.
rmmod dm_swapz || fail "cannot reload swapz for background codec-fault qualification"
OWN_MODULE=0
insmod "$MODULE" async_prepare=1 submitter_prepare=0 ||
	fail "swapz background codec-fault module reload rejected"
OWN_MODULE=1
UUID="SWAPZ-TEST-$TOKEN-codec-background"
dmsetup create "$DMNAME" --uuid "$UUID" --table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2 2" ||
	fail "cannot create background codec-fault mapping"
OWN_DM=1
swapz_verify_owned_dm_node
background_codec_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$background_codec_before" codec_fault_owner) == 2 &&
   $(status_u64 "$background_codec_before" codec_fault_calls) == 0 &&
   $(status_u64 "$background_codec_before" codec_fault_injected) == 0 &&
   $(status_u64 "$background_codec_before" failed) == 0 )) ||
	fail "background codec-fault mapping policy mismatch"
set +e
timeout --signal=TERM --kill-after=5s 40s "$ORACLE" "/dev/mapper/$DMNAME" --parallel-write-series 128 64 >"$SESSION/codec-background.log" 2>&1
background_codec_rc=$?
set -e
(( background_codec_rc != 0 && background_codec_rc != 124 &&
   background_codec_rc != 137 )) ||
	fail "background codec-fault workload did not terminate with an ordinary I/O failure"
background_codec_after="$(dmsetup status "$DMNAME")" ||
	fail "cannot read background codec-fault status"
background_codec_errors="$(status_u64 "$background_codec_after" upper_write_completed_err)" ||
	fail "background codec-fault status lacks upper error count"
(( $(status_u64 "$background_codec_after" codec_fault_owner) == 2 &&
   $(status_u64 "$background_codec_after" codec_fault_calls) >= 1 &&
   $(status_u64 "$background_codec_after" codec_fault_injected) == 1 &&
   $(status_u64 "$background_codec_after" failed) == 1 &&
   background_codec_errors > 0 )) ||
	fail "background codec-fault path was not exercised fail-closed"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
	fail "cannot remove background codec-fault mapping"
OWN_DM=0
note "PASS_LOADED_CODEC_ERROR_PATHS=owners:3 injected:3 inline_lower_write_delta:$inline_codec_lower_delta submitter_lower_write_delta:$submitter_codec_lower_delta background_error_completions:$background_codec_errors"

# ID69 packed placement is canonical. Reload the already-owned module without
# any placement override, then prove the default path remains byte-exact and
# generates no avoidable internal holes or hole-induced lower-run splits.
rmmod dm_swapz || fail "cannot reload swapz for packed-placement smoke"
OWN_MODULE=0
insmod "$MODULE" ||
    fail "swapz packed-placement module reload rejected"
OWN_MODULE=1
note "START_LOADED_PACKED_PLACEMENT"
UUID="SWAPZ-TEST-$TOKEN-packed"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 1 2 0 1 0" ||
    fail "cannot create packed-placement mapping"
OWN_DM=1
[[ "$(dmsetup info -c --noheadings -o uuid "$DMNAME" | tr -d '[:space:]')" == "$UUID" ]] ||
    fail "packed-placement DM UUID mismatch"
swapz_verify_owned_dm_node
packed_before="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$packed_before" async_prepare) == 1 &&
   $(status_u64 "$packed_before" delta64_rescue) == 1 &&
   $(status_u64 "$packed_before" packed_placement) == 1 &&
   $(status_u64 "$packed_before" failed) == 0 )) ||
	fail "packed-placement/default-async canonical status invariant mismatch"
timeout --signal=TERM --kill-after=5s 30s "$ORACLE" "/dev/mapper/$DMNAME" ||
    fail "packed-placement byte-exact smoke failed"
packed_after="$(dmsetup status "$DMNAME")"
require_delta64_default "$packed_after"
packed_holes="$(status_u64 "$packed_after" alignment_hole_blocks_foreground)" ||
    fail "packed-placement status lacks hole count"
packed_splits="$(status_u64 "$packed_after" run_splits_by_hole)" ||
    fail "packed-placement status lacks hole-split count"
packed_failed="$(status_u64 "$packed_after" failed)" ||
    fail "packed-placement status lacks failure state"
(( $(status_u64 "$packed_after" packed_placement) == 1 &&
   packed_holes == 0 && packed_splits == 0 && packed_failed == 0 )) ||
    fail "packed-placement smoke violated the zero-internal-hole invariant"
note "PASS_LOADED_PACKED_PLACEMENT=enabled:1 verified_pages:128 holes:$packed_holes run_splits:$packed_splits failed:$packed_failed"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" || fail "cannot remove packed-placement mapping"
OWN_DM=0

# The ordinary verify-after-write oracle uses synchronous lower I/O. Exercise
# the separate published-ACK owner on the same newly owned timed RAM backing.
note "START_LOADED_COMPLETION_HANDOFF"
UUID="SWAPZ-TEST-$TOKEN-completion"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 64 0 2 0 1 0 2" ||
    fail "cannot create completion-handoff mapping"
OWN_DM=1
swapz_verify_owned_dm_node
# Handoffs are timing-dependent; a slow four-CPU host can complete a whole
# fixed series with none, or before a fixed poll budget sees one. Repeat the
# same series (bounded) and poll each until its writer exits, so suspend/drain
# always runs against a live writer after a real handoff. Every pass rewrites
# the same final image; completed_writes counts only the observed pass.
completion_observed=0
completion_passes=0
for completion_pass in {1..16}; do
    completion_passes=$completion_pass
    completion_before="$(dmsetup status "$DMNAME")"
    completion_pass_base="$(status_u64 "$completion_before" completion_offloaded_batches)" ||
        fail "completion-handoff status lacks offloaded batch count"
    timeout --signal=TERM --kill-after=2s 30s "$ORACLE" \
        "/dev/mapper/$DMNAME" --parallel-write-series 128 128 \
        >>"$SESSION/completion-writer.log" 2>&1 &
    writer_pid=$!
    while kill -0 "$writer_pid" 2>/dev/null; do
        completion_running="$(dmsetup status "$DMNAME")" || break
        completion_batches="$(status_u64 "$completion_running" completion_offloaded_batches)" || break
        if (( completion_batches > completion_pass_base )) && kill -0 "$writer_pid" 2>/dev/null; then
            completion_observed=1
            break
        fi
    done
    (( completion_observed )) && break
    writer_rc=0
    wait "$writer_pid" || writer_rc=$?
    (( writer_rc == 0 )) ||
        fail "parallel completion writer failed before a live handoff: rc=$writer_rc pass=$completion_pass"
done
if (( !completion_observed )); then
    fail "parallel WRITE session did not expose a live published-ACK handoff after $completion_passes passes"
fi
timeout --signal=TERM --kill-after=2s 10s dmsetup suspend "$DMNAME" ||
    fail "completion-handoff suspend/drain failed"
SUSPENDED=1
timeout --signal=TERM --kill-after=2s 10s dmsetup resume "$DMNAME" ||
    fail "completion-handoff resume failed"
SUSPENDED=0
writer_rc=0
wait "$writer_pid" || writer_rc=$?
(( writer_rc == 0 )) || fail "parallel completion writer failed: $writer_rc"
timeout --signal=TERM --kill-after=2s 30s "$ORACLE" \
    "/dev/mapper/$DMNAME" --verify-series 128 128 ||
    fail "completion-handoff bytes changed across suspend/resume"
swapz_capture_quiescent_io "$DMNAME" "/sys/block/$DISK/stat" 12 0.2 ||
    fail "completion-handoff did not become quiescent"
completion_after="$SWAPZ_QUIET_STATUS"
completion_batches="$(status_u64 "$completion_after" completion_offloaded_batches)"
(( completion_batches > 0 &&
   $(status_u64 "$completion_after" completion_active) == 0 &&
   $(status_u64 "$completion_after" failed) == 0 &&
   $(status_u64 "$completion_after" upper_write_completed_ok) -
   $(status_u64 "$completion_before" upper_write_completed_ok) == 16512 &&
   $(status_u64 "$completion_after" upper_write_completed_err) == 0 )) ||
    fail "completion-handoff lost completion ownership or failed drain"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
    fail "cannot remove completion-handoff mapping"
OWN_DM=0

# The preceding mapping independently proves a real published-ACK handoff and
# safe suspend/drain. This fresh mapping isolates terminal lower-WRITE failure;
# requiring another handoff here would make correctness depend on scheduling.
# Handoffs are timing-dependent. Keep the ordinary no-fault probe above at the
# product 64-record window, while this correctness-only fault mapping retains
# the minimum handoff-capable four-record window and its deterministic
# lower-attempt floor. Each 16,512-WRITE series has only eight known zero
# elisions, so at most four records per lower run guarantees at least
# ceil(16,504 / 4) = 4,126 lower WRITE attempts. Sixteen bounded passes therefore
# guarantee 66,016 attempts, which reaches the latest supported test ordinal
# 65,535. Any fault-session handoffs remain diagnostic only; native controlled
# interleaving separately covers failure while an offloaded batch is delivered.
completion_fault_window=4
completion_fault_nth=65535
completion_fault_max_passes=16
UUID="SWAPZ-TEST-$TOKEN-completionfault"
dmsetup create "$DMNAME" --uuid "$UUID" \
    --table "0 32768 swapz $LOWER 0 $completion_fault_window 0 2 0 1 $completion_fault_nth 2" ||
    fail "cannot create completion-handoff fault mapping"
OWN_DM=1
swapz_verify_owned_dm_node
fault_writer_rc=0
fault_passes=0
for ((fault_pass = 1; fault_pass <= completion_fault_max_passes; ++fault_pass)); do
    fault_passes=$fault_pass
    fault_writer_rc=0
    timeout --signal=TERM --kill-after=2s 30s "$ORACLE" \
        "/dev/mapper/$DMNAME" --parallel-write-series 128 128 \
        >>"$SESSION/completion-fault-writer.log" 2>&1 || fault_writer_rc=$?
    (( fault_writer_rc == 0 )) || break
done
(( fault_writer_rc == 1 )) ||
    fail "completion-handoff lower fault did not stop parallel writer: rc=$fault_writer_rc passes=$fault_passes"
swapz_capture_quiescent_io "$DMNAME" "/sys/block/$DISK/stat" 12 0.2 ||
    fail "completion-handoff fault did not become quiescent"
completion_fault_before="$SWAPZ_QUIET_STATUS"
fault_batches="$(status_u64 "$completion_fault_before" completion_offloaded_batches)"
fault_active="$(status_u64 "$completion_fault_before" completion_active)"
fault_failed="$(status_u64 "$completion_fault_before" failed)"
fault_calls="$(status_u64 "$completion_fault_before" write_fault_calls)"
fault_injected="$(status_u64 "$completion_fault_before" write_fault_injected)"
fault_upper_err="$(status_u64 "$completion_fault_before" upper_write_completed_err)"
if ! (( fault_active == 0 &&
       fault_failed == 1 &&
       fault_calls == completion_fault_nth &&
       fault_injected == 1 &&
       fault_upper_err > 0 )); then
    fail "completion-handoff fault invariant mismatch: offloaded=$fault_batches active=$fault_active failed=$fault_failed calls=$fault_calls injected=$fault_injected upper_err=$fault_upper_err passes=$fault_passes"
fi
timeout --signal=TERM --kill-after=2s 20s "$WRITE_PROBE" "/dev/mapper/$DMNAME" ||
    fail "post-handoff terminal target accepted a new WRITE"
completion_fault_after="$(dmsetup status "$DMNAME")"
(( $(status_u64 "$completion_fault_after" upper_write_completed_ok) ==
   $(status_u64 "$completion_fault_before" upper_write_completed_ok) &&
   $(status_u64 "$completion_fault_after" upper_write_completed_err) ==
   $(status_u64 "$completion_fault_before" upper_write_completed_err) + 1 )) ||
    fail "post-handoff terminal WRITE completion counters mismatch"
note "PASS_LOADED_COMPLETION_HANDOFF=offloaded:$completion_batches verified_pages:128 completed_writes:16512 active_after:0 fault_offloaded:$fault_batches fault_injected:1 post_failure_eio:1"
timeout --signal=TERM --kill-after=2s 10s dmsetup remove --retry "$DMNAME" ||
    fail "cannot remove completion-handoff fault mapping"
OWN_DM=0
