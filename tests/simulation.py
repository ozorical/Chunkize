import random
import re

from endstone_chunkize.generation.progress import ProgressStore
from endstone_chunkize.settings import Settings

AREA_LIMIT = 10
AREA_CHUNK_LIMIT = 100
ADD_PATTERN = re.compile(r"tickingarea add (-?\d+) 0 (-?\d+) (-?\d+) 0 (-?\d+) (\S+) true$")
REMOVE_PATTERN = re.compile(r"tickingarea remove (\S+)$")


class Chunk:
    def __init__(self, x, z):
        self.x = x
        self.z = z


class Dimension:
    def __init__(self, world, name):
        self.world = world
        self.name = name

    @property
    def loaded_chunks(self):
        return [Chunk(x, z) for x, z in self.world.loaded]


class Level:
    def __init__(self, world):
        self.dimensions = [Dimension(world, "Overworld"), Dimension(world, "Nether"), Dimension(world, "TheEnd")]


class ScheduledTask:
    def __init__(self, callback, due, period):
        self.callback = callback
        self.due = due
        self.period = period
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class Scheduler:
    def __init__(self):
        self.tick = 0
        self.tasks = []

    def run_task(self, owner, callback, delay=0, period=0):
        task = ScheduledTask(callback, self.tick + max(delay, 1), period)
        self.tasks.append(task)
        return task

    def heartbeat(self):
        for task in list(self.tasks):
            if task.cancelled or task.due > self.tick:
                continue
            task.callback()
            if task.period > 0 and not task.cancelled:
                task.due = self.tick + task.period
            else:
                task.cancelled = True
        self.tasks = [task for task in self.tasks if not task.cancelled]


class Logger:
    def __init__(self):
        self.lines = []

    def info(self, message):
        self.lines.append(("info", message))

    def warning(self, message):
        self.lines.append(("warning", message))

    def error(self, message):
        self.lines.append(("error", message))


class World:
    def __init__(self, seed=1, min_delay=1, max_delay=8, foreign_areas=0, capacity=None):
        self.random = random.Random(seed)
        self.capacity = capacity
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.foreign_areas = foreign_areas
        self.areas = {}
        self.pending_removals = []
        self.loaded = set()
        self.queued = {}
        self.ever_loaded = set()
        self.load_counts = {}
        self.stalled = set()
        self.slow_first_load = {}
        self.largest_area = 0
        self.listener = None
        self.tick = 0
        self.holding = 0
        self.name_conflicts = 0
        self.load_ticks = {}
        self.holds = []
        self.area_history = []

    def covered(self, coord):
        return any(coord in chunks for chunks in self.areas.values())

    def add_area(self, name, min_x, min_z, max_x, max_z):
        if name in self.areas:
            self.name_conflicts += 1
            return False
        if len(self.areas) + self.foreign_areas >= AREA_LIMIT:
            return False
        chunks = {(x, z) for x in range(min_x >> 4, (max_x >> 4) + 1) for z in range(min_z >> 4, (max_z >> 4) + 1)}
        if len(chunks) > AREA_CHUNK_LIMIT:
            return False
        self.largest_area = max(self.largest_area, len(chunks))
        self.areas[name] = chunks
        for coord in chunks:
            if coord in self.loaded or coord in self.queued or coord in self.stalled:
                continue
            delay = self.slow_first_load.pop(coord, None)
            if delay is None:
                delay = self.random.randint(self.min_delay, self.max_delay)
            self.queued[coord] = self.tick + delay
        return True

    def remove_area(self, name):
        if name not in self.areas:
            return False
        chunks = self.areas[name]
        if chunks <= self.loaded:
            self.holds.append(self.tick - max(self.load_ticks[coord] for coord in chunks))
        self.pending_removals.append(name)
        return True

    def advance(self):
        self.area_history.append(len(self.areas))
        for name in self.pending_removals:
            self.areas.pop(name, None)
        self.pending_removals.clear()
        self.loaded = {coord for coord in self.loaded if self.covered(coord)}
        budget = self.capacity
        for coord, due in list(self.queued.items()):
            if due > self.tick:
                continue
            if budget is not None:
                if budget == 0:
                    self.queued[coord] = self.tick + 1
                    continue
                budget -= 1
            del self.queued[coord]
            if not self.covered(coord):
                continue
            self.loaded.add(coord)
            self.ever_loaded.add(coord)
            self.load_ticks[coord] = self.tick
            self.load_counts[coord] = self.load_counts.get(coord, 0) + 1
            if self.listener is not None:
                self.listener(coord[0], coord[1], "Overworld")


class Console:
    def __init__(self, world):
        self.world = world
        self.output = ""
        self.commands = []

    def run(self, command_line):
        self.commands.append((self.world.tick, command_line))
        self.output = ""
        line = command_line
        if line.startswith("execute in "):
            dimension, _, line = line[len("execute in ") :].partition(" run ")
            if dimension != "overworld":
                return True
        added = ADD_PATTERN.match(line)
        if added:
            min_x, min_z, max_x, max_z = (int(value) for value in added.groups()[:4])
            return self.world.add_area(added.group(5), min_x, min_z, max_x, max_z)
        removed = REMOVE_PATTERN.match(line)
        if removed:
            return self.world.remove_area(removed.group(1))
        if line == "save hold":
            self.world.holding = self.world.tick
            return True
        if line == "save query":
            if self.world.holding and self.world.tick - self.world.holding >= 3:
                self.output = "data saved. files are now ready to be copied."
            return True
        if line == "save resume":
            self.world.holding = 0
            return True
        return False

    def text(self):
        return self.output


class Server:
    def __init__(self, world):
        self.world = world
        self.scheduler = Scheduler()
        self.level = Level(world)
        self.mspt_base = 20.0
        self.mspt_per_area = 0.0
        self.online_players = []
        self.broadcasts = []

    @property
    def average_mspt(self):
        return self.mspt_base + self.mspt_per_area * len(self.world.areas)

    def broadcast_message(self, message):
        self.broadcasts.append(message)


class Plugin:
    def __init__(self, data_folder, world):
        self.world = world
        self.server = Server(world)
        self.logger = Logger()
        self.settings = Settings(str(data_folder))
        self.progress_store = ProgressStore(str(data_folder))
        self.console = Console(world)
        self.generation_task = None

    def run(self, task, max_ticks=200000):
        self.generation_task = task
        self.world.listener = task.on_chunk_load
        task.start()
        for _ in range(max_ticks):
            self.step()
            if self.generation_task is None:
                return True
        return False

    def step(self):
        self.world.tick += 1
        self.server.scheduler.tick += 1
        self.server.scheduler.heartbeat()
        self.world.advance()
