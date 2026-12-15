import time

from endstone_chunkize.generation.governor import Governor
from endstone_chunkize.generation.plan import GenerationPlan
from endstone_chunkize.generation.progress import RateTracker
from endstone_chunkize.util.dimensions import normalize_dimension_name
from endstone_chunkize.util.text import PREFIX, format_duration, format_number

TICKS_PER_SECOND = 20
AREA_NAMES = tuple(f"chunkize{index}" for index in range(10))
FLUSH_TIMEOUT_TICKS = 60 * TICKS_PER_SECOND
FLUSH_QUERY_TICKS = 5
FLUSH_READY_MARKERS = ("commands.save-all.success", "ready to be copied")
LOAD_CHECK_TICKS = 40
AREA_RETRY_TICKS = 20
PLAYER_CHECK_TICKS = 20


class AreaSlot:
    def __init__(self, name):
        self.name = name
        self.cell_index = -1
        self.cell = None
        self.pending = set()
        self.remaining = set()
        self.counted = set()
        self.deadline = 0
        self.loaded_tick = 0
        self.freed_tick = -1
        self.active = False

    def reset(self):
        self.pending = set()
        self.remaining = set()
        self.counted = set()


class GenerationTask:
    def __init__(self, plugin, settings, plan, dimension, watermark=0, skipped=None, skipped_before=0):
        self.plugin = plugin
        self.settings = settings
        self.plan = plan
        self.dimension = dimension
        self.watermark = watermark
        self.next_cell = watermark
        self.completed_ahead = set()
        self.retry_queue = []
        self.retried_cells = set()
        self.retry_counted = {}
        self.skipped = dict(skipped or {})
        self.skipped_before = skipped_before
        self.chunks_done = 0
        self.slots = [AreaSlot(f"chunkize{index}") for index in range(settings.max_active_areas)]
        self.settle_ticks = settings.settle_seconds * TICKS_PER_SECOND
        self.timeout_ticks = settings.cell_timeout_seconds * TICKS_PER_SECOND
        self.rate = RateTracker()
        self.task = None
        self.paused = False
        self.cancelled = False
        self.ticks = 0
        self.fail_streak = 0
        self.next_area_attempt = 0
        self.chunks_since_flush = 0
        self.flushing = False
        self.flush_deadline = 0
        self.next_flush_query = 0
        self.governor = self.new_governor()
        self.next_load_check = 0
        self.waiting_for_players = False
        self.empty_since = None
        self.next_player_check = 0
        self.started_at = time.monotonic()
        self.last_save = time.monotonic()
        self.last_log = time.monotonic()
        self.rewind()

    def new_governor(self):
        return Governor(self.settings.min_active_areas, self.settings.max_active_areas, self.settings.target_mspt)

    @property
    def running(self):
        return self.task is not None

    @property
    def finished(self):
        return self.watermark >= len(self.plan.cells)

    @property
    def skipped_chunks(self):
        return self.skipped_before + sum(self.skipped.values())

    def rewind(self):
        self.next_cell = self.watermark
        self.completed_ahead.clear()
        self.retry_queue.clear()
        self.retried_cells.clear()
        self.retry_counted.clear()
        self.skipped = {index: count for index, count in self.skipped.items() if index < self.watermark}
        self.chunks_done = self.plan.chunks_before(self.watermark) - self.skipped_chunks

    def start(self):
        if self.task is not None:
            return
        self.paused = False
        self.rewind()
        self.governor = self.new_governor()
        self.next_load_check = self.ticks + LOAD_CHECK_TICKS
        self.next_area_attempt = self.ticks
        self.waiting_for_players = False
        self.empty_since = None
        self.next_player_check = self.ticks
        self.started_at = time.monotonic()
        self.last_save = time.monotonic()
        self.last_log = time.monotonic()
        self.clear_stale_areas()
        self.task = self.plugin.server.scheduler.run_task(self.plugin, self.tick, delay=1, period=1)

    def pause(self, by_user=True):
        self.stop_scheduler()
        self.release_slots()
        self.paused = True
        self.waiting_for_players = False
        self.save_state(user_paused=by_user)

    def cancel(self):
        self.cancelled = True
        self.stop_scheduler()
        self.release_slots()
        self.plugin.progress_store.clear()

    def stop_scheduler(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None

    def release_slots(self):
        self.abort_flush()
        for slot in self.slots:
            if slot.active:
                self.release_slot(slot)
            slot.reset()
        self.rewind()

    def tick(self):
        self.ticks += 1
        if self.settings.pause_while_players_online and self.ticks >= self.next_player_check:
            self.next_player_check = self.ticks + PLAYER_CHECK_TICKS
            self.check_players()
        if self.waiting_for_players:
            return
        for slot in self.slots:
            if slot.active:
                self.check_slot(slot)
        if self.flushing:
            self.advance_flush()
        elif self.should_flush():
            self.begin_flush()
        else:
            self.adjust_concurrency()
            self.fill_slots()
        if self.task is None:
            return
        if self.finished and not self.flushing and not any(slot.active for slot in self.slots):
            self.finish()
            return
        now = time.monotonic()
        if now - self.last_save >= self.settings.save_interval_seconds:
            self.last_save = now
            self.save_state(user_paused=False)
        if self.settings.log_interval_seconds > 0 and now - self.last_log >= self.settings.log_interval_seconds:
            self.last_log = now
            self.log_progress()

    def check_players(self):
        if self.plugin.server.online_players:
            self.empty_since = None
            if not self.waiting_for_players:
                self.step_aside()
            return
        if not self.waiting_for_players:
            return
        if self.empty_since is None:
            self.empty_since = self.ticks
        if self.ticks - self.empty_since >= self.settings.resume_delay_seconds * TICKS_PER_SECOND:
            self.waiting_for_players = False
            self.empty_since = None
            self.governor = self.new_governor()
            self.next_load_check = self.ticks + LOAD_CHECK_TICKS
            self.plugin.logger.info("The server is empty, generation carries on")

    def step_aside(self):
        self.abort_flush()
        for slot in self.slots:
            if slot.active:
                self.release_slot(slot)
                self.requeue(slot)
        self.retry_queue.sort()
        self.waiting_for_players = True
        self.save_state(user_paused=False)
        self.plugin.logger.info("Players are online, generation waits until the server is empty")

    def check_slot(self, slot):
        if not slot.pending:
            if self.ticks - slot.loaded_tick >= self.settle_ticks:
                self.release_slot(slot)
                self.mark_complete(slot.cell_index)
            return
        if self.ticks < slot.deadline:
            return
        self.release_slot(slot)
        if slot.cell_index in self.retried_cells:
            skipped = slot.cell.chunk_count - len(slot.counted)
            self.skipped[slot.cell_index] = skipped
            self.plugin.logger.warning(f"Batch {slot.cell_index} timed out twice, skipping {skipped} chunks")
            slot.reset()
            self.mark_complete(slot.cell_index)
            return
        self.retried_cells.add(slot.cell_index)
        self.requeue(slot)

    def requeue(self, slot):
        self.retry_queue.append(slot.cell_index)
        self.retry_counted[slot.cell_index] = slot.counted
        slot.reset()

    def fill_slots(self):
        if self.ticks < self.next_area_attempt:
            return
        loaded = None
        occupied = sum(1 for slot in self.slots if slot.active or slot.freed_tick >= self.ticks)
        for slot in self.slots:
            if slot.active or slot.freed_tick >= self.ticks:
                continue
            if occupied >= self.governor.limit:
                return
            cell_index = self.peek_next_cell()
            if cell_index is None:
                return
            cell = self.plan.cells[cell_index]
            if loaded is None:
                loaded = self.loaded_chunk_set()
            pending = {coord for coord in cell.area_coords() if coord not in loaded}
            remaining = {coord for coord in cell.chunk_coords() if coord in pending}
            slot.cell_index = cell_index
            slot.cell = cell
            slot.deadline = self.ticks + self.timeout_ticks
            slot.loaded_tick = self.ticks
            if not self.add_area(slot):
                self.dispatch(f"execute in {self.dimension} run tickingarea remove {slot.name}")
                self.handle_area_failure(occupied)
                return
            self.fail_streak = 0
            self.take_next_cell()
            slot.pending = pending
            slot.remaining = remaining
            slot.counted = self.retry_counted.pop(cell_index, set())
            already_loaded = [
                coord for coord in cell.chunk_coords() if coord not in remaining and coord not in slot.counted
            ]
            if already_loaded:
                slot.counted.update(already_loaded)
                self.chunks_done += len(already_loaded)
                self.rate.record(len(already_loaded))
            slot.active = True
            occupied += 1

    def handle_area_failure(self, occupied):
        if occupied > 0:
            self.governor.area_limit_reached(occupied)
            return
        self.fail_streak += 1
        self.next_area_attempt = self.ticks + AREA_RETRY_TICKS
        if self.fail_streak >= 5:
            self.plugin.logger.error(
                "Could not create a ticking area, the world may be at its limit. "
                "Free up ticking areas or lower maxActiveAreas, then run /chunkize resume"
            )
            self.pause(by_user=True)

    def adjust_concurrency(self):
        if self.ticks < self.next_load_check:
            return
        self.next_load_check = self.ticks + LOAD_CHECK_TICKS
        self.governor.observe(self.plugin.server.average_mspt)

    def peek_next_cell(self):
        if self.retry_queue:
            return self.retry_queue[0]
        if self.next_cell < len(self.plan.cells):
            return self.next_cell
        return None

    def take_next_cell(self):
        if self.retry_queue:
            return self.retry_queue.pop(0)
        index = self.next_cell
        self.next_cell += 1
        return index

    def release_slot(self, slot):
        self.remove_area(slot)
        slot.active = False
        slot.freed_tick = self.ticks

    def mark_complete(self, cell_index):
        self.chunks_since_flush += self.plan.cells[cell_index].chunk_count
        self.completed_ahead.add(cell_index)
        while self.watermark in self.completed_ahead:
            self.completed_ahead.discard(self.watermark)
            self.watermark += 1

    def should_flush(self):
        if self.chunks_since_flush <= 0:
            return False
        if self.settings.flush_interval_chunks <= 0:
            return False
        if self.chunks_since_flush >= self.settings.flush_interval_chunks:
            return True
        return self.finished and not any(slot.active for slot in self.slots)

    def begin_flush(self):
        self.flushing = True
        self.flush_deadline = self.ticks + FLUSH_TIMEOUT_TICKS
        self.next_flush_query = self.ticks + FLUSH_QUERY_TICKS
        self.dispatch("save hold")

    def advance_flush(self):
        if self.ticks < self.next_flush_query:
            return
        self.next_flush_query = self.ticks + FLUSH_QUERY_TICKS
        if self.flush_ready():
            self.end_flush()
            return
        if self.ticks >= self.flush_deadline:
            self.plugin.logger.warning("World save did not confirm in time, resuming saves anyway")
            self.end_flush()

    def flush_ready(self):
        self.dispatch("save query")
        text = self.plugin.console.text()
        return any(marker in text for marker in FLUSH_READY_MARKERS)

    def end_flush(self):
        self.flushing = False
        self.chunks_since_flush = 0
        self.dispatch("save resume")

    def abort_flush(self):
        if self.flushing:
            self.flushing = False
            self.dispatch("save resume")

    def on_chunk_load(self, chunk_x, chunk_z, dimension):
        coord = (chunk_x, chunk_z)
        waiting = [slot for slot in self.slots if slot.active and coord in slot.pending]
        if not waiting or normalize_dimension_name(dimension) != self.dimension:
            return
        for slot in waiting:
            slot.pending.discard(coord)
            if not slot.pending:
                slot.loaded_tick = self.ticks
            if coord in slot.remaining:
                slot.remaining.discard(coord)
                if coord not in slot.counted:
                    slot.counted.add(coord)
                    self.chunks_done += 1
                    self.rate.record(1)

    def loaded_chunk_set(self):
        dimension = self.resolve_dimension()
        if dimension is None:
            return set()
        return {(chunk.x, chunk.z) for chunk in dimension.loaded_chunks}

    def resolve_dimension(self):
        for dimension in self.plugin.server.level.dimensions:
            if normalize_dimension_name(dimension) == self.dimension:
                return dimension
        return None

    def add_area(self, slot):
        cell = slot.cell
        min_x = cell.area_min_chunk_x * 16
        min_z = cell.area_min_chunk_z * 16
        max_x = cell.area_max_chunk_x * 16 + 15
        max_z = cell.area_max_chunk_z * 16 + 15
        return self.dispatch(
            f"execute in {self.dimension} run tickingarea add {min_x} 0 {min_z} {max_x} 0 {max_z} {slot.name} true"
        )

    def remove_area(self, slot):
        self.dispatch(f"execute in {self.dimension} run tickingarea remove {slot.name}")

    def clear_stale_areas(self):
        for name in AREA_NAMES:
            self.dispatch(f"execute in {self.dimension} run tickingarea remove {name}")

    def dispatch(self, command_line):
        return self.plugin.console.run(command_line)

    def save_state(self, user_paused):
        self.plugin.progress_store.save(
            {
                "dimension": self.dimension,
                "centerX": self.plan.center_x,
                "centerZ": self.plan.center_z,
                "radius": self.plan.radius,
                "shape": self.plan.shape,
                "cellChunks": self.plan.cell_chunks,
                "edgeMargin": self.plan.edge_margin,
                "exclusionRadius": self.plan.exclusion_radius,
                "watermark": self.watermark,
                "skippedChunks": self.skipped_chunks,
                "skippedCells": {str(index): count for index, count in self.skipped.items()},
                "totalChunks": self.plan.total_chunks,
                "chunksDone": self.chunks_done,
                "userPaused": user_paused,
            }
        )

    def finish(self):
        self.stop_scheduler()
        self.plugin.progress_store.clear()
        elapsed = format_duration(time.monotonic() - self.started_at)
        total = format_number(self.chunks_done)
        self.plugin.logger.info(f"Generation finished: {total} chunks processed in {elapsed}")
        self.plugin.server.broadcast_message(f"{PREFIX}Finished pregenerating {total} chunks in {self.dimension}")
        self.plugin.generation_task = None

    def progress_snapshot(self):
        total = self.plan.total_chunks
        done = min(self.chunks_done + self.skipped_chunks, total)
        percent = done / total * 100.0 if total else 100.0
        return done, total, percent

    def status_lines(self):
        done, total, percent = self.progress_snapshot()
        state = "running" if self.running else "paused"
        lines = [
            f"{PREFIX}{self.dimension} ({state})",
            f"Progress: {percent:.1f}% ({format_number(done)} / {format_number(total)} chunks)",
        ]
        if self.waiting_for_players:
            if self.empty_since is None:
                lines.append("Waiting for every player to leave (pauseWhilePlayersOnline)")
            else:
                wait = self.settings.resume_delay_seconds - (self.ticks - self.empty_since) // TICKS_PER_SECOND
                lines.append(f"The server is empty, carrying on in {format_duration(max(wait, 0))}")
        elif self.running:
            speed = self.rate.per_second()
            if speed >= 0.1:
                eta = format_duration(max(total - done, 0) / speed)
                lines.append(f"Speed: {speed:.1f} chunks/s, ETA: {eta}")
            else:
                lines.append("Speed: warming up")
            if self.flushing:
                lines.append("Flushing world save to disk")
            active_count = sum(1 for slot in self.slots if slot.active)
            lines.append(
                f"Active areas: {active_count} (target {self.governor.limit} of {self.settings.max_active_areas}), "
                f"server load {self.plugin.server.average_mspt:.1f} ms/tick"
            )
        lines.append(
            f"Center: {self.plan.center_x}, {self.plan.center_z} | "
            f"Radius: {format_number(self.plan.radius)} | Shape: {self.plan.shape}"
        )
        if self.plan.exclusion_radius:
            lines.append(
                f"CRABSMP mode: keeping {format_number(self.plan.exclusion_radius)} blocks around 0, 0 untouched"
            )
        if self.skipped_chunks:
            lines.append(f"Skipped chunks: {format_number(self.skipped_chunks)}")
        return lines

    def log_progress(self):
        done, total, percent = self.progress_snapshot()
        speed = self.rate.per_second()
        eta = format_duration(max(total - done, 0) / speed) if speed >= 0.1 else "unknown"
        self.plugin.logger.info(
            f"{self.dimension}: {percent:.1f}% ({format_number(done)}/{format_number(total)} chunks), "
            f"{speed:.1f} chunks/s, ETA {eta}"
        )


def clear_abandoned_areas(plugin):
    for dimension in ("overworld", "nether", "the_end"):
        for name in AREA_NAMES:
            plugin.console.run(f"execute in {dimension} run tickingarea remove {name}")


def build_task_from_state(plugin, state):
    plan = GenerationPlan(
        state["centerX"],
        state["centerZ"],
        state["radius"],
        state["shape"],
        state["cellChunks"],
        state.get("edgeMargin", plugin.settings.edge_margin),
        state.get("exclusionRadius", 0),
    )
    skipped = {int(index): count for index, count in state.get("skippedCells", {}).items()}
    return GenerationTask(
        plugin,
        plugin.settings,
        plan,
        state["dimension"],
        watermark=state.get("watermark", 0),
        skipped=skipped,
        skipped_before=state.get("skippedChunks", 0) - sum(skipped.values()),
    )
