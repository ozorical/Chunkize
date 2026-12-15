from endstone.boss import BarColor, BarStyle

from endstone_chunkize.util.text import format_duration, format_number

COLORS = {
    "idle": BarColor.WHITE,
    "running": BarColor.GREEN,
    "waiting": BarColor.YELLOW,
    "paused": BarColor.YELLOW,
    "finished": BarColor.BLUE,
}


def bar_status(task):
    if task is None or task.cancelled:
        return "idle", "Chunkize is idle", 0.0
    done, total, percent = task.progress_snapshot()
    fraction = min(max(done / total, 0.0), 1.0) if total else 1.0
    if task.finished and not task.running:
        return "finished", f"Chunkize finished {format_number(total)} chunks in {task.dimension}", 1.0
    if task.waiting_for_players:
        return "waiting", f"Chunkize {percent:.1f}%  |  waiting for an empty server", fraction
    if not task.running:
        return "paused", f"Chunkize {percent:.1f}%  |  paused", fraction
    speed = task.rate.per_second()
    if speed < 0.1:
        return "running", f"Chunkize {percent:.1f}%  |  warming up", fraction
    eta = format_duration(max(total - done, 0) / speed)
    return "running", f"Chunkize {percent:.1f}%  |  {speed:.0f} chunks/s  |  {eta} left", fraction


class ProgressBar:
    def __init__(self, server):
        self.bar = server.create_boss_bar("Chunkize", BarColor.WHITE, BarStyle.SOLID)
        self.viewers = set()
        self.shown = None

    def toggle(self, player):
        if player.unique_id in self.viewers:
            self.viewers.discard(player.unique_id)
            self.bar.remove_player(player)
            return False
        self.viewers.add(player.unique_id)
        self.bar.add_player(player)
        return True

    def on_join(self, player):
        if player.unique_id in self.viewers:
            self.bar.add_player(player)

    def on_quit(self, player):
        if player.unique_id in self.viewers:
            self.bar.remove_player(player)

    def update(self, task):
        if not self.viewers:
            return
        status = bar_status(task)
        if status == self.shown:
            return
        state, title, fraction = status
        self.bar.title = title
        self.bar.color = COLORS[state]
        self.bar.progress = fraction
        self.shown = status

    def close(self):
        self.bar.remove_all()
