import itertools

import numpy as np
import pytest

from endstone_chunkize.display.map_image import (
    ACTIVE,
    CENTER,
    DONE,
    OUTSIDE,
    PENDING,
    SIZE,
    SKIPPED,
    ZONE,
    MapLayout,
    paint,
    spiral_position,
)
from endstone_chunkize.generation.plan import GenerationPlan, ring_cells


def pixels(image, color):
    return int(np.all(image == np.array(color, dtype=np.uint8), axis=-1).sum())


def test_spiral_position_matches_the_ring_walk():
    expected = 0
    for ring in range(8):
        for cell_x, cell_z in ring_cells(0, 0, ring):
            assert int(spiral_position(np.array(cell_x), np.array(cell_z))) == expected
            expected += 1


@pytest.mark.parametrize(
    "center, radius, shape, cell_chunks, exclusion",
    list(itertools.product([(0, 0), (-333, 1250), (4100, -77)], [150, 1600], ["square", "circle"], [8, 6], [0, 400])),
)
def test_cells_are_in_spiral_order(center, radius, shape, cell_chunks, exclusion):
    plan = GenerationPlan(center[0], center[1], radius, shape, cell_chunks, 1, exclusion)
    layout = MapLayout(plan)
    positions = [layout.cell_position(cell) for cell in plan.cells]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)


def test_fresh_run_is_pending_and_finished_run_is_done():
    plan = GenerationPlan(0, 0, 1000, "square", 8, 1, 0)
    layout = MapLayout(plan)
    fresh = paint(layout, 0, (), (), ())
    assert fresh.shape == (SIZE, SIZE, 4)
    assert fresh.dtype == np.uint8
    assert pixels(fresh, PENDING) + pixels(fresh, CENTER) == SIZE * SIZE
    finished = paint(layout, len(plan.cells), (), (), ())
    assert pixels(finished, DONE) + pixels(finished, CENTER) == SIZE * SIZE


def test_progress_grows_outward_from_the_center():
    plan = GenerationPlan(0, 0, 1000, "square", 8, 1, 0)
    layout = MapLayout(plan)
    half = paint(layout, len(plan.cells) // 2, (), (), ())
    assert 0 < pixels(half, DONE) < SIZE * SIZE
    middle = SIZE // 2
    assert tuple(half[middle + 3, middle + 3]) == DONE
    assert tuple(half[0, 0]) == PENDING


def test_active_skipped_and_ahead_cells_are_marked():
    plan = GenerationPlan(0, 0, 1000, "square", 8, 1, 0)
    layout = MapLayout(plan)
    image = paint(layout, 0, done_ahead=[5], active=[1, 2], skipped=[9])
    assert pixels(image, ACTIVE) > 0
    assert pixels(image, SKIPPED) > 0
    assert pixels(image, DONE) > 0


def test_huge_runs_still_show_active_batches():
    plan = GenerationPlan(0, 0, 50000, "square", 8, 1, 0)
    layout = MapLayout(plan)
    image = paint(layout, 10, (), active=[10, 11], skipped=())
    assert pixels(image, ACTIVE) >= 1


def test_circle_corners_and_exclusion_zone():
    plan = GenerationPlan(0, 0, 1200, "circle", 8, 1, 400)
    layout = MapLayout(plan)
    image = paint(layout, 0, (), (), ())
    assert tuple(image[0, 0]) == OUTSIDE
    assert pixels(image, ZONE) > 0
    middle = SIZE // 2
    assert tuple(image[middle + 5, middle + 5]) == ZONE


@pytest.mark.parametrize("center", [(0, 8), (8, 0), (-5, 13)])
def test_map_covers_exactly_the_planned_chunks(center):
    plan = GenerationPlan(center[0], center[1], 300, "square", 8, 1, 0)
    layout = MapLayout(plan)
    cells = list(plan.cells)
    assert (layout.xs[0], layout.xs[-1]) == (min(c.min_chunk_x for c in cells), max(c.max_chunk_x for c in cells))
    assert (layout.zs[0], layout.zs[-1]) == (min(c.min_chunk_z for c in cells), max(c.max_chunk_z for c in cells))
