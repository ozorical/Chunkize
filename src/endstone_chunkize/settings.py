import os
import tomllib

DEFAULT_MODE = "medium"
MODE_ORDER = ("light", "medium", "intense")
AREA_CHUNK_LIMIT = 10

MODE_PRESETS = {
    "light": {
        "cellChunks": 8,
        "maxActiveAreas": 2,
        "settleSeconds": 3,
        "targetMspt": 40.0,
        "flushIntervalChunks": 512,
    },
    "medium": {
        "cellChunks": 8,
        "maxActiveAreas": 6,
        "settleSeconds": 2,
        "targetMspt": 45.0,
        "flushIntervalChunks": 512,
    },
    "intense": {
        "cellChunks": 8,
        "maxActiveAreas": 10,
        "settleSeconds": 1,
        "targetMspt": 48.0,
        "flushIntervalChunks": 1024,
    },
}

MODE_RATES = {
    "light": "~10 chunks/s",
    "medium": "~50 chunks/s",
    "intense": "~150 chunks/s",
}

DEFAULT_CONFIG = """
[generation]
# Speed mode: light, medium or intense. Easiest to change in game with /chunkize config.
mode = "medium"
minActiveAreas = 1
edgeMargin = 1
cellTimeoutSeconds = 60
maxRadius = 50000
# Step aside while anyone is online, and carry on once the server has been empty for resumeDelaySeconds.
pauseWhilePlayersOnline = false
resumeDelaySeconds = 30

[crabsmp]
# Never load, generate or touch anything within crabsmpRadius blocks of x=0 z=0.
enabled = false
crabsmpRadius = 400

[progress]
autoResume = true
logIntervalSeconds = 30
saveIntervalSeconds = 30
"""


def clamp(value, low, high):
    return max(low, min(high, value))


def write_mode(data_folder, mode):
    path = os.path.join(data_folder, "config.toml")
    lines = []
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as file:
                lines = file.readlines()
        except OSError:
            lines = []
    out = []
    replaced = False
    for line in lines:
        stripped = line.lstrip()
        if not replaced and (stripped.startswith("mode ") or stripped.startswith("mode=")):
            out.append(f'mode = "{mode}"\n')
            replaced = True
        else:
            out.append(line)
    if not replaced:
        rebuilt = []
        inserted = False
        for line in out:
            rebuilt.append(line)
            if not inserted and line.strip() == "[generation]":
                rebuilt.append(f'mode = "{mode}"\n')
                inserted = True
        out = rebuilt if inserted else [*out, f'\n[generation]\nmode = "{mode}"\n']
    try:
        with open(path, "w", encoding="utf-8") as file:
            file.writelines(out)
    except OSError:
        pass


class Settings:
    def __init__(self, data_folder):
        path = os.path.join(data_folder, "config.toml")
        os.makedirs(data_folder, exist_ok=True)
        if not os.path.isfile(path):
            with open(path, "w", encoding="utf-8") as file:
                file.write(DEFAULT_CONFIG)
        try:
            with open(path, "rb") as file:
                raw = tomllib.load(file)
        except (OSError, tomllib.TOMLDecodeError):
            raw = {}
        generation = raw.get("generation", {})
        crabsmp = raw.get("crabsmp", {})
        progress = raw.get("progress", {})
        mode = str(generation.get("mode", DEFAULT_MODE)).lower()
        if mode not in MODE_PRESETS:
            mode = DEFAULT_MODE
        self.mode = mode
        preset = MODE_PRESETS[mode]
        self.edge_margin = clamp(int(generation.get("edgeMargin", 1)), 0, 4)
        cell_limit = AREA_CHUNK_LIMIT - 2 * self.edge_margin
        self.cell_chunks = clamp(int(generation.get("cellChunks", preset["cellChunks"])), 1, cell_limit)
        self.max_active_areas = clamp(int(generation.get("maxActiveAreas", preset["maxActiveAreas"])), 1, 10)
        self.min_active_areas = clamp(int(generation.get("minActiveAreas", 1)), 1, self.max_active_areas)
        self.target_mspt = clamp(float(generation.get("targetMspt", preset["targetMspt"])), 10.0, 50.0)
        self.cell_timeout_seconds = clamp(int(generation.get("cellTimeoutSeconds", 60)), 5, 3600)
        self.settle_seconds = clamp(int(generation.get("settleSeconds", preset["settleSeconds"])), 0, 600)
        self.max_radius = clamp(int(generation.get("maxRadius", 50000)), 16, 1000000)
        self.pause_while_players_online = bool(generation.get("pauseWhilePlayersOnline", False))
        self.resume_delay_seconds = clamp(int(generation.get("resumeDelaySeconds", 30)), 0, 3600)
        self.flush_interval_chunks = clamp(
            int(generation.get("flushIntervalChunks", preset["flushIntervalChunks"])), 0, 1000000
        )
        self.crabsmp_mode = bool(crabsmp.get("enabled", False))
        self.crabsmp_radius = clamp(int(crabsmp.get("crabsmpRadius", 400)), 0, 1000000)
        self.auto_resume = bool(progress.get("autoResume", True))
        self.log_interval_seconds = clamp(int(progress.get("logIntervalSeconds", 30)), 0, 3600)
        self.save_interval_seconds = clamp(int(progress.get("saveIntervalSeconds", 30)), 5, 3600)

    @property
    def exclusion_radius(self):
        return self.crabsmp_radius if self.crabsmp_mode else 0


def apply_mode(plugin, mode):
    write_mode(str(plugin.data_folder), mode)
    plugin.settings = Settings(str(plugin.data_folder))
    return plugin.settings
