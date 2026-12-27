/** Procedural original game loops: seed + groove parameters -> exact-length
 * ProjectFile, without any provider/model call. This is a deterministic
 * renderer over the existing bar-pattern grammar (see grooves.ts and
 * barpatterns.ts); it introduces no samples, melodies or external material.
 * The generic 90s funk carioca / Miami bass reference is expressed only as
 * groove-axis coordinates (recurring kick syncopation, electronic clap,
 * tom replies, bass locked to the kick, warm mid-register lead). */
import {ok, isInt, canonicalJSON} from './canon.js';
import {barCandidatesFor} from './barpatterns.js';
import {performedVelocity} from './expression.js';
import {encodeSMF} from './midi.js';
import {validateProject} from './score.js';
import {nextRandom} from './selection.js';
import {barTicks, ticksToSeconds} from './time.js';
import type {GrooveParams} from './grooves.js';
import type {HarmonySlot, LaneRole, Note, ProjectFile, Track} from './types.js';

export const GAME_LOOP_BARS = [8, 16, 32] as const;
export type GameLoopBars = typeof GAME_LOOP_BARS[number];

export interface GameLoopOptions {
  bars?: GameLoopBars;
  bpm?: number;
  seed?: number;
  tonicPitchClass?: number;
  title?: string;
  /** Per-lane groove-axis overrides, merged over the funk carioca preset. */
  groove?: Partial<Record<LaneRole, GrooveParams>>;
}

export const FUNK_CARIOCA_GROOVE: Record<LaneRole, GrooveParams> = {
  drums: {kick: 'volt', snare: 'clap', hats: 'eighths', accent: 'toms'},
  bass: {rhythm: 'volt', pitches: 'root_fifth'},
  harmony: {attack: 'comp', density: 'light'},
  lead: {register: 'mid', density: 'medium', syncopation: 'mixed'},
};

const METER = {numerator: 4, denominator: 4} as const;
const BAR_TICKS = barTicks(METER); // 1920 at PPQ 480
const ROLES: LaneRole[] = ['drums', 'bass', 'harmony', 'lead'];
/** Generic minor loop harmony, one slot per bar, repeating every 4 bars. */
const PROGRESSION: {offset: number; quality: HarmonySlot['quality']}[] = [
  {offset: 0, quality: 'minor'},
  {offset: 0, quality: 'minor'},
  {offset: 8, quality: 'major'},
  {offset: 10, quality: 'major'},
];

export function gameLoopEndTick(bars: number): number {
  return BAR_TICKS * bars;
}

export function gameLoopDurationSeconds(bars: number, bpm: number): number {
  return ticksToSeconds(gameLoopEndTick(bars), bpm);
}

/** Fully normalized musical configuration: defaults applied and groove
 * overrides merged over the preset, so equivalent option spellings
 * (omitted vs explicit default, any key order) normalize identically. */
export interface NormalizedGameLoopConfig {
  bars: GameLoopBars;
  bpm: number;
  seed: number;
  tonicPitchClass: number;
  title: string;
  groove: Record<LaneRole, GrooveParams>;
}

export function normalizeGameLoopOptions(options: GameLoopOptions = {}): NormalizedGameLoopConfig {
  const bars = options.bars ?? 16;
  const bpm = options.bpm ?? 128;
  const seed = options.seed ?? 1;
  const tonicPitchClass = options.tonicPitchClass ?? 0;
  ok((GAME_LOOP_BARS as readonly number[]).includes(bars), 'Game loop bars must be 8, 16 or 32');
  ok(isInt(bpm, 40, 220), 'Invalid BPM');
  ok(isInt(seed, 0, 0xffffffff), 'Invalid seed');
  ok(isInt(tonicPitchClass, 0, 11), 'Invalid tonic pitch class');
  const groove = Object.fromEntries(ROLES.map(role => [
    role, {...FUNK_CARIOCA_GROOVE[role], ...options.groove?.[role]},
  ])) as Record<LaneRole, GrooveParams>;
  return {
    bars, bpm, seed, tonicPitchClass, groove,
    title: options.title ?? `Procedural game loop (${bars} bars, ${bpm} BPM, seed ${seed})`,
  };
}

/** Deterministic 64-bit FNV-1a fingerprint of the normalized configuration
 * (canonical JSON, so key order does not matter). Identity only — this is
 * not a cryptographic hash. Distinct musical configurations (tonic, groove,
 * title, seed, bars, BPM) get distinct fingerprints; equivalent spellings
 * of the same configuration share one. */
export function gameLoopConfigHash(options: GameLoopOptions = {}): string {
  const bytes = new TextEncoder().encode(canonicalJSON(normalizeGameLoopOptions(options)));
  let hash = 0xcbf29ce484222325n;
  for (const byte of bytes) {
    hash ^= BigInt(byte);
    hash = BigInt.asUintN(64, hash * 0x100000001b3n);
  }
  return hash.toString(16).padStart(16, '0');
}

/** Deterministic project identity including every normalized musical
 * configuration field, readable fields first and the fingerprint last. */
export function gameLoopId(options: GameLoopOptions = {}): string {
  const c = normalizeGameLoopOptions(options);
  return `game-loop-${c.bars}bars-${c.bpm}bpm-seed${c.seed}-tonic${c.tonicPitchClass}-${gameLoopConfigHash(options)}`;
}

