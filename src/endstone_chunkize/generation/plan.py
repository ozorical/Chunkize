def ringCells(centerX, centerZ, ring):
    if ring == 0:
        yield centerX, centerZ
        return
    span = 2 * ring
    x = centerX - ring
    z = centerZ - ring
    for step in range(span):
        yield x + step, z
    for step in range(span):
        yield x + span, z + step
    for step in range(span):
        yield x + span - step, z + span
    for step in range(span):
        yield x, z + span - step


def zoneChunks(exclusionRadius):
    if exclusionRadius <= 0:
        return None
    low = -exclusionRadius >> 4
    high = exclusionRadius >> 4
    return low, high, low, high


def clearOfZone(lowX, highX, lowZ, highZ, zone):
    if zone is None:
        return True
    zoneMinX, zoneMaxX, zoneMinZ, zoneMaxZ = zone
    return highX < zoneMinX or lowX > zoneMaxX or highZ < zoneMinZ or lowZ > zoneMaxZ


def trimToZone(lowX, highX, lowZ, highZ, zone):
    if clearOfZone(lowX, highX, lowZ, highZ, zone):
        return lowX, highX, lowZ, highZ
    zoneMinX, zoneMaxX, zoneMinZ, zoneMaxZ = zone
    best = None
    bestArea = 0
    for candidate in (
        (lowX, min(highX, zoneMinX - 1), lowZ, highZ),
        (max(lowX, zoneMaxX + 1), highX, lowZ, highZ),
        (lowX, highX, lowZ, min(highZ, zoneMinZ - 1)),
        (lowX, highX, max(lowZ, zoneMaxZ + 1), highZ),
    ):
        keptLowX, keptHighX, keptLowZ, keptHighZ = candidate
        if keptLowX > keptHighX or keptLowZ > keptHighZ:
            continue
        area = (keptHighX - keptLowX + 1) * (keptHighZ - keptLowZ + 1)
        if area > bestArea:
            best = candidate
            bestArea = area
    return best


def padOutsideZone(lowX, highX, lowZ, highZ, margin, zone):
    paddedLowX = lowX - margin
    paddedHighX = highX + margin
    paddedLowZ = lowZ - margin
    paddedHighZ = highZ + margin
    if clearOfZone(paddedLowX, paddedHighX, paddedLowZ, paddedHighZ, zone):
        return paddedLowX, paddedHighX, paddedLowZ, paddedHighZ
    zoneMinX, zoneMaxX, zoneMinZ, zoneMaxZ = zone
    if lowX > zoneMaxX:
        paddedLowX = zoneMaxX + 1
    elif highX < zoneMinX:
        paddedHighX = zoneMinX - 1
    elif lowZ > zoneMaxZ:
        paddedLowZ = zoneMaxZ + 1
    else:
        paddedHighZ = zoneMinZ - 1
    return paddedLowX, paddedHighX, paddedLowZ, paddedHighZ


class CellPlan:
    __slots__ = (
        "minChunkX",
        "minChunkZ",
        "maxChunkX",
        "maxChunkZ",
        "areaMinChunkX",
        "areaMinChunkZ",
        "areaMaxChunkX",
        "areaMaxChunkZ",
        "chunkCount",
    )

    def __init__(self, minChunkX, minChunkZ, maxChunkX, maxChunkZ, area):
        self.minChunkX = minChunkX
        self.minChunkZ = minChunkZ
        self.maxChunkX = maxChunkX
        self.maxChunkZ = maxChunkZ
        self.chunkCount = (maxChunkX - minChunkX + 1) * (maxChunkZ - minChunkZ + 1)
        self.areaMinChunkX, self.areaMaxChunkX, self.areaMinChunkZ, self.areaMaxChunkZ = area

    def chunkCoords(self):
        for x in range(self.minChunkX, self.maxChunkX + 1):
            for z in range(self.minChunkZ, self.maxChunkZ + 1):
                yield x, z

    def areaCoords(self):
        for x in range(self.areaMinChunkX, self.areaMaxChunkX + 1):
            for z in range(self.areaMinChunkZ, self.areaMaxChunkZ + 1):
                yield x, z


