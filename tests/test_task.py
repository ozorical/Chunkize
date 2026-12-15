import types

import pytest
import simulation

from endstone_chunkize.generation import progress, task
from endstone_chunkize.generation.plan import GenerationPlan
from endstone_chunkize.generation.task import PLAYER_CHECK_TICKS, GenerationTask, build_task_from_state
from endstone_chunkize.settings import Settings, write_mode


@pytest.fixture
def clock(monkeypatch):
    state = types.SimpleNamespace(now=1000.0)
    fake = types.SimpleNamespace(monotonic=lambda: state.now)
    monkeypatch.setattr(task, "time", fake)
    monkeypatch.setattr(progress, "time", fake)
    return state


def make_plugin(tmp_path, clock, **world_options):
    world = simulation.World(**world_options)
    plugin = simulation.Plugin(tmp_path, world)
    original_step = plugin.step

    def step():
        clock.now += 0.05
        original_step()

    plugin.step = step
    return plugin


def make_task(plugin, radius=300, shape="square", center=(0, 0), exclusion=0):
    settings = plugin.settings
    plan = GenerationPlan(center[0], center[1], radius, shape, settings.cell_chunks, settings.edge_margin, exclusion)
    return GenerationTask(plugin, settings, plan, "overworld")


def interior_chunks(plan):
    return {coord for cell in plan.cells for coord in cell.chunk_coords()}


def test_full_run_generates_every_chunk(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin)
    assert plugin.run(generation)
    assert interior_chunks(generation.plan) <= plugin.world.ever_loaded
    assert generation.chunks_done == generation.plan.total_chunks
    assert generation.skipped_chunks == 0
    assert plugin.world.areas == {}
    assert plugin.world.largest_area <= simulation.AREA_CHUNK_LIMIT
    assert plugin.progress_store.load() is None
    assert plugin.server.broadcasts


def test_circle_with_exclusion_zone_never_touches_the_zone(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=900, shape="circle", exclusion=400)
    assert plugin.run(generation)
    zone = range(-400 >> 4, (400 >> 4) + 1)
    assert not any(x in zone and z in zone for x, z in plugin.world.ever_loaded)
    assert interior_chunks(generation.plan) <= plugin.world.ever_loaded


