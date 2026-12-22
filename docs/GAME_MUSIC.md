# Game-music workflow

## Offline groove and optional local model

The default offline rules/fixture mode is deterministic, not an AI model.
A useful test prompt: `16 bars, 128 BPM, 4/4, minor, funk carioca 90s, Miami bass, video game instrumental loop, warm mid register, heavy bass, dry clap`.
The new groove parameters (volt kick and bass, electronic clap, toms, lead register)
are available to the existing planner and provider. Renderer velocity varies by
instrument and metrical emphasis. Existing lock and scope rules still apply.

For an optional actual local model set environment in the **app** process:

```sh
export JEV_PROVIDER=local
export LOCAL_MUSIC_ENDPOINT=http://127.0.0.1:11434/v1/chat/completions
export LOCAL_MUSIC_MODEL=<exact installed model name>
cd app
npm start
```

For LM Studio, typically set port 1234 and the model identifier loaded in that
server. On Windows PowerShell use `$env:LOCAL_MUSIC_MODEL="model-id"` etc.
Only an HTTP loopback endpoint is accepted. No TypeSafe key is passed. Model
output must contain exactly one valid choice per question. The adapter returns
one-hot selection values, not calibrated confidence. Local inference was
protocol-tested against a local mock; no actual Ollama/LM Studio model was
run in the development environment. Live TypeSafe requires explicitly selecting
live and configuring a key.

## Video-game exports

Use **Export MIDI** from the editor to get the complete SMF, loopStart/loopEnd
markers and fixed timeline. Export-only release protection reserves 24 ticks
near the end where a note begins before the guard. Existing score and editor
notes do not change.

The optional Mega Drive exporter uses a separate local copy of
[midi2vgm](https://github.com/akiyan/midi2vgm) (MIT). Tested converter script
blob 179577ca7e19aec66ef8f4022487eccce3d8ba93, not bundled. For example:

```sh
git clone https://github.com/akiyan/midi2vgm.git
cd app
python scripts/export-megadrive.py my-loop.mid my-loop.vgm --converter ../midi2vgm/scripts/genvgm.py --percussion psg
```

Choose `--percussion pcm` for generated electronic drum samples. It is
experimental: the converter writes three DAC streams; libgme in one tested
environment aborted on the generated PCM fixture, while PSG export decoded.
Use an emulator/SGDK supporting the format and verify the output rather than
assuming PCM is playable. Add `--xgmtool /path/to/SGDK/bin/xgmtool` if available
to produce an XGM candidate. No actual ROM/SGDK integration claimed yet.
The exporter verifies a constant-tempo full-piece loop, refuses overwriting,
checks final VGM loop position, and fills explicit waits to the exact target.
For sub-10ms PSG-only final tail it shortens only a verified wait before final
noise mute. It rejects any other overshooting data.

For other engines, use MIDI and render it in an appropriate sequencer.
The built-in browser preview is approximate, not a cycle-accurate emulator.

## Reproducible validation

```sh
cd app
npm run typecheck
npm test
npm run build
node --import tsx scripts/game-music-smoke.mjs /tmp/game-music-smoke
```

The smoke makes an actual HTTP composition and MIDI export in offline mode,
asserts 16 bars / 128 BPM, the loop markers and exact track end, and checks
clap/toms and dynamic velocity. It saves the output only to the specified
folder. No external service or API credits are needed.

### First verified result (2026-12-22)

- TypeScript typecheck, production Vite build, 64 unit/HTTP integration tests.
- Four Chromium headless smoke tests, including offline game groove composition,
  playback transport and loop toggle without browser runtime errors. Chromium
  can be selected with `CHROMIUM_PATH` on platforms with an installed executable.
- Three Python exporter tests: exact padding, safe PSG mute tail and invalid-tail rejection.
- Real HTTP offline composition: 16 bars, 128 BPM, 30 seconds. 48 lead notes
  (range MIDI 64–71), 96 bass notes, 14 harmony notes, 333 percussion events,
  dynamic velocities on all four tracks; exact MIDI loop markers 0 and 30,720.
- Exported PSG VGM decoded for the complete 30 seconds using Game Music Emu.
  PCM VGM export generated a candidate, but the decoder aborted; it remains
  experimental and not recommended for production until an SGDK-compatible
  emulator confirms it. No actual local-model generation, SGDK XGM conversion,
  listening judgment, or physical console test is claimed.
