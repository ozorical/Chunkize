from array import array


def ring_cells(center_x, center_z, ring):
    if ring == 0:
        yield center_x, center_z
        return
    span = 2 * ring
    x = center_x - ring
    z = center_z - ring
    for step in range(span):
        yield x + step, z
    for step in range(span):
        yield x + span, z + step
    for step in range(span):
        yield x + span - step, z + span
    for step in range(span):
        yield x, z + span - step


def zone_chunks(exclusion_radius):
    if exclusion_radius <= 0:
        return None
    low = -exclusion_radius >> 4
    high = exclusion_radius >> 4
    return low, high, low, high


def clear_of_zone(low_x, high_x, low_z, high_z, zone):
    if zone is None:
        return True
    zone_min_x, zone_max_x, zone_min_z, zone_max_z = zone
    return high_x < zone_min_x or low_x > zone_max_x or high_z < zone_min_z or low_z > zone_max_z


def trim_to_zone(low_x, high_x, low_z, high_z, zone):
    if clear_of_zone(low_x, high_x, low_z, high_z, zone):
        return low_x, high_x, low_z, high_z
    zone_min_x, zone_max_x, zone_min_z, zone_max_z = zone
    best = None
    best_area = 0
    for candidate in (
        (low_x, min(high_x, zone_min_x - 1), low_z, high_z),
        (max(low_x, zone_max_x + 1), high_x, low_z, high_z),
        (low_x, high_x, low_z, min(high_z, zone_min_z - 1)),
        (low_x, high_x, max(low_z, zone_max_z + 1), high_z),
    ):
        kept_low_x, kept_high_x, kept_low_z, kept_high_z = candidate
        if kept_low_x > kept_high_x or kept_low_z > kept_high_z:
            continue
        area = (kept_high_x - kept_low_x + 1) * (kept_high_z - kept_low_z + 1)
        if area > best_area:
            best = candidate
            best_area = area
    return best


def pad_outside_zone(low_x, high_x, low_z, high_z, margin, zone):
    padded_low_x = low_x - margin
    padded_high_x = high_x + margin
    padded_low_z = low_z - margin
    padded_high_z = high_z + margin
    if clear_of_zone(padded_low_x, padded_high_x, padded_low_z, padded_high_z, zone):
        return padded_low_x, padded_high_x, padded_low_z, padded_high_z
    zone_min_x, zone_max_x, zone_min_z, zone_max_z = zone
    if low_x > zone_max_x:
        padded_low_x = zone_max_x + 1
    elif high_x < zone_min_x:
        padded_high_x = zone_min_x - 1
    elif low_z > zone_max_z:
        padded_low_z = zone_max_z + 1
    else:
        padded_high_z = zone_min_z - 1
    return padded_low_x, padded_high_x, padded_low_z, padded_high_z


class CellPlan:
    __slots__ = (
        "min_chunk_x",
        "min_chunk_z",
        "max_chunk_x",
        "max_chunk_z",
        "area_min_chunk_x",
        "area_min_chunk_z",
        "area_max_chunk_x",
        "area_max_chunk_z",
        "chunk_count",
    )

    def __init__(self, min_chunk_x, min_chunk_z, max_chunk_x, max_chunk_z, area):
        self.min_chunk_x = min_chunk_x
        self.min_chunk_z = min_chunk_z
        self.max_chunk_x = max_chunk_x
        self.max_chunk_z = max_chunk_z
        self.chunk_count = (max_chunk_x - min_chunk_x + 1) * (max_chunk_z - min_chunk_z + 1)
        self.area_min_chunk_x, self.area_max_chunk_x, self.area_min_chunk_z, self.area_max_chunk_z = area

    def chunk_coords(self):
        for x in range(self.min_chunk_x, self.max_chunk_x + 1):
            for z in range(self.min_chunk_z, self.max_chunk_z + 1):
                yield x, z

    def area_coords(self):
        for x in range(self.area_min_chunk_x, self.area_max_chunk_x + 1):
            for z in range(self.area_min_chunk_z, self.area_max_chunk_z + 1):
                yield x, z


class CellList:
    def __init__(self, bounds):
        self.bounds = bounds

    def __len__(self):
        return len(self.bounds) // 8

    def __getitem__(self, index):
        count = len(self)
        if index < 0:
            index += count
        if not 0 <= index < count:
            raise IndexError(index)
        low_x, low_z, high_x, high_z, *area = self.bounds[index * 8 : index * 8 + 8]
        return CellPlan(low_x, low_z, high_x, high_z, area)

    def __iter__(self):
        for index in range(len(self)):
            yield self[index]


