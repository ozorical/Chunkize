# Changelog

## 2.0.0

- Needs Endstone 0.11.17 or newer. Endstone 0.11.14 dropped Python 3.10, so Chunkize needs Python 3.11 or newer too
- Added /chunkize map, a map item that draws the run live: green is generated, yellow is generating, grey is still to come, red was skipped and blue is the CRABSMP zone. It only redraws when something changed and keeps working after a restart
- Added /chunkize bar, a boss bar with progress, speed and time left
- Added pauseWhilePlayersOnline. Generation steps aside while anyone is online, saves its progress, and carries on once the server has been empty for resumeDelaySeconds
- The generator runs every tick instead of every 3 to 10, and a batch's settle time starts the moment its last chunk loads, so a finished batch is replaced on the next tick instead of waiting for the next check. Settle and batch timeouts are counted in server ticks, so a lagging server waits longer instead of timing batches out
- Ticking areas now ramp up with a slow start. The count doubles every 2 seconds while the server has headroom, reaching full speed in seconds instead of up to 45 seconds with the old one at a time ramp, then grows one at a time near the limit and halves under heavy load. When something else uses part of the world's ten ticking areas, Chunkize settles on what is left without slowing down
- Big runs plan faster and use far less memory. A 50,000 block radius went from 219 MB to 25 MB, and a circle that size plans in 1.2 seconds instead of 3.5, so /chunkize start stalls the server for a fraction of the time
- Fixed the console rejecting /chunkize config <mode> (#8)
- Fixed a batch that timed out and was retried counting its chunks twice, which could show 100% before the run was done
- Fixed progress drifting after a pause when batches past the saved point had already finished or been skipped
- Fixed /chunkize config writing the mode where it was ignored when config.toml had no [generation] section
- Removed checkIntervalTicks, the generator always checks every tick now
- Code follows PEP 8 naming and is checked with ruff, and a test suite drives the generator against a simulated server (#6)

## 1.1.0

- Fixed the missing and half generated chunks that showed up as black holes in the map. Bedrock does not finalize a chunk until its neighbours are loaded, so every chunk sitting on a batch edge was written unfinished. Batches now load a one chunk margin around themselves, configurable with edgeMargin, and only the interior is counted as done. In simulation this took the unfinalized share of a 15,876 chunk run from 29% to zero
- Batches are now released once every chunk in the batch and its margin has loaded, rather than after a fixed wait, so a batch is held exactly as long as it needs and no longer
- Added CRABSMP mode, a [crabsmp] section that keeps Chunkize from loading, generating or touching anything within crabsmpRadius blocks (400 by default) of x=0 z=0, including batch margins. Starting from 0 0 just begins outside the zone
- Ticking areas left behind by a crash or a hard shutdown are cleared in every dimension on startup, instead of eating the world's ten area budget until someone removed them by hand
- A chunk that finishes loading now clears from every batch waiting on it, so overlapping batches no longer time each other out
- Skipped chunk counts only count chunks that were actually being generated, instead of including the margin
- cellChunks is capped at 10 - 2 x edgeMargin so a batch and its margin always fit inside a ticking area
- Removed settleMinSeconds, verifyGeneration and stampChunks, which the margin and the load check replace

## 1.0.3

- Added a /chunkize config command that opens an in game pop up to pick a speed mode: light (~10 chunks/s), medium (~50 chunks/s) or intense (~150 chunks/s), medium is used by default until you choose. From the console use /chunkize config <light|medium|intense>
- Much faster generation, measured several times more chunks per second than before on an idle server, governed by the chosen mode
- Batch completion is now verified instead of timed, a batch is released the moment its chunks have actually generated and is held (up to settleSeconds) if any are still finishing, so it is both faster and free of the patchy or missing chunks a blind timer could leave behind
- Generation speed adapts to server load, it runs more batches in parallel while the server stays under targetMspt milliseconds per tick and sheds them when load climbs, so it goes fast on an idle server without dragging down tick rate when players are on
- Fixed the server running out of memory and crashing on long runs, the world save is now flushed to disk on a cycle (save hold / save query / save resume) so unsaved chunks cannot pile up in RAM without bound
- Hitting the world ticking area limit now backs off and keeps generating with what is available instead of failing repeatedly, and it falls back gracefully on older Endstone builds that do not report tick timing

## 1.0.2

- Fixed regions only partially saving to disk, ticking areas were being removed as soon as chunks reported loaded, which could cut off generation before it finished
- Batches now hold their ticking area for a settle period after all chunks have loaded, configurable with settleSeconds
- Every chunk is stamped with a touch-and-restore block write before its batch completes, marking it dirty so the server is guaranteed to persist it, configurable with stampChunks
- Removed the shortcut that skipped batches whose chunks appeared loaded, neighbouring areas report partially generated border chunks as loaded so the shortcut could skip unfinished terrain

## 1.0.1

- Fixed intermittent "ticking area already exists" errors caused by reusing an area name in the same tick it was removed
- Ticking areas are no longer removed during chunk load events, removal now happens on the scheduler cycle
- Batches that are already fully loaded complete without creating a ticking area at all
- Timed out batches go through a retry queue instead of an instant remove and re-add
- Command feedback is captured instead of spamming the console, no more "Failed to execute tickingarea as Null" log noise
- Failed area creation now cleans up after itself before retrying

## 1.0.0

- Initial release
- Pregenerate chunks in any dimension with /chunkize start, driven by ticking areas
- Square and circle shapes with a spiral generation order from the center
- Live progress, speed and ETA through /chunkize status
- Pause, resume and cancel at any time
- Progress is saved to disk and survives server restarts, with optional auto resume
- Configurable batch size, concurrency, timeouts and radius cap in config.toml