/** File stem for CLI/export output; same identity as the project ID, so
 * distinct configurations never overwrite each other in one directory and
 * identical parameters reproduce the same files byte-for-byte. */
export function gameLoopFileStem(options: GameLoopOptions = {}): string {
  return gameLoopId(options);
}

function makeTrack(role: LaneRole): Track {
  const defs: Record<LaneRole, Partial<Track>> = {
    lead: {name: 'Lead', instrumentId: 'electric_keys', program: 4, channel: 0, volumeDb: -10},
    bass: {name: 'Bass', instrumentId: 'round_bass', program: 33, channel: 1, volumeDb: -8},
    harmony: {name: 'Harmony', instrumentId: 'organ', program: 16, channel: 2, volumeDb: -16},
    drums: {name: 'Drums', instrumentId: 'drum_kit', program: 0, channel: 9, volumeDb: -8},
  };
  return {
    id: role, role, pan: 0, muted: false, solo: false, locked: false, notes: [],
    ...defs[role],
  } as Track;
}

/** Generate an original, exactly-closing game loop. Same options (including
 * seed) always produce a deep-equal project and byte-identical MIDI. */
export function generateGameLoop(options: GameLoopOptions = {}): ProjectFile {
  const config = normalizeGameLoopOptions(options);
  const {bars, bpm, seed, groove} = config;
  const tonic = config.tonicPitchClass;
  const id = gameLoopId(options);

  const harmonicPlan: HarmonySlot[] = Array.from({length: bars}, (_, bar) => {
    const step = PROGRESSION[bar % PROGRESSION.length];
    return {
      startTick: bar * BAR_TICKS,
      endTick: (bar + 1) * BAR_TICKS,
      rootPitchClass: (tonic + step.offset) % 12,
      quality: step.quality,
    };
  });

  const tracks = ROLES.map(makeTrack);
  let samplerState = seed;
  let lastLeadPitch: number | null = null;
  let prevVoicing: number[] | null = null;

  for (let bar = 0; bar < bars; bar++) {
    const slot = harmonicPlan[bar];
    for (const track of tracks) {
      const candidates = barCandidatesFor({
        role: track.role, span: BAR_TICKS, slot, vocab: 'minor', tonic,
        lastPitch: track.role === 'lead' ? lastLeadPitch : null,
        prevVoicing: track.role === 'harmony' ? prevVoicing : null,
        holdNoteIds: [], motif: null,
        seed: (seed ^ Math.imul(bar + 1, 0x9e3779b1) ^ Math.imul(ROLES.indexOf(track.role) + 1, 0x85ebca6b)) >>> 0,
        groove: groove[track.role],
      });
      const draw = nextRandom(samplerState);
      samplerState = draw.seed;
      const candidate = candidates[Math.floor(draw.value * candidates.length) % candidates.length];
      let offset = 0;
      let seq = 0;
      for (const event of candidate.events) {
        if (event.kind === 'note') {
          for (const pitch of event.pitches) {
            const startTick = bar * BAR_TICKS + offset;
            const note: Note = {
              id: `game-loop-${track.role}-${bar}-${seq++}`,
              startTick,
              durationTicks: Math.min(event.gateTicks, gameLoopEndTick(bars) - startTick),
              midi: pitch,
              velocity: performedVelocity(track.role, pitch, startTick, BAR_TICKS, seed),
              locked: false,
              source: {kind: 'derived', decisionIds: [`game-loop:${seed}:${track.role}:${bar}`], parentNoteIds: []},
            };
            track.notes.push(note);
            if (track.role === 'lead') lastLeadPitch = pitch;
          }
          if (track.role === 'harmony') prevVoicing = [...event.pitches];
        }
        offset += event.durationTicks;
      }
      ok(offset === BAR_TICKS, `Bar ${bar} for ${track.role} does not close exactly`);
    }
  }

  const project: ProjectFile = {
    schemaVersion: 'jev-music.project.v1',
    id,
    revisionId: `${id}-r1`,
    title: config.title,
    // Fixed timestamps keep the same seed byte-for-byte reproducible.
    createdAt: '1970-01-01T00:00:00Z',
    updatedAt: '1970-01-01T00:00:00Z',
    prompt: 'Procedural original game loop; generic 90s funk carioca groove reference; no provider call.',
    ppq: 480,
    tempoBpm: bpm,
    meter: {...METER},
    swing: {mode: 'straight', ratio: 0.5},
    lengthBars: bars,
    sections: [{id: 'loop', name: 'Loop', role: 'loop', startTick: 0, endTick: gameLoopEndTick(bars)}],
    harmonicPlan,
    tracks,
    generation: {
      provenance: 'derived',
      model: 'procedural-game-loop',
      candidateVersion: 'events.v1',
      contextMode: 'full',
      selection: {mode: 'sample', temperature: 0, seed},
      partial: false,
      requestedLengthBars: bars,
      history: [],
    },
  };
  validateProject(project);
  return project;
}

/** SMF export for game loops: loop markers, exact end, and the drum lane
 * split into separate tracks per piece (kick / clap-snare / hats / toms). */
export function encodeGameLoopSMF(project: ProjectFile): Buffer {
  return encodeSMF(project, {loopMarkers: true, splitDrumTracks: true});
}
