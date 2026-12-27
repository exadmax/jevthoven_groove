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

## Procedural game-loop engine (no provider call)

`app/core/game-loop.ts` generates an original loop directly from a seed and
groove parameters — no model, API key, samples or external material. The
default preset expresses a generic 90s funk carioca / Miami bass reference as
groove-axis coordinates only: recurring kick syncopation with the bass locked
to the same onsets, electronic clap on beats 2 and 4, tom call-and-response,
eighth-note hats, light comping harmony and a warm mid-register lead.

```sh
cd app
node --import tsx scripts/game-loop.mjs /tmp/game-loop --bars 16 --bpm 128 --seed 42
```

- `--bars` accepts exactly 8, 16 or 32; every bar and the whole loop close
  exactly (16 bars at 128 BPM = 30,720 ticks = 30 s at PPQ 480).
- The same seed and parameters reproduce the project and the exported MIDI
  byte-for-byte; a different seed renders a different loop.
- Project identity and CLI file stem include the normalized musical
  configuration (`game-loop-<bars>bars-<bpm>bpm-seed<seed>-tonic<n>-<hash>`,
  where the hash fingerprints bars, BPM, seed, tonic, title and the merged
  groove parameters). Distinct tonics or groove options never collide or
  overwrite each other in one output directory; equivalent spellings
  (omitted vs explicit defaults) normalize to the same identity.
- Per-lane groove axes can be overridden in code via
  `generateGameLoop({groove: {drums: {kick: 'sparse', ...}}})`.
- `encodeGameLoopSMF` writes loopStart/loopEnd markers, an exact track end
  with the release guard at the seam, and the drum lane split into separate
  MIDI tracks per piece (Kick, Clap/Snare, Hats, Toms/Accents, all on the
  percussion channel), alongside Bass, Harmony and Lead.
- Provenance is recorded as `derived` with model `procedural-game-loop`;
  generated output is never presented as model output. Musical taste is not
  asserted by the tests — listen before shipping.

## Offline WAV render

`app/core/render-wav.ts` renders a generated project to PCM16 WAV end to end,
offline, with no provider, samples or external material. Percussion reuses
the original synthesized `drumSample` (now in `app/core/drums.ts`, shared with
the browser preview); melodic voices mirror the preview's oscillator and
envelope choices per instrument.

```sh
cd app
node --import tsx scripts/game-loop.mjs /tmp/game-loop --bars 8 --bpm 128 --seed 42 --wav
```

- Frame count is `round(loopSeconds * sampleRate)`: rendered duration differs
  from the exact musical duration by at most half a sample (bound: 1 sample),
  for 8/16/32 bars at any supported BPM. Sample rates: 22050/44100/48000,
  mono or stereo.
- Release tails crossing the loop end wrap into the start, so the seam is
  continuous without fading or erasing the tick-0 attack.
- Headroom: peak is attenuated only if it would exceed the target
  (default -1 dBFS); audio is never boosted and never clips.
- Safety limits: renders that would exceed `maxBytes` (default 64 MiB) are
  refused before allocation, and `maxBytes` options may only reduce that
  safe limit, never raise it. Mixer values are checked against the schema
  ranges (`volumeDb` in [-60, 6], `pan` in [-1, 1], both finite) because
  project validation alone does not enforce them; non-finite peaks and
  audio that would quantize to zero PCM are refused, as are silent
  projects (no notes, or all tracks muted).
- Same project and options reproduce the WAV byte-for-byte; rendering does
  not mutate the project or its MIDI export. The CLI keeps the musical stem
  for the default WAV (44100 Hz stereo, `<stem>.wav`); non-default settings
  add an unambiguous suffix (`<stem>-22050hz-mono.wav`) so renders of the
  same project coexist in one directory, and the CLI metadata names the
  file, naming mode, sample rate and channels explicitly. Musical taste is not asserted
  by the tests — listen before shipping.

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

Choose `--percussion pcm` explicitly for generated electronic drum samples.
The exporter now patches a temporary copy of the pinned MIT midi2vgm converter:
drum attacks are quantized to the NTSC video frame and combined into a single
PCM start for that frame, while up to three PCM voices retain tails. Source
checkout and license remain untouched. This avoids the SGDK optimizer dropping
coincident hits. Raw VGM with multiple DAC streams may still be unsupported by
some VGM players; validate the XGM round-trip instead. Add `--xgmtool /path/to/SGDK/bin/xgmtool` if available
to produce an XGM candidate. No actual ROM/SGDK integration claimed yet.
The exporter verifies a constant-tempo full-piece loop, refuses overwriting,
checks final VGM loop position, and fills explicit waits to the exact target.
Before converting, the exporter strictly validates the loop-marked SMF:
format-1 header and track chunk bounds, canonical bounded VLQs, complete
meta/channel/sysex events, exactly one constant tempo at tick 0, exactly
one `loopStart` at tick 0 and one `loopEnd` at the final tick (loop
markers in any other track are rejected; other markers stay valid), a
loop length that rounds to at least one 44.1 kHz sample, and an
End-of-Track at that same tick in every track. Missing, duplicated or
misplaced markers, invalid or changed tempo, truncated data and
inconsistent End-of-Track are rejected with explicit messages; SMF written
by this project's own exporter passes unchanged.
Before padding the converter VGM to the exact target it validates the
header/version, EOF/data/GD3/loop offsets and bounds, the full-piece loop
point at the data-stream start, total samples equal to loop samples, and a
complete GD3 footer ending the file; invalid input is rejected with the
file left byte-for-byte unchanged, and valid output replaces it atomically
with the footer preserved. For sub-10ms PSG-only final tail it shortens
only a verified wait before final noise mute (at most 441 samples). It
rejects any other overshooting data.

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

### SGDK-backed PCM correction (2026-12-22)

- Built the official XGMTool 1.74 from [SGDK commit 8ff3606](https://github.com/Stephane-D/SGDK/tree/8ff3606ff794a12a07e406a8c48864988d3eacb3).
- Generic offline fixture: corrected PCM VGM → XGM1 reported zero dropped
  simultaneous PCM commands, 207 PCM starts, 1,800 NTSC frames (30 seconds),
  explicit loop command at frame 1,800 pointing to start 0. XGM round-trip
  rendered 30 seconds in Game Music Emu. A private composition test also
  went from 168 duplicate-start warnings to zero, retaining 22 distinct
  composite samples and 227 starts; no private song or asset is published here.
- The CLI now validates the XGM1 file strictly when `--xgmtool` is
  supplied, per the SGDK XGM 1.01 specification: version and flags
  (reserved bits and multi-track rejected), sample-table entries inside
  the SLEN block (empty sentinel `$FFFF` with size 0 or 1, matching the
  real XGMTool as well as the spec text), block bounds, GD3 present
  exactly when flagged, no premature END, a single loop command at the
  expected frame optionally followed only by one final END, and at most one PCM start per frame (sample id 0
  is a channel stop, not a start). Incompatible output fails. Five Python
  exporter tests pass (including exact loop validation and rejecting
  unpinned converter input). The original source is never modified.
- XGM2 packed/unpacked generation was explored, but round-trip decoding
  failed in the SGDK Java tool itself. XGM1 is the validated route.
- The compiled game ROM still requires real playback, simultaneous SFX and
  volume checks. Do not confuse round-trip audio with hardware validation.
