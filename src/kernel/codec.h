/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef SWAPZ_EXTENT_CODEC_H
#define SWAPZ_EXTENT_CODEC_H

/*
 * swapz 4/8/16 KiB payload-extent helpers plus legacy serialized fixtures.
 *
 * Production kernel extents are data-only: descriptor, generation, sequence,
 * CRC, offset/length and GC authority live in bounded RAM. The serialized SWZ
 * header/record helpers below remain only for isolated userspace legacy codec
 * fixtures and are never a physical backing format or production publication
 * path. Real backing must remain preformatted SWAPSPACE2.
 *
 * No extent is authoritative before confirmed lower completion and ordered
 * RAM-authority publication. This is a codec, NOT an allocator or ownership
 * protocol.
 */
#ifdef __KERNEL__
#include <linux/types.h>
typedef u8 swapz_u8;
typedef u16 swapz_u16;
typedef u32 swapz_u32;
typedef u64 swapz_u64;
#else
#include <stdint.h>
typedef uint8_t swapz_u8;
typedef uint16_t swapz_u16;
typedef uint32_t swapz_u32;
typedef uint64_t swapz_u64;
#endif

/*
 * Production kernel publication is payload-only. Keep this compile-time
 * declaration so source/qualification checks can fail closed if an in-band
 * kernel representation is ever reintroduced. Legacy userspace fixture
 * encoders do not change this production contract.
 */
#define SWAPZ_CODEC_METADATA_ON_MEDIA 0U

#define SWAPZ_BLOCK_BYTES 4096U
#define SWAPZ_BLOCK_SHIFT 12U
#define SWAPZ_MAX_BLOCKS 4U
#define SWAPZ_MAX_EXTENT_BYTES (SWAPZ_MAX_BLOCKS * SWAPZ_BLOCK_BYTES)
#define SWAPZ_MAX_RECORDS 64U
#define SWAPZ_MAX_COMPRESSED 3568U
#define SWAPZ_MAGIC 0x005a5753U /* little endian "SWZ\\0" */
#define SWAPZ_ENCODING_LZ4 0U
#define SWAPZ_ENCODING_DELTA64 1U
/* delta64, then 8-byte byte-plane shuffle (predictor-shuffle.h), then LZ4. */
#define SWAPZ_ENCODING_DELTA64_SHUF8 2U
/* Decoded only from a reserved flag combination; never valid. */
#define SWAPZ_ENCODING_INVALID 0xffU
/*
 * payload_length_le: bits 0..13 length (<= SWAPZ_MAX_COMPRESSED), bit 15
 * delta64, bit 14 byte-plane shuffle. Bit 14 without bit 15 is reserved and
 * rejected by validation.
 */
#define SWAPZ_RECORD_DELTA64_FLAG 0x8000U
#define SWAPZ_RECORD_SHUF8_FLAG 0x4000U
#define SWAPZ_RECORD_LENGTH_MASK 0x3fffU

#ifndef __KERNEL__
/* Endian encoding is little-endian, independently of the host CPU. */
struct swapz_header {
	swapz_u32 magic_le;
	swapz_u16 flags_le; /* legacy serialized fixture: reserved, must be zero */
	swapz_u8 extent_blocks;
	swapz_u8 record_count;
	swapz_u32 sequence_le;
	swapz_u32 metadata_crc32c_le;
} __attribute__((packed));

struct swapz_record {
	swapz_u32 logical_page_le;
	swapz_u32 generation_le;
	swapz_u16 payload_offset_le;
	swapz_u16 payload_length_le;
	swapz_u32 payload_crc32c_le;
} __attribute__((packed));

/* Bounded in-RAM snapshot for the legacy codec's 16-byte header and up to
 * 64 descriptors. The descriptor image is never part of the detached lower
 * payload; the target must maintain its own lifetime/transaction ownership
 * across asynchronous writes, reads and garbage collection.
 */
#define SWAPZ_MAX_METADATA_BYTES \
	(sizeof(struct swapz_header) + \
	 SWAPZ_MAX_RECORDS * sizeof(struct swapz_record))

struct swapz_ram_extent_metadata {
	swapz_u16 length;
	swapz_u8 bytes[SWAPZ_MAX_METADATA_BYTES];
};

