from endstone import ColorFormat, Player
from endstone.form import ActionForm

from endstone_chunkize.generation.plan import GenerationPlan
from endstone_chunkize.generation.task import GenerationTask, build_task_from_state
from endstone_chunkize.settings import MODE_ORDER, MODE_PRESETS, MODE_RATES, apply_mode
from endstone_chunkize.util.dimensions import normalize_dimension_name
from endstone_chunkize.util.text import PREFIX, format_number

USAGE_LINES = [
    f"{PREFIX}Chunk pregeneration, made by ozz",
    "/chunkize start <radius> [dimension] [centerX] [centerZ] [shape]",
    "/chunkize pause",
    "/chunkize resume",
    "/chunkize cancel",
    "/chunkize status",
    "/chunkize config [light|medium|intense]",
    "/chunkize bar",
    "/chunkize map",
]


def send_error(sender, message):
    sender.send_message(f"{PREFIX}{ColorFormat.RED}{message}")


def send_info(sender, message):
    sender.send_message(f"{PREFIX}{message}")


def handle_command(plugin, sender, args):
    if not args:
        for line in USAGE_LINES:
            sender.send_message(line)
        return True
    action = args[0].lower()
    if action == "start":
        return handle_start(plugin, sender, args[1:])
    if action == "pause":
        return handle_pause(plugin, sender)
    if action == "resume":
        return handle_resume(plugin, sender)
    if action == "cancel":
        return handle_cancel(plugin, sender)
    if action == "status":
        return handle_status(plugin, sender)
    if action == "config":
        return handle_config(plugin, sender, args[1:])
    if action == "bar":
        return handle_bar(plugin, sender)
    if action == "map":
        return handle_map(plugin, sender)
    for line in USAGE_LINES:
        sender.send_message(line)
    return True


def handle_config(plugin, sender, params):
    if params:
        mode = params[0].lower()
        if mode not in MODE_PRESETS:
            send_error(sender, "Mode must be light, medium or intense")
            return True
        apply_mode(plugin, mode)
        send_info(
            sender,
            f"{ColorFormat.GREEN}Speed mode set to {mode} ({MODE_RATES[mode]}), applies to the next /chunkize start",
        )
        return True
    if not isinstance(sender, Player):
        send_info(sender, f"Current speed mode: {plugin.settings.mode} ({MODE_RATES.get(plugin.settings.mode, '')})")
        send_info(sender, "Set it with /chunkize config <light|medium|intense>")
        return True
    show_config_form(plugin, sender)
    return True


def show_config_form(plugin, player):
    current = plugin.settings.mode
    form = ActionForm(
        title="Chunkize speed",
        content=(
            f"Current mode: {ColorFormat.YELLOW}{current}{ColorFormat.RESET}\n\n"
            "Choose how fast to pregenerate. Faster modes work the server harder."
        ),
    )
    for mode in MODE_ORDER:
        label = f"{mode.capitalize()}\n{MODE_RATES[mode]}"
        if mode == current:
            label = f"{label} (current)"
        form.add_button(label, on_click=make_mode_choice(plugin, mode))
    player.send_form(form)


def make_mode_choice(plugin, mode):
    def choose(player):
        apply_mode(plugin, mode)
        player.send_message(
            f"{PREFIX}{ColorFormat.GREEN}Speed mode set to {mode} ({MODE_RATES[mode]}), "
            "applies to the next /chunkize start"
        )

    return choose


