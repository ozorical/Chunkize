from endstone.command import Command, CommandSender
from endstone.event import ChunkLoadEvent, event_handler
from endstone.plugin import Plugin

from endstone_chunkize.command.handler import handle_command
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
                "/chunkize (start)<mode: ChunkizeStart> <radius: int> [dimension: str] [centerX: int] [centerZ: int] [shape: str]",
                "/chunkize (pause)<mode: ChunkizePause>",
                "/chunkize (resume)<mode: ChunkizeResume>",
                "/chunkize (cancel)<mode: ChunkizeCancel>",
                "/chunkize (status)<mode: ChunkizeStatus>",
                "/chunkize (config)<mode: ChunkizeConfig> (light|medium|intense)[speed: ChunkizeSpeed]",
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
        self.generation_task = None

    def on_enable(self):
        self.settings = Settings(str(self.data_folder))
        self.progress_store = ProgressStore(str(self.data_folder))
        self.console = Console(self.server)
        self.register_events(self)
        self.server.scheduler.run_task(self, self.clear_abandoned, delay=40)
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
        assert self.progress_store, "Called tryAutoResume while progressStore is None"
        state = self.progress_store.load()
        if state is None or state.get("userPaused"):
            return
        self.generation_task = build_task_from_state(self, state)
        self.generation_task.start()
        self.logger.info("Resuming chunk generation from saved progress")

    @event_handler
    def on_chunk_load(self, event: ChunkLoadEvent):
        task = self.generation_task
        if task is not None and task.running:
            chunk = event.chunk
            task.on_chunk_load(chunk.x, chunk.z, event.dimension)
