from endstone.command import Command, CommandSender
from endstone.event import ChunkLoadEvent, PlayerJoinEvent, PlayerQuitEvent, event_handler
from endstone.plugin import Plugin

from endstone_chunkize.command.handler import handle_command
from endstone_chunkize.display.progress_bar import ProgressBar
from endstone_chunkize.display.progress_map import ProgressMap
from endstone_chunkize.generation.progress import ProgressStore
from endstone_chunkize.generation.task import build_task_from_state, clear_abandoned_areas
from endstone_chunkize.settings import Settings
from endstone_chunkize.util.console import Console


class ChunkizePlugin(Plugin):
    api_version = "0.11"

    commands = {
        "chunkize": {
            "description": "Pregenerate world chunks ahead of time.",
            "usages": [
                "/chunkize (start)<mode: ChunkizeStart> <radius: int> [dimension: str] "
                "[centerX: int] [centerZ: int] [shape: str]",
                "/chunkize (pause)<mode: ChunkizePause>",
                "/chunkize (resume)<mode: ChunkizeResume>",
                "/chunkize (cancel)<mode: ChunkizeCancel>",
                "/chunkize (status)<mode: ChunkizeStatus>",
                "/chunkize (config)<mode: ChunkizeConfig> (light|medium|intense)[speed: ChunkizeSpeed]",
                "/chunkize (bar)<mode: ChunkizeBar>",
                "/chunkize (map)<mode: ChunkizeMap>",
            ],
            "permissions": ["chunkize.command"],
        }
    }

    permissions = {
        "chunkize.command": {
            "description": "Allows access to the /chunkize command.",
            "default": "op",
        }
    }

    def __init__(self):
        super().__init__()
        self.settings = None
        self.progress_store = None
        self.console = None
        self.progress_bar = None
        self.progress_map = None
        self.generation_task = None
        self.last_task = None

    def on_enable(self):
        self.settings = Settings(str(self.data_folder))
        self.progress_store = ProgressStore(str(self.data_folder))
        self.console = Console(self.server)
        self.progress_bar = ProgressBar(self.server)
        self.progress_map = ProgressMap(self)
        self.register_events(self)
        self.server.scheduler.run_task(self, self.clear_abandoned, delay=40)
        self.server.scheduler.run_task(self, self.progress_map.restore, delay=40)
        self.server.scheduler.run_task(self, self.refresh_displays, delay=20, period=20)
        if self.settings.auto_resume:
            self.server.scheduler.run_task(self, self.try_auto_resume, delay=100)
        self.logger.info("Chunkize enabled, made by ozz")

    def on_disable(self):
        task = self.generation_task
        if task is not None and task.running:
            task.save_state(user_paused=False)
            task.stop_scheduler()
            task.release_slots()
        self.generation_task = None
        if self.progress_bar is not None:
            self.progress_bar.close()

    def on_command(self, sender: CommandSender, command: Command, args: list[str]) -> bool:
        if command.name != "chunkize":
            return False
        return handle_command(self, sender, args)

    def clear_abandoned(self):
        if self.generation_task is None:
            clear_abandoned_areas(self)

    def try_auto_resume(self):
        if self.generation_task is not None:
            return
        assert self.progress_store, "Called try_auto_resume while progress_store is None"
        state = self.progress_store.load()
        if state is None or state.get("userPaused"):
            return
        self.generation_task = build_task_from_state(self, state)
        self.generation_task.start()
        self.logger.info("Resuming chunk generation from saved progress")

    def shown_task(self):
        if self.generation_task is not None:
            self.last_task = self.generation_task
        return self.last_task

    def refresh_displays(self):
        self.progress_bar.update(self.shown_task())

    @event_handler
    def on_player_join(self, event: PlayerJoinEvent):
        self.progress_bar.on_join(event.player)

    @event_handler
    def on_player_quit(self, event: PlayerQuitEvent):
        self.progress_bar.on_quit(event.player)

    @event_handler
    def on_chunk_load(self, event: ChunkLoadEvent):
        task = self.generation_task
        if task is not None and task.running:
            chunk = event.chunk
            task.on_chunk_load(chunk.x, chunk.z, event.dimension)