def test_retried_batch_is_not_counted_twice(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.cell_timeout_seconds = 5
    generation = make_task(plugin, radius=200)
    first_cell = generation.plan.cells[0]
    plugin.world.slow_first_load[(first_cell.min_chunk_x, first_cell.min_chunk_z)] = 150
    assert plugin.run(generation)
    assert 0 in generation.retried_cells
    assert generation.chunks_done == generation.plan.total_chunks
    assert generation.skipped_chunks == 0


def test_stuck_chunks_are_skipped_and_reported(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.cell_timeout_seconds = 5
    generation = make_task(plugin, radius=200)
    first_cell = generation.plan.cells[0]
    stuck = (first_cell.min_chunk_x, first_cell.min_chunk_z)
    plugin.world.stalled.add(stuck)
    assert plugin.run(generation)
    assert generation.skipped_chunks == 1
    assert generation.chunks_done + generation.skipped_chunks == generation.plan.total_chunks
    assert any("timed out twice" in line for _, line in plugin.logger.lines)


def test_world_at_its_area_limit_still_finishes(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock, foreign_areas=7)
    generation = make_task(plugin)
    assert plugin.run(generation)
    assert generation.chunks_done == generation.plan.total_chunks
    assert interior_chunks(generation.plan) <= plugin.world.ever_loaded


def test_paused_run_resumes_from_saved_progress(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=400)
    plugin.generation_task = generation
    plugin.world.listener = generation.on_chunk_load
    generation.start()
    for _ in range(400):
        plugin.step()
    generation.pause(by_user=True)
    for _ in range(5):
        plugin.step()
    assert plugin.world.areas == {}
    state = plugin.progress_store.load()
    assert state["userPaused"] is True
    assert 0 < state["watermark"] < len(generation.plan.cells)

    resumed = build_task_from_state(plugin, state)
    assert plugin.run(resumed)
    assert resumed.chunks_done == resumed.plan.total_chunks
    assert interior_chunks(resumed.plan) <= plugin.world.ever_loaded


def test_area_names_are_never_reused_in_the_same_tick(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=500)
    assert plugin.run(generation)
    assert plugin.world.name_conflicts == 0


@pytest.mark.parametrize("mode", ["light", "medium", "intense"])
def test_batches_hold_their_area_for_the_full_settle_time(tmp_path, clock, mode):
    plugin = make_plugin(tmp_path, clock)
    write_mode(str(tmp_path), mode)
    plugin.settings = Settings(str(tmp_path))
    generation = make_task(plugin, radius=400)
    assert plugin.run(generation)
    assert plugin.world.holds
    assert min(plugin.world.holds) >= plugin.settings.settle_seconds * 20


def test_governor_settles_below_the_tick_target(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.server.mspt_base = 10.0
    plugin.server.mspt_per_area = 6.0
    generation = make_task(plugin, radius=1200)
    assert plugin.run(generation)
    history = plugin.world.area_history
    settled = history[len(history) // 4 : len(history) * 3 // 4]
    assert max(history) <= plugin.settings.max_active_areas
    assert 4 <= sum(settled) / len(settled) <= 6


def test_governor_ramps_up_within_seconds(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=1200)
    assert plugin.run(generation)
    history = plugin.world.area_history
    first_full = history.index(plugin.settings.max_active_areas)
    assert first_full <= 10 * 20


def test_rewind_forgets_progress_and_skips_ahead_of_the_watermark(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=200)
    generation.watermark = 2
    generation.skipped = {0: 3, 4: 5}
    generation.completed_ahead.add(5)
    generation.rewind()
    cells = generation.plan.cells
    assert generation.skipped == {0: 3}
    assert generation.skipped_chunks == 3
    assert generation.chunks_done == cells[0].chunk_count + cells[1].chunk_count - 3
    assert generation.next_cell == 2
    assert not generation.completed_ahead


def test_skipped_batches_survive_a_restart(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=200)
    generation.watermark = 2
    generation.skipped = {1: 4}
    generation.save_state(user_paused=True)
    resumed = build_task_from_state(plugin, plugin.progress_store.load())
    cells = resumed.plan.cells
    assert resumed.skipped == {1: 4}
    assert resumed.skipped_chunks == 4
    assert resumed.chunks_done + resumed.skipped_chunks == cells[0].chunk_count + cells[1].chunk_count


def test_progress_saved_before_skipped_cells_existed_still_loads(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=200)
    generation.watermark = 2
    generation.save_state(user_paused=True)
    state = plugin.progress_store.load()
    del state["skippedCells"]
    state["skippedChunks"] = 7
    resumed = build_task_from_state(plugin, state)
    assert resumed.skipped == {}
    assert resumed.skipped_chunks == 7


def test_players_first_mode_waits_for_an_empty_server(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.pause_while_players_online = True
    plugin.settings.resume_delay_seconds = 5
    plugin.server.online_players = ["ozz"]
    generation = make_task(plugin, radius=300)
    plugin.generation_task = generation
    plugin.world.listener = generation.on_chunk_load
    generation.start()
    for _ in range(400):
        plugin.step()
    assert generation.waiting_for_players
    assert not plugin.world.ever_loaded

    plugin.server.online_players = []
    for _ in range(90):
        plugin.step()
    assert generation.waiting_for_players
    assert plugin.run(generation)
    assert generation.chunks_done == generation.plan.total_chunks


def test_players_first_mode_steps_aside_mid_run_and_finishes_exactly(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.pause_while_players_online = True
    plugin.settings.resume_delay_seconds = 2
    generation = make_task(plugin, radius=500)
    plugin.generation_task = generation
    plugin.world.listener = generation.on_chunk_load
    generation.start()
    for _ in range(600):
        plugin.step()
    assert plugin.world.areas
    plugin.server.online_players = ["ozz"]
    for _ in range(PLAYER_CHECK_TICKS + 2):
        plugin.step()
    assert generation.waiting_for_players
    assert plugin.world.areas == {}
    adds_while_online = len(plugin.console.commands)
    for _ in range(300):
        plugin.step()
    assert len(plugin.console.commands) == adds_while_online
    assert plugin.progress_store.load()["userPaused"] is False

    plugin.server.online_players = []
    assert plugin.run(generation)
    assert generation.chunks_done == generation.plan.total_chunks
    assert interior_chunks(generation.plan) <= plugin.world.ever_loaded


def test_one_free_area_with_slow_chunks_never_pauses_the_run(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock, foreign_areas=9, max_delay=250)
    generation = make_task(plugin, radius=400)
    assert plugin.run(generation, max_ticks=40000)
    assert not generation.paused
    assert generation.chunks_done == generation.plan.total_chunks


def test_world_area_limit_costs_little_speed(tmp_path, clock):
    ticks = {}
    for areas in (7, 10):
        plugin = make_plugin(tmp_path, clock, foreign_areas=3)
        plugin.settings.max_active_areas = areas
        generation = make_task(plugin, radius=1200)
        assert plugin.run(generation)
        ticks[areas] = plugin.world.tick
    assert ticks[10] <= ticks[7] * 1.1


def test_world_without_any_free_area_pauses_with_an_error(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock, foreign_areas=10)
    generation = make_task(plugin)
    assert not plugin.run(generation, max_ticks=400)
    assert generation.paused
    assert any(level == "error" for level, _ in plugin.logger.lines)


def test_short_quiet_windows_get_past_a_stuck_chunk(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.pause_while_players_online = True
    plugin.settings.resume_delay_seconds = 0
    plugin.settings.cell_timeout_seconds = 10
    generation = make_task(plugin, radius=600)
    stuck = generation.plan.cells[2]
    plugin.world.stalled.add((stuck.min_chunk_x, stuck.min_chunk_z))
    plugin.generation_task = generation
    plugin.world.listener = generation.on_chunk_load
    generation.start()
    for _ in range(12):
        for players, seconds in (([], 15), (["ozz"], 5)):
            plugin.server.online_players = players
            for _ in range(seconds * 20):
                if plugin.generation_task is not None:
                    plugin.step()
    assert plugin.generation_task is None
    assert generation.skipped_chunks == 1
    assert generation.chunks_done + generation.skipped_chunks == generation.plan.total_chunks


def test_stepping_aside_keeps_batches_finished_ahead(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    generation = make_task(plugin, radius=600)
    first = generation.plan.cells[0]
    plugin.world.slow_first_load[(first.min_chunk_x, first.min_chunk_z)] = 900
    plugin.generation_task = generation
    plugin.world.listener = generation.on_chunk_load
    generation.start()
    for _ in range(500):
        plugin.step()
    ahead = set(generation.completed_ahead)
    assert generation.watermark == 0 and ahead
    generation.step_aside()
    assert ahead <= generation.completed_ahead


def test_pausing_a_waiting_run_is_no_longer_waiting(tmp_path, clock):
    plugin = make_plugin(tmp_path, clock)
    plugin.settings.pause_while_players_online = True
    plugin.server.online_players = ["ozz"]
    generation = make_task(plugin)
    plugin.generation_task = generation
    generation.start()
    plugin.step()
    assert generation.waiting_for_players
    generation.pause()
    assert not generation.waiting_for_players
    assert not any("Waiting" in line for line in generation.status_lines())
