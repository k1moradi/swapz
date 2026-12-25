#!/usr/bin/env python3
"""Source-only contract for RAM-only production metadata and SWAPSPACE2 backing.

This is not loaded or physical-media qualification. It prevents regression to
an in-band production metadata format while checking the protected lower range.
"""
from pathlib import Path
import os
import re
import shlex
import subprocess

# Only against a hang: on a busy computer a helper program can start very late.
HANG_GUARD_SECONDS = 180

ROOT = Path(__file__).resolve().parents[3]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# Check preprocessor visibility, not merely the order of textual markers.
# Direct includes are omitted only for this source-only projection; no fake
# kernel headers or native object qualification are implied.
LEGACY_CODEC_API = (
    "swapz_begin", "swapz_append", "swapz_append_prehashed",
    "swapz_append_encoded", "swapz_append_encoded_unique",
    "swapz_append_prehashed_encoded", "swapz_append_prehashed_encoded_unique",
    "swapz_seal", "swapz_detach_extent_metadata", "swapz_attach_extent_metadata",
    "swapz_validate_metadata_crc", "swapz_validate", "swapz_peek", "swapz_lookup",
    "swapz_lookup_validated_descriptor", "swapz_lookup_validated",
)
LEGACY_TYPES = ("swapz_header", "swapz_record", "swapz_builder",
                "swapz_ram_extent_metadata")
LEGACY_CODEC_HELPERS = (
    "swapz_le16", "swapz_le32", "swapz_payload_overlaps_extent",
    "swapz_get_header", "swapz_get_record_count", "swapz_record_ptr",
    "swapz_get_record", "swapz_put_record", "swapz_record_logical_le",
    "swapz_length_encoding", "swapz_encoding_length_flags", "swapz_decode_record",
    "swapz_append_validate", "swapz_append_validate_logical_page",
    "swapz_append_record", "swapz_append_crc", "swapz_append_encoded_checked",
)
LEGACY_AUTHORITY_API = ("swapz_read_authoritative_peeked_payload",
                        "swapz_read_authoritative_peeked")
PAYLOAD_CODEC_API = ("swapz_crc32c_bytes", "swapz_ram_extent_begin",
                     "swapz_ram_extent_begin_unique", "swapz_ram_extent_append",
                     "swapz_ram_extent_append_prehashed", "swapz_ram_extent_seal",
                     "swapz_ram_extent_read")
PROFILES = ((),)


def project(source, kernel, guards=()):
    # The actual C preprocessor handles nesting, elif/else and line splices.
    source = re.sub(r"(?m)^\s*#\s*include[^\n]*$", "", source)
    macros = (*guards, "__KERNEL__") if kernel else guards
    result = subprocess.run(
        [*shlex.split(os.environ.get("CC", "cc")), "-E", "-P", "-nostdinc",
         "-x", "c", *["-D" + name for name in macros], "-"],
        input=source, text=True, capture_output=True, check=True, timeout=HANG_GUARD_SECONDS,
    )
    return result.stdout


