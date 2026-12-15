import numpy as np

SIZE = 128
OUTSIDE = (28, 31, 36, 255)
PENDING = (92, 96, 104, 255)
DONE = (67, 160, 71, 255)
ACTIVE = (255, 193, 7, 255)
SKIPPED = (229, 57, 53, 255)
ZONE = (66, 133, 244, 255)
CENTER = (255, 255, 255, 255)


def spiral_position(dx, dz):
    ring = np.maximum(np.abs(dx), np.abs(dz))
    span = 2 * ring
    before = np.where(ring > 0, (2 * ring - 1) ** 2, 0)
    offset = np.select(
        [dz == -ring, dx == ring, dz == ring],
        [dx + ring, span + dz + ring, 2 * span + ring - dx],
        3 * span + ring - dz,
    )
    return np.where(ring > 0, before + offset, 0)


class MapLayout:
    def __init__(self, plan):
        self.plan = plan
        self.xs = self.pixel_chunks(plan.center_x, plan.radius)
        self.zs = self.pixel_chunks(plan.center_z, plan.radius)
        chunk_x = self.xs[np.newaxis, :]
        chunk_z = self.zs[:, np.newaxis]
        inside = np.ones((SIZE, SIZE), dtype=bool)
        if plan.shape == "circle":
            dx = chunk_x * 16 + 8 - plan.center_x
            dz = chunk_z * 16 + 8 - plan.center_z
            inside = dx * dx + dz * dz <= plan.radius * plan.radius
        self.zone = np.zeros((SIZE, SIZE), dtype=bool)
        if plan.zone is not None:
            zone_low, zone_high = plan.zone[0], plan.zone[1]
            in_x = (chunk_x >= zone_low) & (chunk_x <= zone_high)
            in_z = (chunk_z >= zone_low) & (chunk_z <= zone_high)
            self.zone = in_x & in_z
        self.inside = inside & ~self.zone
        size = plan.cell_chunks
        center_cell_x = (plan.center_x >> 4) // size
        center_cell_z = (plan.center_z >> 4) // size
        self.center_cell = (center_cell_x, center_cell_z)
        self.spiral = spiral_position(chunk_x // size - center_cell_x, chunk_z // size - center_cell_z)
        self.center_pixel = (
            self.pixel_range(self.xs, plan.center_x >> 4),
            self.pixel_range(self.zs, plan.center_z >> 4),
        )

    def cell_position(self, cell):
        size = self.plan.cell_chunks
        dx = cell.min_chunk_x // size - self.center_cell[0]
        dz = cell.min_chunk_z // size - self.center_cell[1]
        return int(spiral_position(np.array(dx), np.array(dz)))

    @staticmethod
    def pixel_chunks(center, radius):
        low = (center - radius) >> 4
        span = ((center + radius) >> 4) - low + 1
        return low + np.floor((np.arange(SIZE) + 0.5) * span / SIZE).astype(np.int64)

    @staticmethod
    def pixel_range(axis, low, high=None):
        high = low if high is None else high
        start = int(np.searchsorted(axis, low, side="left"))
        end = int(np.searchsorted(axis, high, side="right"))
        if start >= end:
            start = min(start, SIZE - 1)
            end = start + 1
        return start, end

    def paint_cell(self, image, cell, color):
        x_start, x_end = self.pixel_range(self.xs, cell.min_chunk_x, cell.max_chunk_x)
        z_start, z_end = self.pixel_range(self.zs, cell.min_chunk_z, cell.max_chunk_z)
        image[z_start:z_end, x_start:x_end] = color


def paint(layout, watermark, done_ahead, active, skipped):
    cells = layout.plan.cells
    image = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
    image[:] = OUTSIDE
    if watermark < len(cells):
        frontier = layout.cell_position(cells[watermark])
        done = layout.spiral < frontier
    else:
        done = np.ones((SIZE, SIZE), dtype=bool)
    image[layout.inside & ~done] = PENDING
    image[layout.inside & done] = DONE
    image[layout.zone] = ZONE
    (x_start, x_end), (z_start, z_end) = layout.center_pixel
    image[z_start:z_end, x_start:x_end] = CENTER
    for index in done_ahead:
        layout.paint_cell(image, cells[index], DONE)
    for index in skipped:
        layout.paint_cell(image, cells[index], SKIPPED)
    for index in active:
        layout.paint_cell(image, cells[index], ACTIVE)
    return image