def handle_start(plugin, sender, params):
    if plugin.generation_task is not None:
        send_error(sender, "A generation task already exists, run /chunkize cancel first")
        return True
    if not params:
        send_error(sender, "Usage: /chunkize start <radius> [dimension] [centerX] [centerZ] [shape]")
        return True
    try:
        radius = int(params[0])
    except ValueError:
        send_error(sender, "Radius must be a whole number of blocks")
        return True
    if radius < 16:
        send_error(sender, "Radius must be at least 16 blocks")
        return True
    if radius > plugin.settings.max_radius:
        send_error(
            sender,
            f"Radius is capped at {format_number(plugin.settings.max_radius)} blocks, "
            "raise maxRadius in config.toml to go further",
        )
        return True
    dimension = None
    center_x = 0
    center_z = 0
    if isinstance(sender, Player):
        location = sender.location
        dimension = normalize_dimension_name(location.dimension)
        center_x = location.block_x
        center_z = location.block_z
    if len(params) > 1:
        dimension = normalize_dimension_name(params[1])
        if dimension is None:
            send_error(sender, f"Unknown dimension {params[1]}, use overworld, nether or the_end")
            return True
    if dimension is None:
        dimension = "overworld"
    if len(params) > 2:
        try:
            center_x = int(params[2])
        except ValueError:
            send_error(sender, "centerX must be a whole number")
            return True
    if len(params) > 3:
        try:
            center_z = int(params[3])
        except ValueError:
            send_error(sender, "centerZ must be a whole number")
            return True
    shape = "square"
    if len(params) > 4:
        shape = params[4].lower()
        if shape not in ("square", "circle"):
            send_error(sender, "Shape must be square or circle")
            return True
    plan = GenerationPlan(
        center_x,
        center_z,
        radius,
        shape,
        plugin.settings.cell_chunks,
        plugin.settings.edge_margin,
        plugin.settings.exclusion_radius,
    )
    if not plan.cells:
        send_error(sender, "Nothing to generate, the whole area is inside the CRABSMP exclusion zone")
        return True
    plugin.progress_store.clear()
    task = GenerationTask(plugin, plugin.settings, plan, dimension)
    plugin.generation_task = task
    task.start()
    send_info(
        sender,
        f"{ColorFormat.GREEN}Started pregenerating a {shape} of radius {format_number(radius)} "
        f"around {center_x}, {center_z} in {dimension}",
    )
    send_info(
        sender,
        f"{format_number(plan.total_chunks)} chunks queued across {format_number(len(plan.cells))} batches "
        f"in {plugin.settings.mode} mode, check /chunkize status or /chunkize map anytime",
    )
    if plan.exclusion_radius:
        send_info(
            sender,
            f"CRABSMP mode is on, everything within {format_number(plan.exclusion_radius)} blocks "
            "of 0, 0 is left untouched",
        )
    if plugin.settings.pause_while_players_online:
        send_info(sender, "pauseWhilePlayersOnline is on, so generation runs while the server is empty")
    plugin.logger.info(
        f"Generation started: {dimension}, radius {radius}, center {center_x} {center_z}, {plan.total_chunks} chunks"
    )
    return True


def handle_pause(plugin, sender):
    task = plugin.generation_task
    if task is None or not task.running:
        send_error(sender, "No generation task is running")
        return True
    task.pause(by_user=True)
    send_info(sender, "Generation paused, run /chunkize resume to continue")
    return True


def handle_resume(plugin, sender):
    task = plugin.generation_task
    if task is not None and task.running:
        send_error(sender, "Generation is already running")
        return True
    if task is not None and task.paused:
        task.start()
        send_info(sender, f"{ColorFormat.GREEN}Generation resumed")
        return True
    state = plugin.progress_store.load()
    if state is None:
        send_error(sender, "Nothing to resume")
        return True
    plugin.generation_task = build_task_from_state(plugin, state)
    plugin.generation_task.start()
    send_info(sender, f"{ColorFormat.GREEN}Generation resumed from saved progress")
    return True


def handle_cancel(plugin, sender):
    task = plugin.generation_task
    if task is not None:
        task.cancel()
        plugin.generation_task = None
        send_info(sender, "Generation cancelled")
        return True
    if plugin.progress_store.load() is not None:
        plugin.progress_store.clear()
        send_info(sender, "Cleared saved generation progress")
        return True
    send_error(sender, "No generation task to cancel")
    return True


def handle_status(plugin, sender):
    task = plugin.generation_task
    if task is not None:
        for line in task.status_lines():
            sender.send_message(line)
        return True
    state = plugin.progress_store.load()
    if state is not None:
        done = state.get("chunksDone", 0) + state.get("skippedChunks", 0)
        total = state.get("totalChunks", 0)
        percent = done / total * 100.0 if total else 0.0
        sender.send_message(f"{PREFIX}{state['dimension']} (saved, not running)")
        sender.send_message(
            f"Progress: {percent:.1f}% ({format_number(min(done, total))} / {format_number(total)} chunks)"
        )
        sender.send_message("Run /chunkize resume to continue")
        return True
    send_info(sender, "No generation task is running")
    return True


def handle_bar(plugin, sender):
    if not isinstance(sender, Player):
        send_error(sender, "The progress bar is shown in game, run /chunkize bar as a player")
        return True
    if plugin.progress_bar.toggle(sender):
        plugin.refresh_displays()
        send_info(sender, "Progress bar on, run /chunkize bar again to hide it")
    else:
        send_info(sender, "Progress bar off")
    return True


def handle_map(plugin, sender):
    if not isinstance(sender, Player):
        send_error(sender, "The progress map is an item, run /chunkize map as a player")
        return True
    if not plugin.progress_map.give(sender):
        send_error(sender, "Your inventory is full, make room and run /chunkize map again")
        return True
    send_info(sender, "Here is a live map of the run. Green is done, yellow is generating, grey is still to come")
    return True
