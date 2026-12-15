<div align="center">
  <img src="chunkize.jpg" alt="Chunkize" width="640">
</div>

Chunk pregeneration for [Endstone](https://github.com/EndstoneMC/endstone) Bedrock servers, made by **ozz**.

Generate your world ahead of time so players never hit chunk generation lag. Works like [Chunky](https://modrinth.com/plugin/chunky) does for Java edition, but built for Bedrock Dedicated Server, with a live map of the run you can hold in your hand.

## Requirements

- Endstone 0.11.17 or newer
- Python 3.11 or newer, which Endstone 0.11.14 and later already need

## How it works

Bedrock Dedicated Server has no API to load or generate chunks directly. Chunkize works around that by driving the vanilla `/tickingarea` command. The target region is split into chunk aligned batches, spiraling outward from the center, and each batch gets a temporary ticking area that forces the server to generate it.

Bedrock only finalizes a chunk once its neighbours are loaded, so every batch also loads a one chunk margin around itself. Chunkize listens for chunk load events, and a batch only counts as done once every chunk in it and its margin has loaded. It then keeps the ticking area for a short settle time so the server can finish and save those chunks, removes it, and hands the slot to the next batch.

The generator checks its batches every tick, so a finished batch is replaced on the very next tick. It runs several ticking areas at once and tunes how many from the server's tick time: it doubles them every couple of seconds while the server has headroom, adds one at a time once it gets close to the limit, and halves them if the server starts to struggle.

Progress is saved to disk, so a server restart or crash picks up right where it left off.

## Installation

1. Download the latest `.whl` from the releases page.
2. Drop it into the `plugins` folder of your Endstone server.
3. Restart the server.

Or build it yourself:

```bash
pip install build
python -m build
```

The wheel lands in `dist/`.

## Commands

| Command | Description |
| --- | --- |
| `/chunkize start <radius> [dimension] [centerX] [centerZ] [shape]` | Start pregenerating. Radius is in blocks. Run as a player and it defaults to your position and dimension, from console it defaults to overworld around 0, 0. Shape is `square` (default) or `circle`. |
| `/chunkize pause` | Pause the current task. |
| `/chunkize resume` | Resume a paused task, even after a restart. |
| `/chunkize cancel` | Cancel the task and wipe saved progress. |
| `/chunkize status` | Show progress, speed and ETA. |
| `/chunkize config [light\|medium\|intense]` | Pick a speed mode. In game with no mode it opens a picker. |
| `/chunkize map` | Get a map item that shows the run live. In game only. |
| `/chunkize bar` | Show or hide a boss bar with progress, speed and time left. In game only. |

Examples:

```
/chunkize start 5000
/chunkize start 3000 nether
/chunkize start 10000 overworld 0 0 circle
/chunkize config intense
```

![Chunkize running in game](demo.png)

## Live progress map

`/chunkize map` hands you a map item that draws the whole run as it happens, scaled to fit the region:

| Colour | Meaning |
| --- | --- |
| Green | Generated |
| Yellow | Generating right now |
| Grey | Still to come |
| Red | Timed out twice and skipped |
| Blue | The CRABSMP zone, never touched |
| White dot | The center of the run |

The map redraws at most twice a second and only when something changed, so holding it costs next to nothing. It keeps working after a restart, and running `/chunkize map` again just hands out another copy of the same map.

## Speed modes

`/chunkize config` opens a pop up to choose how hard Chunkize works the server. The choice is saved and used for every future generation. **Medium** is the default until you pick one.

![The /chunkize config mode picker](config.png)

| Mode | Rate | Use it when |
| --- | --- | --- |
| Light | ~10 chunks/s | The server has players on and you want generation barely noticeable. |
| Medium | ~50 chunks/s | Balanced, the default. |
| Intense | ~150 chunks/s | Empty server or strong hardware, generate as fast as the server allows. |

Rates are approximate and depend on your hardware. Each mode sets the underlying generation settings below; you can still override any individual key in `config.toml` for fine control.

## Players first mode

Set `pauseWhilePlayersOnline = true` under `[generation]` and Chunkize steps aside whenever anyone is online. It removes its ticking areas, saves progress and waits. Once the server has been empty for `resumeDelaySeconds` it carries on by itself, so you can leave a big run going and it only ever uses the quiet hours. `/chunkize status` and the boss bar show when it is waiting.

## Configuration

`plugins/chunkize/config.toml` is created on first run. The speed keys are set by the chosen mode, listing them here only for advanced overrides. Times marked in ticks are counted in server ticks, 20 to the second, so a lagging server waits a little longer rather than timing batches out early.

| Key | Default | Description |
| --- | --- | --- |
| `cellChunks` | `8` | Side length of each batch in chunks. A batch plus its margin has to fit a ticking area, which caps out at 100 chunks, so this is capped at `10 - 2 x edgeMargin`. |
| `edgeMargin` | `1` | Extra chunks loaded around every batch. Bedrock only finalizes a chunk once its neighbours are loaded too, so without a margin the chunks on each batch edge stay unfinished and show up as holes. Leave this at 1. |
| `minActiveAreas` | `1` | Fewest ticking areas to keep running, even when the server is busy. The generator never throttles below this. |
| `maxActiveAreas` | `6` | Most ticking areas to run at once. Bedrock allows 10 per world, leave headroom if your server uses its own. |
| `targetMspt` | `45` | Server load target in milliseconds per tick. The generator adds ticking areas while the server stays under this and sheds them when it goes over. 50 ms is the 20 TPS budget, so a lower value keeps more headroom for players. |
| `cellTimeoutSeconds` | `60` | How long to wait on a batch before retrying it, then skipping it. Counted in ticks. |
| `settleSeconds` | `2` | How long a batch keeps its ticking area after every chunk in it and its margin has loaded, so the server can finish and persist them. Counted in ticks. Raise it if you still see patchy spots. |
| `maxRadius` | `50000` | Safety cap for the radius argument. |
| `flushIntervalChunks` | `512` | Flush the world save to disk after this many generated chunks, so unsaved chunks cannot pile up in memory. 0 disables the cycle. |
| `pauseWhilePlayersOnline` | `false` | Step aside while anyone is online, see players first mode. |
| `resumeDelaySeconds` | `30` | How long the server has to stay empty before a waiting run carries on. |
| `autoResume` | `true` | Continue an interrupted task automatically after a restart. |
| `logIntervalSeconds` | `30` | Progress log interval in the console, 0 to disable. |
| `saveIntervalSeconds` | `30` | How often progress is written to disk. |

`autoResume`, `logIntervalSeconds` and `saveIntervalSeconds` live under `[progress]`, the rest under `[generation]`.

### CRABSMP mode

Set under `[crabsmp]` in `config.toml`. With it on, Chunkize never loads, generates or touches anything within `crabsmpRadius` blocks of x=0 z=0, no matter what you pass to `/chunkize start`. Start from `0 0` and it simply begins outside the zone.

| Key | Default | Description |
| --- | --- | --- |
| `enabled` | `false` | Turn the exclusion zone on. |
| `crabsmpRadius` | `400` | Half-width of the protected square around 0, 0, in blocks. The protected area is rounded outwards to whole chunks. |

The batch margins respect the zone as well, so nothing inside it is loaded even as a neighbour. Chunks right against the zone edge can never be finalized (the neighbours they need are inside the zone), so Chunkize leaves them alone rather than half generating them. They generate normally if a player ever walks there.

## Permissions

| Permission | Default | Description |
| --- | --- | --- |
| `chunkize.command` | op | Access to `/chunkize`. |

## Good to know

- Generation speed self tunes to the server. Raise `maxActiveAreas` for more top speed on strong hardware, or lower `targetMspt` to keep it gentler.
- Generated chunks stay in RAM until the server saves them. Chunkize flushes the save on a cycle so the backlog stays bounded, if you still see memory pressure lower `flushIntervalChunks` or `maxActiveAreas`.
- The flush uses the vanilla `save hold` / `save resume` cycle. If you run a backup tool that uses the same commands, schedule backups outside generation runs.
- The world keeps its ticking area budget while Chunkize runs. If your server already uses several ticking areas, lower `maxActiveAreas` so the total stays under 10. Chunkize also notices when the world is full and works with what is left. Areas left behind by a crash are cleared on startup.
- Already generated regions are processed much faster than fresh terrain, since loading is cheaper than generating.
- Nether radius is in nether blocks. A 1000 block nether radius covers the same map area as 8000 overworld blocks.
- Progress saved by Chunkize 1.x resumes as normal after upgrading.

## Development

```bash
pip install . pytest ruff
python -m pytest
ruff check src tests
```

The tests drive the generator against a simulated server, so they run without Bedrock.

## License

MIT, see [LICENSE](LICENSE).
