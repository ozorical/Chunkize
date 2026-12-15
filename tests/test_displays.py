import json
import types

import numpy as np
import pytest
import simulation

from endstone_chunkize.display import progress_map
from endstone_chunkize.display.progress_bar import bar_status
from endstone_chunkize.display.progress_map import REDRAW_SECONDS, ProgressMap, ProgressRenderer
from endstone_chunkize.generation import progress, task
from endstone_chunkize.generation.plan import GenerationPlan
from endstone_chunkize.generation.task import GenerationTask


@pytest.fixture
def clock(monkeypatch):
    state = types.SimpleNamespace(now=1000.0)
    fake = types.SimpleNamespace(monotonic=lambda: state.now)
    monkeypatch.setattr(task, "time", fake)
    monkeypatch.setattr(progress, "time", fake)
    monkeypatch.setattr(progress_map, "time", fake)
    return state


def make_run(tmp_path, clock, radius=300):
    world = simulation.World()
    plugin = simulation.Plugin(tmp_path, world)
    settings = plugin.settings
    plan = GenerationPlan(0, 0, radius, "square", settings.cell_chunks, settings.edge_margin, 0)
    generation = GenerationTask(plugin, settings, plan, "overworld")
    plugin.generation_task = generation
    world.listener = generation.on_chunk_load
    generation.start()

    def advance(ticks):
        for _ in range(ticks):
            clock.now += 0.05
            plugin.step()

    return plugin, generation, advance


class Canvas:
    def __init__(self):
        self.images = []

    def draw_image(self, x, y, image):
        assert (x, y) == (0, 0)
        assert image.shape == (128, 128, 4) and image.dtype == np.uint8
        self.images.append(image)


def test_bar_follows_the_run(tmp_path, clock):
    assert bar_status(None) == ("idle", "Chunkize is idle", 0.0)
    plugin, generation, advance = make_run(tmp_path, clock, radius=1500)
    assert bar_status(generation)[0] == "running"
    advance(400)
    state, title, fraction = bar_status(generation)
    assert state == "running"
    assert "chunks/s" in title and 0.0 < fraction < 1.0
    generation.pause()
    assert bar_status(generation)[0] == "paused"
    generation.start()
    assert plugin.run(generation)
    assert bar_status(generation) == (
        "finished",
        f"Chunkize finished {generation.plan.total_chunks:,} chunks in overworld",
        1.0,
    )


def test_bar_shows_waiting_and_cancelled_runs(tmp_path, clock):
    plugin, generation, advance = make_run(tmp_path, clock)
    generation.waiting_for_players = True
    assert bar_status(generation)[0] == "waiting"
    generation.cancel()
    assert bar_status(generation)[0] == "idle"


def test_map_redraws_only_when_the_run_changes(tmp_path, clock):
    plugin, generation, advance = make_run(tmp_path, clock)
    plugin.shown_task = lambda: generation
    renderer = ProgressRenderer(plugin)
    canvas = Canvas()
    renderer.render(None, canvas, None)
    assert len(canvas.images) == 1
    renderer.render(None, canvas, None)
    assert len(canvas.images) == 1
    clock.now += REDRAW_SECONDS
    renderer.render(None, canvas, None)
    assert len(canvas.images) == 1
    advance(200)
    renderer.render(None, canvas, None)
    assert len(canvas.images) == 2
    assert not np.array_equal(canvas.images[0], canvas.images[1])


def test_map_keeps_quiet_with_nothing_to_show(tmp_path):
    plugin = types.SimpleNamespace(shown_task=lambda: None)
    renderer = ProgressRenderer(plugin)
    canvas = Canvas()
    renderer.render(None, canvas, None)
    assert canvas.images == []


@pytest.mark.parametrize("saved_seed, restored", [(42, True), (7, False)])
def test_saved_map_is_only_restored_in_the_same_world(tmp_path, saved_seed, restored):
    (tmp_path / "map.json").write_text(json.dumps({"id": 5, "seed": saved_seed}), encoding="utf-8")
    renderers = ["vanilla"]
    view = types.SimpleNamespace(
        id=5,
        renderers=list(renderers),
        remove_renderer=renderers.remove,
        add_renderer=renderers.append,
    )
    server = types.SimpleNamespace(level=types.SimpleNamespace(seed=42), get_map={5: view}.get)
    display = ProgressMap(types.SimpleNamespace(server=server, data_folder=tmp_path))
    display.restore()
    assert (display.view is view) == restored
    assert renderers == ([display.renderer] if restored else ["vanilla"])
