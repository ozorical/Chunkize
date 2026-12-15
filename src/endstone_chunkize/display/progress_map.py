import json
import os
import time

from endstone.inventory import ItemStack
from endstone.map import MapRenderer

from endstone_chunkize.display.map_image import MapLayout, paint

REDRAW_SECONDS = 0.5


class ProgressRenderer(MapRenderer):
    def __init__(self, plugin):
        super().__init__()
        self.plugin = plugin
        self.layout = None
        self.drawn = None
        self.next_draw = 0.0

    def render(self, view, canvas, player):
        task = self.plugin.shown_task()
        if task is None:
            return
        now = time.monotonic()
        if now < self.next_draw:
            return
        active = tuple(slot.cell_index for slot in task.slots if slot.active)
        state = (id(task), task.watermark, tuple(sorted(task.completed_ahead)), active, tuple(task.skipped))
        if state == self.drawn:
            return
        if self.layout is None or self.layout.plan is not task.plan:
            self.layout = MapLayout(task.plan)
        canvas.draw_image(0, 0, paint(self.layout, task.watermark, task.completed_ahead, active, task.skipped))
        self.drawn = state
        self.next_draw = now + REDRAW_SECONDS


class ProgressMap:
    def __init__(self, plugin):
        self.plugin = plugin
        self.renderer = ProgressRenderer(plugin)
        self.view = None
        self.path = os.path.join(str(plugin.data_folder), "map.json")

    def restore(self):
        try:
            with open(self.path, encoding="utf-8") as file:
                saved = json.load(file)
        except (OSError, ValueError):
            return
        if saved["seed"] != self.plugin.server.level.seed:
            return
        view = self.plugin.server.get_map(saved["id"])
        if view is not None:
            self.attach(view)

    def give(self, player):
        if self.view is None:
            self.attach(self.plugin.server.create_map(player.location.dimension))
            with open(self.path, "w", encoding="utf-8") as file:
                json.dump({"id": self.view.id, "seed": self.plugin.server.level.seed}, file)
        item = ItemStack("minecraft:filled_map")
        meta = item.item_meta
        meta.map_view = self.view
        meta.display_name = "Chunkize progress"
        item.set_item_meta(meta)
        leftover = player.inventory.add_item(item)
        player.send_map(self.view)
        return not leftover

    def attach(self, view):
        for renderer in view.renderers:
            view.remove_renderer(renderer)
        view.add_renderer(self.renderer)
        self.view = view