class GenerationPlan:
    def __init__(self, center_x, center_z, radius, shape, cell_chunks, edge_margin=0, exclusion_radius=0):
        self.center_x = center_x
        self.center_z = center_z
        self.radius = radius
        self.shape = shape
        self.cell_chunks = cell_chunks
        self.edge_margin = edge_margin
        self.exclusion_radius = exclusion_radius
        self.zone = zone_chunks(exclusion_radius)
        self.bounds = array("i")
        self.prefix = array("q", [0])
        self.build_cells()
        self.cells = CellList(self.bounds)
        self.total_chunks = self.prefix[-1]

    def chunks_before(self, index):
        return self.prefix[index]

    def build_cells(self):
        min_chunk_x = (self.center_x - self.radius) >> 4
        max_chunk_x = (self.center_x + self.radius) >> 4
        min_chunk_z = (self.center_z - self.radius) >> 4
        max_chunk_z = (self.center_z + self.radius) >> 4
        size = self.cell_chunks
        center_cell_x = (self.center_x >> 4) // size
        center_cell_z = (self.center_z >> 4) // size
        max_ring = max(
            center_cell_x - min_chunk_x // size,
            max_chunk_x // size - center_cell_x,
            center_cell_z - min_chunk_z // size,
            max_chunk_z // size - center_cell_z,
        )
        total = 0
        for ring in range(max_ring + 1):
            for cell_x, cell_z in ring_cells(center_cell_x, center_cell_z, ring):
                bounds = self.clip_cell(cell_x, cell_z, min_chunk_x, max_chunk_x, min_chunk_z, max_chunk_z)
                if bounds is not None:
                    self.bounds.extend(bounds)
                    total += (bounds[2] - bounds[0] + 1) * (bounds[3] - bounds[1] + 1)
                    self.prefix.append(total)

    def clip_cell(self, cell_x, cell_z, min_chunk_x, max_chunk_x, min_chunk_z, max_chunk_z):
        low_x = max(cell_x * self.cell_chunks, min_chunk_x)
        high_x = min(cell_x * self.cell_chunks + self.cell_chunks - 1, max_chunk_x)
        low_z = max(cell_z * self.cell_chunks, min_chunk_z)
        high_z = min(cell_z * self.cell_chunks + self.cell_chunks - 1, max_chunk_z)
        if low_x > high_x or low_z > high_z:
            return None
        if self.shape == "circle":
            bounds = self.clip_circle(low_x, high_x, low_z, high_z)
            if bounds is None:
                return None
            low_x, high_x, low_z, high_z = bounds
        margin = self.edge_margin
        if self.zone is None:
            return low_x, low_z, high_x, high_z, low_x - margin, high_x + margin, low_z - margin, high_z + margin
        bounds = trim_to_zone(low_x, high_x, low_z, high_z, self.zone)
        if bounds is None:
            return None
        low_x, high_x, low_z, high_z = bounds
        area = pad_outside_zone(low_x, high_x, low_z, high_z, margin, self.zone)
        if margin:
            area_low_x, area_high_x, area_low_z, area_high_z = area
            low_x = max(low_x, area_low_x + margin)
            high_x = min(high_x, area_high_x - margin)
            low_z = max(low_z, area_low_z + margin)
            high_z = min(high_z, area_high_z - margin)
            if low_x > high_x or low_z > high_z:
                return None
        return (low_x, low_z, high_x, high_z, *area)

    def clip_circle(self, low_x, high_x, low_z, high_z):
        if self.farthest_corner_inside(low_x, high_x, low_z, high_z):
            return low_x, high_x, low_z, high_z
        nearest_x = min(max(self.center_x >> 4, low_x), high_x)
        nearest_z = min(max(self.center_z >> 4, low_z), high_z)
        if not self.chunk_inside_circle(nearest_x, nearest_z):
            return None
        kept = [
            (x, z) for x in range(low_x, high_x + 1) for z in range(low_z, high_z + 1) if self.chunk_inside_circle(x, z)
        ]
        if not kept:
            return None
        xs = [coord[0] for coord in kept]
        zs = [coord[1] for coord in kept]
        return min(xs), max(xs), min(zs), max(zs)

    def chunk_inside_circle(self, chunk_x, chunk_z):
        dx = chunk_x * 16 + 8 - self.center_x
        dz = chunk_z * 16 + 8 - self.center_z
        return dx * dx + dz * dz <= self.radius * self.radius

    def farthest_corner_inside(self, low_x, high_x, low_z, high_z):
        dx = max(abs(low_x * 16 - self.center_x), abs(high_x * 16 + 15 - self.center_x))
        dz = max(abs(low_z * 16 - self.center_z), abs(high_z * 16 + 15 - self.center_z))
        return dx * dx + dz * dz <= self.radius * self.radius