class GenerationPlan:
    def __init__(self, centerX, centerZ, radius, shape, cellChunks, edgeMargin=0, exclusionRadius=0):
        self.centerX = centerX
        self.centerZ = centerZ
        self.radius = radius
        self.shape = shape
        self.cellChunks = cellChunks
        self.edgeMargin = edgeMargin
        self.exclusionRadius = exclusionRadius
        self.zone = zoneChunks(exclusionRadius)
        self.cells = []
        self.totalChunks = 0
        self.buildCells()

    def buildCells(self):
        minChunkX = (self.centerX - self.radius) >> 4
        maxChunkX = (self.centerX + self.radius) >> 4
        minChunkZ = (self.centerZ - self.radius) >> 4
        maxChunkZ = (self.centerZ + self.radius) >> 4
        size = self.cellChunks
        centerCellX = (self.centerX >> 4) // size
        centerCellZ = (self.centerZ >> 4) // size
        maxRing = max(
            centerCellX - minChunkX // size,
            maxChunkX // size - centerCellX,
            centerCellZ - minChunkZ // size,
            maxChunkZ // size - centerCellZ,
        )
        for ring in range(maxRing + 1):
            for cellX, cellZ in ringCells(centerCellX, centerCellZ, ring):
                cell = self.clipCell(cellX, cellZ, minChunkX, maxChunkX, minChunkZ, maxChunkZ)
                if cell is not None:
                    self.cells.append(cell)
                    self.totalChunks += cell.chunkCount

    def clipCell(self, cellX, cellZ, minChunkX, maxChunkX, minChunkZ, maxChunkZ):
        lowX = max(cellX * self.cellChunks, minChunkX)
        highX = min(cellX * self.cellChunks + self.cellChunks - 1, maxChunkX)
        lowZ = max(cellZ * self.cellChunks, minChunkZ)
        highZ = min(cellZ * self.cellChunks + self.cellChunks - 1, maxChunkZ)
        if lowX > highX or lowZ > highZ:
            return None
        if self.shape == "circle":
            bounds = self.clipCircle(lowX, highX, lowZ, highZ)
            if bounds is None:
                return None
            lowX, highX, lowZ, highZ = bounds
        bounds = trimToZone(lowX, highX, lowZ, highZ, self.zone)
        if bounds is None:
            return None
        lowX, highX, lowZ, highZ = bounds
        area = padOutsideZone(lowX, highX, lowZ, highZ, self.edgeMargin, self.zone)
        margin = self.edgeMargin
        if margin:
            areaLowX, areaHighX, areaLowZ, areaHighZ = area
            lowX = max(lowX, areaLowX + margin)
            highX = min(highX, areaHighX - margin)
            lowZ = max(lowZ, areaLowZ + margin)
            highZ = min(highZ, areaHighZ - margin)
            if lowX > highX or lowZ > highZ:
                return None
        return CellPlan(lowX, lowZ, highX, highZ, area)

    def clipCircle(self, lowX, highX, lowZ, highZ):
        if self.farthestCornerInside(lowX, highX, lowZ, highZ):
            return lowX, highX, lowZ, highZ
        kept = [
            (x, z)
            for x in range(lowX, highX + 1)
            for z in range(lowZ, highZ + 1)
            if self.chunkInsideCircle(x, z)
        ]
        if not kept:
            return None
        xs = [coord[0] for coord in kept]
        zs = [coord[1] for coord in kept]
        return min(xs), max(xs), min(zs), max(zs)

    def chunkInsideCircle(self, chunkX, chunkZ):
        dx = chunkX * 16 + 8 - self.centerX
        dz = chunkZ * 16 + 8 - self.centerZ
        return dx * dx + dz * dz <= self.radius * self.radius

    def farthestCornerInside(self, lowX, highX, lowZ, highZ):
        dx = max(abs(lowX * 16 - self.centerX), abs(highX * 16 + 15 - self.centerX))
        dz = max(abs(lowZ * 16 - self.centerZ), abs(highZ * 16 + 15 - self.centerZ))
        return dx * dx + dz * dz <= self.radius * self.radius
