import time

from endstone.command import CommandSenderWrapper

from endstone_chunkize.generation.plan import GenerationPlan
from endstone_chunkize.generation.progress import RateTracker
from endstone_chunkize.util.dimensions import normalize_dimension_name
from endstone_chunkize.util.text import PREFIX, describe_message, format_duration, format_number

AREA_NAMES = tuple(f"chunkize{index}" for index in range(10))
FLUSH_TIMEOUT_SECONDS = 60
FLUSH_READY_MARKERS = ("commands.save-all.success", "ready to be copied")
LOAD_CHECK_SECONDS = 5.0


class AreaSlot:
    def __init__(self, name):
        self.name = name
        self.cell_index = -1
        self.cell = None
        self.pending = set()
        self.remaining = set()
        self.counted = set()
        self.deadline = 0.0
        self.settle_start = 0.0
        self.active = False
        self.freed_serial = -1


class GenerationTask:
    def __init__(self, plugin, settings, plan, dimension, watermark=0, skipped_chunks=0):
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
        self.slots = [AreaSlot(f"chunkize{index}") for index in range(settings.max_active_areas)]
        self.chunks_done = sum(cell.chunk_count for cell in plan.cells[:watermark])
        self.skipped_chunks = skipped_chunks
        self.rate = RateTracker()
        self.task = None
        self.paused = False
        self.serial = 0
        self.fail_streak = 0
        self.quiet_sender = None
        self.command_errors = []
        self.command_output = []
        self.chunks_since_flush = 0
        self.flushing = False
        self.flush_deadline = 0.0
        self.active_target = settings.min_active_areas
        self.area_ceiling = settings.max_active_areas
        self.last_load_check = time.monotonic()
        self.started_at = time.monotonic()
        self.last_save = time.monotonic()
        self.last_log = time.monotonic()

    @property
    def running(self):
        return self.task is not None

    @property
    def finished(self):
        return self.watermark >= len(self.plan.cells)

    def start(self):
        if self.task is not None:
            return
        self.paused = False
        self.next_cell = self.watermark
        self.completed_ahead.clear()
        self.retry_queue.clear()
        self.retried_cells.clear()
        self.retry_counted.clear()
        self.chunks_done = sum(cell.chunk_count for cell in self.plan.cells[: self.watermark])
        self.active_target = self.settings.min_active_areas
        self.area_ceiling = self.settings.max_active_areas
        self.started_at = time.monotonic()
        self.last_save = time.monotonic()
        self.last_log = time.monotonic()
        self.last_load_check = time.monotonic()
        self.clear_stale_areas()
        self.task = self.plugin.server.scheduler.run_task(
            self.plugin, self.tick, delay=1, period=self.settings.check_interval_ticks
        )

    def pause(self, by_user=True):
        self.stop_scheduler()
        self.release_slots()
        self.paused = True
        self.save_state(user_paused=by_user)

    def cancel(self):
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
                self.remove_area(slot)
            slot.active = False
            slot.pending.clear()
            slot.remaining.clear()
            slot.counted = set()
            slot.settle_start = 0.0
        self.next_cell = self.watermark
        self.completed_ahead.clear()
        self.retry_queue.clear()
        self.retried_cells.clear()
        self.retry_counted.clear()

    def tick(self):
        self.serial += 1
        now = time.monotonic()
        for slot in self.slots:
            if slot.active:
                self.check_slot(slot, now)
        if self.flushing:
            self.advance_flush(now)
        elif self.should_flush():
            self.begin_flush(now)
        else:
            self.adjust_concurrency(now)
            self.fill_slots(now)
        if self.task is None:
            return
        if self.finished and not self.flushing and not any(slot.active for slot in self.slots):
            self.finish()
            return
        if now - self.last_save >= self.settings.save_interval_seconds:
            self.last_save = now
            self.save_state(user_paused=False)
        if self.settings.log_interval_seconds > 0 and now - self.last_log >= self.settings.log_interval_seconds:
            self.last_log = now
            self.log_progress()

    def check_slot(self, slot, now):
        if not slot.pending:
            if slot.settle_start == 0.0:
                slot.settle_start = now
                return
            if now - slot.settle_start < self.settings.settle_seconds:
                return
            self.release_slot(slot)
            self.mark_complete(slot.cell_index)
            return
        if now < slot.deadline:
            return
        self.release_slot(slot)
        if slot.cell_index in self.retried_cells:
            skipped = slot.cell.chunk_count - len(slot.counted)
            self.skipped_chunks += skipped
            self.plugin.logger.warning(f"Batch {slot.cell_index} timed out twice, skipping {skipped} chunks")
            slot.pending.clear()
            slot.remaining.clear()
            slot.counted = set()
            self.mark_complete(slot.cell_index)
            return
        self.retried_cells.add(slot.cell_index)
        self.retry_queue.append(slot.cell_index)
        self.retry_counted[slot.cell_index] = slot.counted
        slot.pending.clear()
        slot.remaining.clear()
        slot.counted = set()

    def fill_slots(self, now):
        loaded = None
        active_count = sum(1 for slot in self.slots if slot.active)
        ceiling = min(self.active_target, self.settings.max_active_areas, self.area_ceiling)
        for slot in self.slots:
            if self.task is None:
                return
            if slot.active or slot.freed_serial >= self.serial:
                continue
            if active_count >= ceiling:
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
            slot.deadline = now + self.settings.cell_timeout_seconds
            slot.settle_start = 0.0
            if not self.add_area(slot):
                self.dispatch(f"execute in {self.dimension} run tickingarea remove {slot.name}")
                self.handle_area_failure(active_count)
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
            active_count += 1

    def handle_area_failure(self, active_count):
        self.fail_streak += 1
        if active_count > 0:
            self.area_ceiling = active_count
            self.active_target = active_count
            return
        if self.fail_streak >= 5:
            self.plugin.logger.error(
                "Could not create a ticking area, the world may be at its limit. "
                "Free up ticking areas or lower maxActiveAreas, then run /chunkize resume"
            )
            self.pause(by_user=True)

    def adjust_concurrency(self, now):
        if now - self.last_load_check < LOAD_CHECK_SECONDS:
            return
        self.last_load_check = now
        mspt = self.server_mspt()
        if mspt is None or mspt <= 0.0:
            self.active_target = min(self.settings.max_active_areas, self.area_ceiling)
            return
        target = self.settings.target_mspt
        if mspt > target:
            step = 2 if mspt > target * 1.3 else 1
            self.active_target -= step
        elif mspt < target * 0.8:
            if (
                self.active_target >= min(self.settings.max_active_areas, self.area_ceiling)
                and self.area_ceiling < self.settings.max_active_areas
            ):
                self.area_ceiling += 1
            self.active_target += 1
        upper = min(self.settings.max_active_areas, self.area_ceiling)
        self.active_target = max(self.settings.min_active_areas, min(self.active_target, upper))

    def server_mspt(self):
        try:
            return float(self.plugin.server.average_mspt)
        except (AttributeError, TypeError, ValueError):
            return None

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
        slot.freed_serial = self.serial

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

    def begin_flush(self, now):
        self.flushing = True
        self.flush_deadline = now + FLUSH_TIMEOUT_SECONDS
        self.dispatch("save hold")

    def advance_flush(self, now):
        if self.flush_ready():
            self.end_flush()
            return
        if now >= self.flush_deadline:
            self.plugin.logger.warning("World save did not confirm in time, resuming saves anyway")
            self.end_flush()

    def flush_ready(self):
        self.dispatch("save query")
        text = " ".join(describe_message(message) for message in (*self.command_output, *self.command_errors)).lower()
        return any(marker in text for marker in FLUSH_READY_MARKERS)

    def end_flush(self):
        self.flushing = False
        self.chunks_since_flush = 0
        self.dispatch("save resume")

    def abort_flush(self):
        if self.flushing:
            self.flushing = False
            self.dispatch("save resume")

    def on_chunk_load(self, chunk_x, chunk_z, dimension_name):
        if self.task is None:
            return
        if normalize_dimension_name(dimension_name) != self.dimension:
            return
        coord = (chunk_x, chunk_z)
        for slot in self.slots:
            if not slot.active:
                continue
            slot.pending.discard(coord)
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

    def command_sender(self):
        if self.quiet_sender is None:
            self.quiet_sender = CommandSenderWrapper(
                self.plugin.server.command_sender,
                on_message=self.command_output.append,
                on_error=self.command_errors.append,
            )
        return self.quiet_sender

    def dispatch(self, command_line):
        self.command_errors.clear()
        self.command_output.clear()
        try:
            handled = self.plugin.server.dispatch_command(self.command_sender(), command_line)
        except Exception:
            return False
        return handled and not self.command_errors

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
        if self.running:
            speed = self.rate.per_second()
            if speed >= 0.1:
                eta = format_duration(max(total - done, 0) / speed)
                lines.append(f"Speed: {speed:.1f} chunks/s, ETA: {eta}")
            else:
                lines.append("Speed: warming up")
            if self.flushing:
                lines.append("Flushing world save to disk")
            active_count = sum(1 for slot in self.slots if slot.active)
            mspt = self.server_mspt()
            load = f"{mspt:.0f} ms/tick" if mspt is not None else "unknown"
            lines.append(
                f"Active areas: {active_count} (target {self.active_target} of {self.settings.max_active_areas}), "
                f"server load {load}"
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
    sender = CommandSenderWrapper(
        plugin.server.command_sender,
        on_message=lambda message: None,
        on_error=lambda message: None,
    )
    for dimension in ("overworld", "nether", "the_end"):
        for name in AREA_NAMES:
            try:
                plugin.server.dispatch_command(sender, f"execute in {dimension} run tickingarea remove {name}")
            except Exception:
                return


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
    return GenerationTask(
        plugin,
        plugin.settings,
        plan,
        state["dimension"],
        watermark=state.get("watermark", 0),
        skipped_chunks=state.get("skippedChunks", 0),
    )