/* Host-side state is NEVER serialized or cast over disk memory. */
struct swapz_builder {
	swapz_u8 *bytes;
	swapz_u32 bytes_total;
	swapz_u16 payload_start;
	swapz_u8 extent_blocks;
	swapz_u8 count;
	swapz_u32 sequence;
	/* Last appended record metadata is host-side only. Production binds
	 * these fields into the staged RAM transaction before lower I/O. */
	swapz_u32 last_payload_crc32c;
	swapz_u16 last_payload_offset;
	swapz_u16 last_payload_length;
	swapz_u8 last_encoding;
	int sealed;
};

#endif /* !__KERNEL__ */

struct swapz_decoded {
	swapz_u32 logical_page;
	swapz_u32 generation;
	swapz_u32 payload_crc32c;
	swapz_u16 payload_offset;
	swapz_u16 payload_length;
	swapz_u8 encoding;
};

#ifndef __KERNEL__
/*
 * Builder owns an exclusive, writable bytes_total-byte extent until seal.
 * Append inputs own at least length readable bytes; inputs overlapping that
 * extent are rejected with -EINVAL (memcpy is not memmove). Unaligned buffers
 * are supported. No builder
 * operation is safe concurrently with mutation or consumption of that extent.
 */
int swapz_begin(struct swapz_builder *builder, void *bytes,
	      swapz_u32 bytes_total, swapz_u32 sequence);
int swapz_append(struct swapz_builder *builder, swapz_u32 logical_page,
	       swapz_u32 generation, const void *payload, swapz_u16 length);
int swapz_append_prehashed(struct swapz_builder *builder,
		       swapz_u32 logical_page, swapz_u32 generation,
		       const void *payload, swapz_u16 length,
		       swapz_u32 payload_crc32c);
int swapz_append_encoded(struct swapz_builder *builder,
		       swapz_u32 logical_page, swapz_u32 generation,
		       const void *payload, swapz_u16 length,
		       swapz_u8 encoding);
/* Legacy serialized-fixture fast path: skip only the duplicate-logical scan
 * after the fixture caller has proved window-wide uniqueness. Production
 * kernel publication uses swapz_ram_extent_* below and never serializes these
 * descriptors. Payload validation and CRC32C remain codec-owned. */
int swapz_append_encoded_unique(struct swapz_builder *builder,
		       swapz_u32 logical_page, swapz_u32 generation,
		       const void *payload, swapz_u16 length,
		       swapz_u8 encoding);
int swapz_append_prehashed_encoded(struct swapz_builder *builder,
		       swapz_u32 logical_page, swapz_u32 generation,
		       const void *payload, swapz_u16 length,
		       swapz_u32 payload_crc32c, swapz_u8 encoding);
/* Legacy serialized-fixture fast path: the caller has already proved this
 * logical page unique across the fixture builder's immutable batch. Production
 * kernel publication uses swapz_ram_extent_* below; all other legacy fixture
 * validation, capacity checks and payload writes match the generic append. */
int swapz_append_prehashed_encoded_unique(struct swapz_builder *builder,
		       swapz_u32 logical_page, swapz_u32 generation,
		       const void *payload, swapz_u16 length,
		       swapz_u32 payload_crc32c, swapz_u8 encoding);
int swapz_seal(struct swapz_builder *builder);
/* The exclusively owned, sealed extent remains a data-only lower image
 * after detach: the exact descriptor prefix is zeroed and retained in RAM.
 * Reattachment is for an exclusively owned RAM read/validation scratch ONLY,
 * never for a lower I/O buffer. Neither operation performs lower I/O or
 * publishes a mapping. Caller controls snapshot lifetime and synchronization.
 *
 * Failures do not modify extent contents or the supplied RAM metadata.
 * An attached image must have the same size/class as the original and an
 * all-zero descriptor prefix, or reattachment is refused.
 */
int swapz_detach_extent_metadata(
	struct swapz_builder *builder, struct swapz_ram_extent_metadata *metadata);
int swapz_attach_extent_metadata(
	void *extent, swapz_u32 bytes_total,
	const struct swapz_ram_extent_metadata *metadata);
/* Validate extent/header identity plus the metadata CRC only. Descriptor
 * semantic checks remain the caller's responsibility unless swapz_validate()
 * is used. This exists for publication paths that already walk every record. */
int swapz_validate_metadata_crc(const void *bytes, swapz_u32 bytes_total);
int swapz_validate(const void *bytes, swapz_u32 bytes_total);
/*
 * Legacy serialized-fixture API: reads/verifies only the fixture extent's
 * metadata prefix (its extent-relative block zero contains at most 1040
 * metadata bytes). This is never the physical SWAPSPACE2 header page and is
 * never used by the production kernel read path.
 */