def identifiers(source):
    return set(re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", source))


def check_legacy_boundary(name, source, guards=()):
    kernel_source = project(source, True, guards)
    tokens = identifiers(kernel_source)
    legacy = (LEGACY_CODEC_API + LEGACY_CODEC_HELPERS + LEGACY_TYPES +
              LEGACY_AUTHORITY_API + ("swapz_disk_sequence",))
    leaked = sorted(tokens.intersection(legacy))
    require(not leaked, f"{name}: legacy kernel identifiers {leaked}")
    if name.startswith("codec"):
        require(set(PAYLOAD_CODEC_API) <= tokens,
                f"{name}: payload-only API missing")
    else:
        require({"swapz_finish", "swapz_finish_raw", "swapz_verify_raw",
                 "swapz_read_authoritative_payload"} <= tokens,
                f"{name}: ordinary authority API missing")
    if name == "authority.c":
        finish = kernel_source.split("int swapz_finish(", 1)[1].split(
            "int swapz_finish_raw(", 1)[0]
        require(re.search(r"data_only\s*=\s*tx->compressed_data_only\s*!=\s*0;"
                          r"\s*if\s*\(!data_only\)\s*\{\s*error\s*=\s*-EUCLEAN;"
                          r"\s*goto fail;\s*\}", finish) is not None,
                "authority.c: kernel serialized transaction refusal missing")
        require("metadata_end" not in identifiers(finish) and
                "metadata_bytes" not in identifiers(finish) and
                "record->compressed_metadata_bound" in finish and
                "previous_end = decoded.payload_offset" in finish,
                "authority.c: legacy metadata arithmetic or missing RAM checks")


def verify_legacy_isolation():
    sources = {name: (ROOT / "src/kernel" / name).read_text(encoding="utf-8")
               for name in ("codec.c", "codec.h", "authority.c", "authority.h")}
    for guards in PROFILES:
        for name, source in sources.items():
            check_legacy_boundary(name, source, guards)
    # Both the old serialized fixtures and the shared RAM API must still exist
    # in the host path; exclusion must not become blanket deletion.
    for name in ("codec.c", "codec.h"):
        require(set(LEGACY_CODEC_API + LEGACY_TYPES + PAYLOAD_CODEC_API) <=
                identifiers(project(sources[name], False)),
                f"{name}: host fixture API missing")
    for name in ("authority.c", "authority.h"):
        require(set(LEGACY_AUTHORITY_API) <= identifiers(project(sources[name], False)),
                f"{name}: host authority fixture API missing")
    controls = (
        ("codec.c", "#ifndef __KERNEL__\nstatic inline void swapz_decode_record",
         "#if 1\nstatic inline void swapz_decode_record", "legacy kernel identifiers"),
        ("codec.h", "#ifndef __KERNEL__\n/* Endian encoding",
         "#if 1\n/* Endian encoding", "legacy kernel identifiers"),
        ("codec.h", "#ifndef __KERNEL__\n/*\n * Builder owns",
         "#if 1\n/*\n * Builder owns", "legacy kernel identifiers"),
        ("authority.c", "#ifndef __KERNEL__\nstatic swapz_u32 swapz_disk_sequence",
         "#if 1\nstatic swapz_u32 swapz_disk_sequence", "legacy kernel identifiers"),
        ("authority.c", "#ifndef __KERNEL__\nint swapz_read_authoritative_peeked_payload",
         "#if 1\nint swapz_read_authoritative_peeked_payload", "legacy kernel identifiers"),
        ("authority.h", "#ifndef __KERNEL__\n/*\n * Legacy userspace-fixture",
         "#if 1\n/*\n * Legacy userspace-fixture", "legacy kernel identifiers"),
        ("authority.c", "#else\n\tif (!data_only) {\n\t\t/* Userspace-only legacy",
         "#endif\n#if 1\n\tif (!data_only) {\n\t\t/* Userspace-only legacy",
         "legacy kernel identifiers"),
        ("authority.c", "/* Production compressed publication is RAM-authoritative only. */\n\tif (!data_only)",
         "/* Production compressed publication is RAM-authoritative only. */\n\tif (0)",
         "kernel serialized transaction refusal missing"),
    )
    for name, before, after, reason in controls:
        source = sources[name]
        require(source.count(before) == 1, f"{name}: ineffective isolation control")
        try:
            check_legacy_boundary(name, source.replace(before, after))
        except AssertionError as error:
            require(reason in str(error), f"{name}: unexpected isolation failure {error}")
        else:
            raise AssertionError(f"{name}: legacy isolation control survived")
    print(f"PASS: legacy codec kernel exclusion profiles={len(PROFILES)} negatives={len(controls)}")


# The narrow read-planning helpers remain callable by the host mapping fixtures.
# Production uses the cache-aware planner and the bounded chain instead.
HOST_ENGINE_API = (
    "swapz_engine_required_read_range", "swapz_engine_coalesced_span",
    "swapz_engine_coalesce_read_pair",
)
PRODUCTION_ENGINE_API = (
    "swapz_engine_required_read_range_cached", "swapz_engine_seed_read_range",
    "swapz_engine_coalesce_read_chain", "swapz_engine_read_page",
)


def check_engine_boundary(name, source, guards=()):
    kernel_tokens = identifiers(project(source, True, guards))
    host_tokens = identifiers(project(source, False, guards))
    leaked = sorted(kernel_tokens.intersection(HOST_ENGINE_API))
    require(not leaked, f"{name}: host engine API leaked into kernel {leaked}")
    require(set(HOST_ENGINE_API) <= host_tokens,
            f"{name}: host engine API missing")
    require(set(PRODUCTION_ENGINE_API) <= kernel_tokens and
            set(PRODUCTION_ENGINE_API) <= host_tokens,
            f"{name}: shared production engine API missing")


def verify_engine_isolation():
    sources = {name: (ROOT / "src/kernel" / name).read_text(encoding="utf-8")
               for name in ("engine.c", "engine.h")}
    controls = 0
    for name, source in sources.items():
        for guards in PROFILES:
            check_engine_boundary(name, source, guards)
        mutations = []
        for symbol in HOST_ENGINE_API:
            anchor = "#ifndef __KERNEL__\nint " + symbol + "("
            for guard, reason in (("#if 1", "host engine API leaked into kernel"),
                                  ("#if 0", "host engine API missing")):
                require(source.count(anchor) == 1,
                        f"{name}: ineffective engine isolation control {symbol}")
                mutations.append((source.replace(anchor, guard + "\nint " + symbol + "("), reason))
        for symbol in PRODUCTION_ENGINE_API:
            mutant = re.sub(r"\b" + symbol + r"\b", symbol + "_mutant", source)
            require(mutant != source, f"{name}: ineffective production API control")
            mutations.append((mutant, "shared production engine API missing"))
        for mutant, reason in mutations:
            try:
                check_engine_boundary(name, mutant)
            except AssertionError as error:
                require(reason in str(error), f"{name}: unexpected engine isolation failure {error}")
            else:
                raise AssertionError(f"{name}: engine isolation control survived")
            controls += 1
    print(f"PASS: host engine kernel exclusion profiles={len(PROFILES)} negatives={controls}")


def main() -> None:
    verify_legacy_isolation()
    verify_engine_isolation()
    codec = (ROOT / "src/kernel/codec.h").read_text(encoding="utf-8")
    authority = (ROOT / "src/kernel/authority.h").read_text(encoding="utf-8")
    authority_source = (ROOT / "src/kernel/authority.c").read_text(encoding="utf-8")
    target = (ROOT / "src/kernel/dm-target.c").read_text(encoding="utf-8")
    primary = (ROOT / "src/userspace/swapz-primary.c").read_text(encoding="utf-8")
    declarations = re.findall(
        r"(?m)^#define SWAPZ_CODEC_METADATA_ON_MEDIA ([01])U$", codec
    )
    require(declarations == ["0"],
            "Production kernel compressed extents must keep metadata off media")
    engine_header = (ROOT / "src/kernel/engine.h").read_text(encoding="utf-8")
    require(
        "Targeted READ: RAM descriptors locate only the required lower "
        "payload blocks." in engine_header and
        "metadata 4KiB plus" not in engine_header,
        "Targeted READ comments must not imply an on-media metadata block")
    engine = (ROOT / "src/kernel/engine.c").read_text(encoding="utf-8")
    append = engine.split("static int swapz_append_page(", 1)[1].split(
        "\nstatic int swapz_page_valid(", 1)[0]
    require(append.count("swapz_page_valid(page)") == 1 and
            append.index("swapz_page_valid(page)") <
            append.index("page->payload_crc32c_valid") and
            append.count("swapz_ram_extent_append_prehashed(") == 1,
            "Both hashed and prehashed unique-page appends must revalidate "
            "engine page semantics before copying compressed payloads")
    require("swapz_u32 payload_crc32c;" in authority,
            "Compressed payload CRC must remain authoritative volatile RAM state")
    finish = authority_source.split("int swapz_finish(", 1)[1].split(
        "\nint swapz_finish_raw(", 1)[0]
    kernel_guard = finish.index("#ifdef __KERNEL__")
    legacy_validator = finish.index("swapz_validate_metadata_crc")
    require(
        kernel_guard < legacy_validator and
        "if (!data_only) {" in finish[kernel_guard:legacy_validator] and
        "error = -EUCLEAN;" in finish[kernel_guard:legacy_validator],
        "Kernel publication must reject legacy serialized extent metadata before "
        "the userspace-fixture validator can run")
    require(
        "swapz_read_authoritative_payload(" in engine and
        "swapz_peek(" not in engine and
        "swapz_lookup_validated" not in engine,
        "Production engine reads must use RAM descriptors, never serialized "
        "lower-media metadata lookup")
    require("_Static_assert(sizeof(struct swapz_map) == 20" in authority,
            "Capacity accounting requires the 20-byte RAM mapping record")
    require("static u64 swapz_authority_metadata_ram_bytes(" in target and
            "sizeof(struct swapz_map_chunk *) + sizeof(swapz_u32)" in target and
            "sizeof(swapz_u16) + 2U * sizeof(swapz_u8)" in target and
            "8U * sizeof(swapz_u32) + sizeof(swapz_u16) +" in target and
            "3U * sizeof(swapz_u8));" in target,
            "Production must expose the exact geometry-scaled RAM authority footprint")
    require("return (u64)chunks * sizeof(struct swapz_map_chunk);" in target and
            "swapz_map_chunk_count(ctx->logical_pages) +" in target and
            "authority_metadata_ram_max=%llu map_chunks=%u" in target,
            "Status must tell what the map takes now and at most")
    require("authority_metadata_ram=%llu" in target and
            "read_payload_cache_ram=%llu " in target,
            "Runtime status must expose cached authority and payload-cache RAM bytes")
    require(
        "swapz_linux_swap_header_parse(block, device_bytes, &layout)" in target and
        "swapz_configure_linux_swap_layout(ctx, block, &layout)" in target,
        "Physical backing must parse the full ordinary SWAPSPACE2 layout into RAM")
    require(
        "swapz_backing_range_valid(ctx, block, blocks)" in target and
        "ctx->segment_backing_pages" in target,
        "Lower I/O must remain segment-contained for sparse clean-segment mapping")
    require(
        "swapz_primary_run_mkswap(mkswap_fd, mapper_fd)" in primary and
        "swapz_primary_run_mkswap(mkswap_fd, target_fd)" not in primary,
        "mkswap must remain mapper-only and must never target the raw SWAPSPACE2 fd")
    physical_probe = (ROOT / "tests/tools/physical-swap-probe.py").read_text(
        encoding="utf-8")
    require(
        '_run(["mkswap", "--", mapper], timeout=30)' in physical_probe and
        '_run(["mkswap", "--", target[' not in physical_probe and
        'SWAP_SIGNATURE = b"SWAPSPACE2"' in physical_probe,
        "Physical test must format only the owned mapper and require SWAPSPACE2")

    # A null or invalid asynchronous write slot must be rejected before
    # its lower-image pointer is read while building the dm_io request.
    async_write = target.split("static int swapz_submit_inflight_write(", 1)[1]
    validation = async_write.index("if (!inflight ||")
    image_binding = async_write.index("req.mem.ptr.vma = inflight->run.bytes;")
    require(
        image_binding > validation and
        "inflight->run.bytes" not in async_write[:validation],
        "Async lower WRITE must validate slot before dereferencing its image")

    # Reject an invalid read-slot block range before forming a pointer
    # outside the slot's allocated scratch image.
    async_read = target.split("static int swapz_submit_read_slot_range(", 1)[1]
    read_validation = async_read.index("if (!blocks || first_block >=")
    read_binding = async_read.index("req.mem.ptr.vma = slot->engine.read_scratch +")
    require(
        read_binding > read_validation and
        "slot->engine.read_scratch +" not in async_read[:read_validation],
        "Async lower READ must validate block range before scratch offset")

    disk_identity = target.index('is_nullb = !strncmp(')
    io_client = target.index("ctx->io_client = dm_io_client_create();", disk_identity)
    disk_classification = target[disk_identity:io_client]
    require("ctx->backing->bdev->bd_disk->disk_name + 5" in disk_classification
            and "if (!*disk_suffix)" in disk_classification
            and "*disk_suffix < '0' || *disk_suffix > '9'" in disk_classification,
            "Synthetic null_blk classification must require a decimal index")
    require(
        "if (!is_nullb && !bdev_is_partition(ctx->backing->bdev)) {" in
            disk_classification,
        "Real SWAPSPACE2 backing must be a partition, not a whole disk")
    # Native Linux swap headers live at the kernel base-page boundary. A
    # 4KiB payload-only mapper must never qualify on a different PAGE_SIZE.
    require("#if PAGE_SIZE != SWAPZ_BLOCK_BYTES" in target and
            '#error "swapz requires 4KiB PAGE_SIZE"' in target,
            "Kernel must reject non-4KiB native swap-page geometry at build time")
    require("module_param_named(physical_ram_metadata_qualified" in target,
            "Physical RAM qualification must be an immutable module-load token")
    require("if (!is_nullb && !swapz_physical_ram_metadata_qualified) {" in
            target[disk_identity:io_client],
            "Real backing must retain the loaded-qualification interlock")

    lifecycle = primary.index("static int swapz_primary_run_mutating_action(")
    mutation_lock = primary.index(
        "mutation_lock_fd = swapz_primary_mutation_lock();", lifecycle)
    require("SWAPZ_PHYSICAL_RAM_METADATA_QUALIFIED" not in
            primary[lifecycle:mutation_lock],
            "Primary lifecycle must not depend on a source-mutating qualification flag")
    loader = primary.index("int swapz_primary_load_qualified_module(")
    loader_end = primary.index("\nstatic int swapz_primary_manifest_equal(", loader)
    loader_scope = primary[loader:loader_end]
    require(
        "allow_physical_backing=1 physical_ram_metadata_qualified=1" in
        loader_scope and
        "/sys/module/dm_swapz/parameters/physical_ram_metadata_qualified" in
        loader_scope,
        "Qualified primary loading must set and verify the runtime token")

    # Mutable lifecycle ownership is same-boot RAM state. Persistent storage
    # may retain signed qualification evidence, but it must not become a
    # physical-parent admission dependency or swapz on-partition metadata.
    require(
        "#define SWAPZ_PRIMARY_RUNTIME_STATE_BASE \\\n"
        "\tSWAPZ_PRIMARY_EXECUTION_RUNTIME_DIRECTORY" in primary,
        "Production lifecycle state must stay under the /run runtime directory")
    require(
        "report_fd = swapz_primary_recovery_base_open(\n"
        "\t\tSWAPZ_PRIMARY_QUALIFICATION_BASE, 0);" in primary,
        "Persistent qualification evidence must use a descriptor separate from "
        "volatile runtime state without pinning a legacy recovery-path name")
    require(
        "return (unsigned long)type == TMPFS_MAGIC;" in primary,
        "Production lifecycle state must require a RAM-backed tmpfs filesystem")
    require(
        "int state_fd, int lock_fd, int report_fd" in primary,
        "Qualification import must keep state and persistent evidence descriptors separate")
    for obsolete_recovery_gate in (
        "separate-physical-recovery-parent",
        "target-recovery-parent-separation",
        "swapz_primary_recovery_parent_separation_valid",
    ):
        require(
            obsolete_recovery_gate not in primary,
            f"Obsolete physical recovery-disk gate remains: {obsolete_recovery_gate}")

    runtime_preflight = primary.split(
        "static int swapz_primary_runtime_state_preflight(", 1)[1].split(
        "\nstatic int swapz_primary_mutation_lock_at(", 1)[0]
    require(
        "swapz_primary_runtime_state_base_open" not in runtime_preflight and
        "SWAPZ_PRIMARY_RUNTIME_STATE_BASE" in runtime_preflight,
        "Read-only runtime-state preflight must inspect without creating /run state")

    require(
        "runtime_state_missing = 1;" in runtime_preflight and
        "swapz_primary_runtime_state_parent_open()" in runtime_preflight and
        "No state directory means no ownership marker can exist yet." in
        runtime_preflight,
        "First-use plan must safely admit an absent /run/swapz without creating it")
    require(
        "#define SWAPZ_PRIMARY_EXECUTION_RUNTIME_PARENT \"/run\"" in primary,
        "Runtime-state parent identity must stay fixed at /run")

    # DM property consumers must see the allocated lower data range, not
    # the reserved SWAPSPACE2 header or discarded segment-alignment tail.
    iterator = target.split("static int swapz_iterate_devices(", 1)[1].split(
        "\nstatic void swapz_io_hints(", 1)[0]
    require("swapz_backing_data_sector(ctx, 0)" in iterator and
            "(sector_t)ctx->physical_blocks * SWAPZ_SECTORS" in iterator,
            "iterate_devices must report data-start and data-length separately")
    require("(ctx->data_start_block + ctx->physical_blocks)" not in iterator,
            "iterate_devices must exclude the protected swap header")
    require("ctx->backing_last_page" not in iterator and
            "while (segment < ctx->segment_count)" in iterator and
            "ctx->segment_backing_pages[segment - 1U]" in iterator and
            "(sector_t)(segment - start_segment) *" in iterator,
            "Sparse iterate_devices must report only contiguous clean runs")

    # Every submitted lower data I/O must widen the protected-page offset
    # before adding a data block. A cast after u32 addition could silently
    # wrap large address spaces back to physical block zero.
    require(
        "return ((sector_t)ctx->data_start_block + data_block) * "
        "SWAPZ_SECTORS;" in target,
        "The shared backing-data sector helper must widen before addition")
    require(
        target.count("region.sector = swapz_backing_data_sector(ctx,") == 4,
        "Synchronous, async WRITE, parallel READ and async READ must use "
        "the same protected-page sector conversion")
    trim = target.split("static int swapz_trim_pass(", 1)[1].split(
        "\nstatic void swapz_trim_when_quiet(", 1)[0]
    require("sector_t run_start = swapz_backing_data_sector(" in trim,
            "TRIM must retain the same protected-page address translation")
    require(
        "(sector_t)(ctx->data_start_block +" not in target,
        "Never add 32-bit protected-page offsets before widening")

    print("PASS: RAM-only production metadata and protected SWAPSPACE2 data range")


if __name__ == "__main__":
    main()
