// SPDX-License-Identifier: GPL-2.0-only
/* Only included by the source-composed host fixtures. No production API or
 * hook. The ordinary writer and prepare/complete loop are unchanged; just
 * their private plan call is routed to a test-owned, certified alternative.
 * The fixture is serialized and its input bytes live for the entire call. */
struct same_window_stats {
	unsigned cases, searched, selected, executed, saved, blocks, requests;
	unsigned baseline_cold, chosen_cold, baseline_scan, chosen_scan;
	clock_t quote_ticks, write_ticks;
};
static struct same_window_stats same_tiny, same_matched, same_directed, same_real;

/* A bounded prefix/suffix DP is only a way to propose legal classes/takes.
 * The exact authority quote proves both placements. The prefix must already
 * end at the writer's natural segment boundary: no artificial close, extra
 * lower request or extra publication is allowed. No GC-dependent plan. */
static int choose_same_window(const struct swapz_compressed_page *pages,
			      const struct selection *baseline,
			      struct capacity_choice *choice)
{
	const struct placement *current = &baseline->compressed;
	unsigned raw = baseline->count - baseline->candidates;
	memset(choice, 0, sizeof(*choice));
	if (baseline->gc || baseline->open >= authority.segment_count ||
	    baseline->cursor / SWAPZ_SEGMENT_BLOCKS != baseline->open ||
	    current->requests != 2 || !current->holes || current->extents < raw ||
	    current->extents - raw >= baseline->candidates)
		return 0;
	for (swapz_u8 cut = 1; cut < baseline->candidates; ++cut) {
		struct placement alternative = {0};
		swapz_u32 end;
		int error = quote_placement_split(&authority, pages, baseline->count,
			baseline->candidates, baseline->cap, cut, &alternative);
		if (error || alternative.extents != current->extents ||
		    alternative.payload_reads > current->payload_reads ||
		    alternative.groups > current->groups || alternative.requests != current->requests ||
		    capacity(&alternative) >= capacity(current) ||
		    capacity(&alternative) >= capacity(&baseline->raw))
			continue;
		/* With two requests, starting in OPEN and ending the prefix in
		 * OPEN proves there is no intermediate rotation or forced split.
		 * The next extent must actually require the natural run break. */
		if (alternative.start[0] != baseline->cursor ||
		    alternative.start[cut - 1U] / SWAPZ_SEGMENT_BLOCKS != baseline->open ||
		    alternative.start[cut] / SWAPZ_SEGMENT_BLOCKS == baseline->open)
			continue;
		end = alternative.start[cut - 1U] + alternative.blocks[cut - 1U];
		if (end / SWAPZ_SEGMENT_BLOCKS == baseline->open &&
		    end % SWAPZ_SEGMENT_BLOCKS + alternative.blocks[cut] <= SWAPZ_SEGMENT_BLOCKS)
			continue;
		if (!choice->split || capacity(&alternative) < capacity(&choice->placement) ||
		    (capacity(&alternative) == capacity(&choice->placement) &&
		     alternative.payload_reads < choice->placement.payload_reads)) {
			choice->placement = alternative;
			choice->split = cut;
		}
	}
	return 0;
}

static int same_observe(const struct swapz_compressed_page *pages,
			const struct selection *baseline, const struct oracle_cost *oracle,
			struct same_window_stats *stats)
{
	struct capacity_choice choice;
	clock_t start = clock();
	CHECK(choose_same_window(pages, baseline, &choice) == 0);
	stats->quote_ticks += clock() - start;
	++stats->cases;
	stats->searched += !!baseline->compressed.holes;
	if (choice.split) {
		CHECK(oracle->same_m_capacity + baseline->count - baseline->candidates <= capacity(&choice.placement));
		++stats->selected;
		stats->saved += capacity(&baseline->compressed) - capacity(&choice.placement);
	}
	return 0;
}

struct same_window_execution {
	const struct selection *baseline;
	const struct capacity_choice *choice;
	const struct swapz_compressed_page *pages;
	unsigned plan_calls;
};
static struct same_window_execution *same_active;

/* Called at exactly the existing private plan site. On the first run use the
 * certified classes/takes, including a legal next extent that causes the
 * existing natural break. On later runs retain the ordinary planner and
 * re-quote after the actual preceding publication. No extra writer call. */