int swapz_peek(const void *bytes, swapz_u32 bytes_total, swapz_u8 index,
	     struct swapz_decoded *out);
int swapz_lookup(const void *bytes, swapz_u32 bytes_total, swapz_u8 index,
	       struct swapz_decoded *out, const swapz_u8 **payload);
/* Caller must have authenticated immutable metadata with swapz_validate() or
 * swapz_validate_metadata_crc(). Descriptor lookup retains defensive bounds
 * checks, including nonzero generation and payload/metadata separation, but
 * deliberately does not hash the payload. payload may be NULL for metadata-only
 * storage; when non-NULL, bytes must span bytes_total so the returned pointer
 * names resident payload bytes. A metadata-CRC-only caller must still enforce
 * descriptor ordering/identity itself. A malformed record count is -EUCLEAN;
 * -ERANGE is reserved for an index outside an otherwise valid count. */
int swapz_lookup_validated_descriptor(const void *bytes, swapz_u32 bytes_total,
				    swapz_u8 index, struct swapz_decoded *out,
				    const swapz_u8 **payload);
/* Caller must have already completed swapz_validate() on this immutable image.
 * This still verifies the selected final payload CRC before returning it. */
int swapz_lookup_validated(const void *bytes, swapz_u32 bytes_total,
			 swapz_u8 index, struct swapz_decoded *out,
			 const swapz_u8 **payload);
#endif /* !__KERNEL__ */

swapz_u32 swapz_crc32c_bytes(const void *bytes, swapz_u32 length);

/*
 * Data-only compressed extent builder. The `bytes` buffer is the exact
 * lower-write image: no SWZ header, record table or other swapz metadata is
 * serialized to it. The caller owns both buffers exclusively until seal and
 * completed lower I/O; records must remain in bounded volatile RAM.
 *
 * A sealed builder is not persistent authority. The ordered engine must
 * publish verified descriptors into its authoritative RAM mappings only
 * after successful lower completion, and reject them on target teardown.
 * The read helper below is scratch-local and cannot reconstruct lost maps.
 */
struct swapz_ram_extent {
	swapz_u8 *bytes;                /* [bytes_total] lower-write payload area */
	struct swapz_decoded *records;  /* [record_capacity], NULL in unique mode */
	struct swapz_decoded last_record; /* transient; bind immediately to tx RAM */
	swapz_u32 bytes_total;
	swapz_u32 sequence;             /* volatile, never written to bytes */
	swapz_u16 payload_start;
	swapz_u8 record_capacity;
	swapz_u8 extent_blocks;
	swapz_u8 count;
	swapz_u8 sealed;
	swapz_u8 logical_pages_unique;
};

int swapz_ram_extent_begin(struct swapz_ram_extent *builder, void *bytes,
			   swapz_u32 bytes_total, swapz_u32 sequence,
			   struct swapz_decoded *records, swapz_u8 record_capacity);
/* Production fast path: the caller has already proved every logical page in
 * this extent unique. No descriptor array is required; last_record must be
 * bound into the staged transaction immediately after each successful append. */
int swapz_ram_extent_begin_unique(struct swapz_ram_extent *builder, void *bytes,
				  swapz_u32 bytes_total, swapz_u32 sequence,
				  swapz_u8 record_capacity);
int swapz_ram_extent_append(struct swapz_ram_extent *builder,
			    swapz_u32 logical_page, swapz_u32 generation,
			    const void *payload, swapz_u16 payload_length,
			    swapz_u8 encoding);
int swapz_ram_extent_append_prehashed(struct swapz_ram_extent *builder,
				      swapz_u32 logical_page,
				      swapz_u32 generation, const void *payload,
				      swapz_u16 payload_length,
				      swapz_u32 payload_crc32c, swapz_u8 encoding);
int swapz_ram_extent_seal(struct swapz_ram_extent *builder);
/* Payload pointer remains valid only while the sealed staging buffer lives.
 * Verify independently authoritative logical/generation identity and CRC;
 * never trust a mutable scratch descriptor across concurrent publication. */
int swapz_ram_extent_read(const struct swapz_ram_extent *builder,
			  swapz_u8 record_index, swapz_u32 logical_page,
			  swapz_u32 generation, const swapz_u8 **payload);

#endif