static int round148_plan(struct swapz_engine *e,
			 const struct swapz_compressed_page *pages,
			 swapz_u8 compressed, swapz_u8 cap, swapz_u8 *groups)
{
	struct same_window_execution *active = same_active;
	if (active) {
		const struct selection *baseline = active->baseline;
		const struct capacity_choice *choice = active->choice;
		const struct placement *placement = &choice->placement;
		unsigned offset = active->plan_calls ? choice->split : 0;
		if (active->plan_calls > 1 || e != &engine || e->authority != baseline->owner ||
		    fixture_owner_epoch != baseline->owner_epoch || cap != baseline->cap ||
		    pages != active->pages + offset || compressed != baseline->candidates - offset ||
		    authority.gc_allocation || authority.dead_segment_recycle != baseline->recycle ||
		    authority.dead_segment_recycle_opaque != baseline->recycle_opaque)
			return -ESTALE;
		for (unsigned i = offset; i < baseline->count; ++i)
			if (maps[active->pages[i].logical_page].generation != baseline->generation[i])
				return -ESTALE;
		++active->plan_calls;
		if (!offset) {
			unsigned entry = 0;
			*groups = 0;
			while (entry < compressed) {
				unsigned end = entry + 1U;
				swapz_u8 blocks = placement->blocks[entry];
				swapz_u32 reads;
				while (end < compressed && placement->start[end] == placement->start[entry]) ++end;
				if (swapz_fit_count(pages, end, entry, blocks, cap, 1, &reads) != end - entry)
					return -EUCLEAN;
				e->plan_classes[*groups] = blocks;
				e->plan_takes[*groups] = end - entry;
				++*groups;
				entry = end;
			}
			return 0;
		} else {
			struct placement suffix = {0};
			int error = quote_placement(&authority, pages, baseline->count - offset,
				compressed, cap, &suffix);
			if (error) return error;
			for (unsigned i = offset; i < baseline->count; ++i)
				if (suffix.start[i - offset] != placement->start[i] ||
				    suffix.blocks[i - offset] != placement->blocks[i])
					return -ESTALE;
		}
	}
	return swapz_engine_plan_bounded_policy(pages, compressed, cap,
		e->plan_classes, e->plan_takes, groups, 1, 1, e->authority->next_block);
}

static int execute_same_window(const struct swapz_compressed_page *pages,
			       const struct selection *baseline,
			       const struct capacity_choice *choice, swapz_u8 *done)
{
	struct capacity_choice fresh;
	struct same_window_execution execution = {baseline, choice, pages, 0};
	int error;
	*done = 0;
	if (same_active || !choice->split || selection_current(pages, baseline->count, baseline->cap, baseline) ||
	    choose_same_window(pages, baseline, &fresh) || fresh.split != choice->split ||
	    memcmp(&fresh.placement, &choice->placement, sizeof(fresh.placement)))
		return -ESTALE;
	same_active = &execution;
	error = swapz_engine_write_window_batched_read_cap(&engine, pages, baseline->count, done, baseline->cap);
	same_active = NULL;
	if (!error && (execution.plan_calls != 2 || *done != baseline->count)) return -EUCLEAN;
	return error;
}

static int same_verify_placement(const struct swapz_compressed_page *pages,
				const struct selection *baseline, const struct capacity_choice *choice,
				struct same_window_stats *stats)
{
	unsigned blocks = disk.write_blocks, requests = disk.write_calls;
	unsigned long long holes = authority.alignment_hole_blocks_foreground;
	swapz_u8 done;
	clock_t start = clock();
	CHECK(execute_same_window(pages, baseline, choice, &done) == 0 && done == baseline->count);
	stats->write_ticks += clock() - start;
	CHECK(disk.write_blocks - blocks == choice->placement.extents);
	CHECK(disk.write_calls - requests == choice->placement.requests);
	CHECK(authority.alignment_hole_blocks_foreground - holes == choice->placement.holes);
	for (unsigned i = 0; i < done; ++i)
		CHECK(maps[pages[i].logical_page].valid && maps[pages[i].logical_page].generation == baseline->generation[i] + 1U &&
		      maps[pages[i].logical_page].start_block == choice->placement.start[i] &&
		      maps[pages[i].logical_page].extent_blocks == choice->placement.blocks[i]);
	++stats->executed;
	stats->blocks += choice->placement.extents;
	stats->requests += choice->placement.requests;
	return 0;
}

static void same_print(const char *label, const struct same_window_stats *s)
{
	fprintf(stderr,"R148_SAME_WINDOW %s cases=%u searched=%u selected=%u executed=%u avoided_tail=%u actual_blocks=%u requests=%u cold_before=%u cold_after=%u scan_before=%u scan_after=%u quote_cpu_s=%.6f write_cpu_s=%.6f\n",
		label,s->cases,s->searched,s->selected,s->executed,s->saved,s->blocks,s->requests,
		s->baseline_cold,s->chosen_cold,s->baseline_scan,s->chosen_scan,
		(double)s->quote_ticks/CLOCKS_PER_SEC,(double)s->write_ticks/CLOCKS_PER_SEC);
}

/* Inject a legitimate late generation change after the actual first run's
 * publication, never before staging. This must not cause prefix replay. */
static unsigned same_late_logical, same_late_calls;
static void same_late_generation(void *opaque, swapz_u8 published)
{
	(void)opaque; (void)published;
	if (!same_late_calls++) {
		if (swapz_discard_page(&authority, same_late_logical)) abort();
	}
}
static int measure_payload_reads(const struct swapz_compressed_page *, unsigned, unsigned, unsigned *, unsigned *);
static int same_directed_execute(const struct swapz_compressed_page *pages, unsigned count, unsigned cap, unsigned cursor)
{
	struct selection baseline;
	struct capacity_choice choice;
	unsigned before, cold = 0, scan = 0, chosen_cold = 0, chosen_scan = 0;
	swapz_u8 done, first_cut = 0;
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	CHECK(choose_same_window(pages, &baseline, &choice) == 0);
	if (!choice.split) return 0;
	for (unsigned i = 0; i < count; ++i)
		if (baseline.compressed.start[i] / SWAPZ_SEGMENT_BLOCKS == baseline.open) ++first_cut;
	CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages, count, &done, cap) == 0 && done == count);
	CHECK(measure_payload_reads(pages, count, cap, &cold, &scan) == 0);
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	CHECK(same_verify_placement(pages, &baseline, &choice, &same_directed) == 0);
	CHECK(measure_payload_reads(pages, count, cap, &chosen_cold, &chosen_scan) == 0);
	CHECK(chosen_cold <= cold && chosen_scan <= scan);
	same_directed.baseline_cold += cold; same_directed.chosen_cold += chosen_cold;
	same_directed.baseline_scan += scan; same_directed.chosen_scan += chosen_scan;
	fprintf(stderr,"R148_WITNESS count=%u cap=%u cursor=%u baseline_cut=%u candidate_cut=%u M=%u C_before=%u C_after=%u requests=%u cold=%u/%u scan=%u/%u\n",
		count,cap,cursor,first_cut,choice.split,choice.placement.extents,capacity(&baseline.compressed),capacity(&choice.placement),choice.placement.requests,cold,chosen_cold,scan,chosen_scan);
	/* Refuse stale before any reservation; no callback on unknown recycle. */
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	before = disk.write_calls;
	CHECK(swapz_discard_page(&authority, pages[0].logical_page) == 0);
	CHECK(execute_same_window(pages, &baseline, &choice, &done) == -ESTALE && !done && disk.write_calls == before);
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	programs[choice.placement.start[choice.split]/SWAPZ_SEGMENT_BLOCKS] = 1;
	authority.dead_segment_recycle = recycle_failure; recycle_calls = 0;
	before = disk.write_calls;
	CHECK(execute_same_window(pages, &baseline, &choice, &done) == -ESTALE && !done && !recycle_calls && disk.write_calls == before);
	/* Actual second lower-write failure: first committed prefix survives. */
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	disk.fail_write_on_call = disk.write_calls + 2U;
	CHECK(execute_same_window(pages, &baseline, &choice, &done) == -EIO && done == choice.split);
	for (unsigned i = 0; i < count; ++i) CHECK(maps[i].valid == (i < done));
	CHECK(!authority.in_flight && !authority.batch_pending);
	disk.fail_write_on_call = 0;
	{
		swapz_u8 retried = 0;
		CHECK(swapz_engine_write_window_batched_read_cap(&engine, pages + done, count - done, &retried, cap) == 0 && retried == count - done);
	}
	for (unsigned i = 0; i < count; ++i) CHECK(maps[i].valid && maps[i].generation == 1);
	/* Late generation after real publication: no second reservation or I/O. */
	CHECK(fixture(cursor) == 0);
	CHECK(select_placement(pages, count, cap, &baseline) == 0);
	same_late_logical = pages[choice.split].logical_page; same_late_calls = 0;
	engine.io.write_published = same_late_generation;
	before = disk.write_calls;
	CHECK(execute_same_window(pages, &baseline, &choice, &done) == -ESTALE && done == choice.split);
	CHECK(disk.write_calls == before + 1U && same_late_calls == 1 && !authority.in_flight && !authority.batch_pending);
	for (unsigned i = 0; i < done; ++i) CHECK(maps[i].valid && maps[i].generation == 1);
	engine.io.write_published = NULL;
	fprintf(stderr,"R148_SAME_WINDOW_FAULTS_PASS cut=%u stale_callback_second_EIO_late_generation\n",choice.split);
	return 0;
}
