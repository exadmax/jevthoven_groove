/** Offline WAV renderer: ProjectFile -> PCM16 WAV, end to end, no provider,
 * samples or external material. Melodic voices mirror the browser preview's
 * oscillator/envelope choices (web/src/audio.ts); percussion reuses the
 * original synthesized drumSample now shared from core/drums.ts.
 *
 * Loop timing: frame count is round(loopSeconds * sampleRate), so the
 * rendered duration differs from the exact musical duration by at most
 * half a sample (documented bound: <= 1 sample). Note starts are rounded
 * the same way. Release tails that cross the loop end wrap to the start,
 * so the seam is continuous without fading or erasing the musical attack
 * at tick 0. */
import {ok, isInt} from './canon.js';
import {drumSample} from './drums.js';
import {validateProject} from './score.js';
import {barTicks, performedNote, PPQ} from './time.js';
import type {ProjectFile, Track} from './types.js';

export interface RenderWavOptions {
  sampleRate?: 22050 | 44100 | 48000;
  channels?: 1 | 2;
  /** Peak ceiling in dBFS; audio is only attenuated, never boosted. */
  targetPeakDb?: number;
  /** Refuse to render if the WAV would exceed this many bytes. */
  maxBytes?: number;
}

export interface RenderedWav {
  wav: Buffer;
  sampleRate: number;
  channels: number;
  frames: number;
  durationSeconds: number;
  exactDurationSeconds: number;
  peakBeforeHeadroom: number;
  peakAfterHeadroom: number;
  appliedGainDb: number;
  loopEndTick: number;
}

export const DEFAULT_MAX_WAV_BYTES = 64 * 1024 * 1024;

interface Voice {wave: 'sine' | 'triangle' | 'sawtooth' | 'square'; attack: number; decay: number; sustain: number; release: number}
function voiceFor(track: Track): Voice {
  const inst = track.instrumentId;
  if (inst === 'organ') return {wave: 'sine', attack: .02, decay: 0, sustain: 1, release: .1};
  if (inst === 'pluck') return {wave: 'triangle', attack: .005, decay: .3, sustain: 0, release: .05};
  if (inst === 'round_bass' || inst === 'synth_bass')
    return {wave: inst === 'synth_bass' ? 'sawtooth' : 'triangle', attack: .01, decay: .2, sustain: .6, release: .1};
  if (inst === 'bright_lead') return {wave: 'square', attack: .03, decay: .25, sustain: .4, release: .15};
  return {wave: 'triangle', attack: .03, decay: .25, sustain: .4, release: .15};
}

function oscillator(wave: Voice['wave'], phase: number): number {
  const x = phase / (2 * Math.PI);
  const frac = x - Math.floor(x);
  switch (wave) {
    case 'sine': return Math.sin(phase);
    case 'sawtooth': return 2 * frac - 1;
    case 'square': return frac < .5 ? .6 : -.6;
    case 'triangle': return 2 * Math.abs(2 * frac - 1) - 1;
  }
}

/** ADSR level at time t for a note gated for `gate` seconds. */
function envelope(voice: Voice, t: number, gate: number): number {
  if (t < voice.attack) return voice.attack > 0 ? t / voice.attack : 1;
  if (t < gate) {
    if (voice.decay > 0 && t < voice.attack + voice.decay) {
      const k = (t - voice.attack) / voice.decay;
      return 1 + (voice.sustain - 1) * k;
    }
    return voice.sustain;
  }
  const held = envelope(voice, Math.min(gate, voice.attack + voice.decay), Number.POSITIVE_INFINITY);
  const k = (t - gate) / voice.release;
  return k >= 1 ? 0 : held * (1 - k);
}

export function renderProjectToWav(project: ProjectFile, options: RenderWavOptions = {}): RenderedWav {
  // validateProject does not enforce the schema's mixer ranges, so a
  // hand-built project could carry volumeDb=800 and overflow to Infinity.
  for (const track of project.tracks) {
    ok(Number.isFinite(track.volumeDb) && track.volumeDb >= -60 && track.volumeDb <= 6,
      `Track ${track.id} volumeDb outside schema range [-60, 6]`);
    ok(Number.isFinite(track.pan) && track.pan >= -1 && track.pan <= 1,
      `Track ${track.id} pan outside schema range [-1, 1]`);
  }
  validateProject(project);
  const sampleRate = options.sampleRate ?? 44100;
  const channels = options.channels ?? 2;
  const targetPeakDb = options.targetPeakDb ?? -1;
  const maxBytes = options.maxBytes ?? DEFAULT_MAX_WAV_BYTES;
  ok([22050, 44100, 48000].includes(sampleRate), 'Unsupported sample rate');
  ok(channels === 1 || channels === 2, 'Channels must be 1 or 2');
  ok(Number.isFinite(targetPeakDb) && targetPeakDb <= 0 && targetPeakDb >= -24, 'Invalid target peak');
  ok(isInt(maxBytes, 1024) && maxBytes <= DEFAULT_MAX_WAV_BYTES,
    `maxBytes must be between 1024 and the safe limit ${DEFAULT_MAX_WAV_BYTES}; options may only reduce it`);

  const loopEndTick = barTicks(project.meter) * project.lengthBars;
  const secondsPerTick = 60 / (project.tempoBpm * PPQ);
  const exactDurationSeconds = loopEndTick * secondsPerTick;
  const frames = Math.round(exactDurationSeconds * sampleRate);
  ok(frames > 0, 'Empty render');
  const wavBytes = 44 + frames * channels * 2;
  ok(wavBytes <= maxBytes, `WAV would be ${wavBytes} bytes, exceeding limit ${maxBytes}`);

  const mix = new Float32Array(frames * channels);
  const anySolo = project.tracks.some(t => t.solo);
  const drumCache = new Map<number, Float32Array>();
  const tickToFrame = (tick: number) => Math.round(tick * secondsPerTick * sampleRate);

  for (const track of project.tracks) {
    if (track.muted || (anySolo && !track.solo)) continue;
    const trackGain = Math.pow(10, (track.volumeDb ?? -10) / 20);
    const voice = voiceFor(track);
    const pan = Math.max(-1, Math.min(1, track.pan));
    const angle = (pan + 1) * Math.PI / 4;
    const gainL = channels === 1 ? 1 : Math.cos(angle);
    const gainR = channels === 1 ? 0 : Math.sin(angle);
    const addAt = (frame: number, value: number) => {
      let wrapped = frame;
      if (wrapped >= frames) wrapped -= frames;
      if (wrapped >= frames) wrapped %= frames;
      if (channels === 1) mix[wrapped] += value;
      else { mix[wrapped * 2] += value * gainL; mix[wrapped * 2 + 1] += value * gainR; }
    };
    for (const note of track.notes) {
      const performed = performedNote(note, project.swing.ratio);
      const startFrame = tickToFrame(performed.startTick);
      const gateSeconds = Math.max(.03, performed.durationTicks * secondsPerTick);
      const gain = trackGain * (note.velocity / 127);
      if (track.role === 'drums') {
        let sample = drumCache.get(note.midi);
        if (!sample) { sample = drumSample(note.midi, sampleRate); drumCache.set(note.midi, sample); }
        for (let i = 0; i < sample.length; i++) addAt(startFrame + i, sample[i] * gain);
      } else {
        const frequency = 440 * Math.pow(2, (note.midi - 69) / 12);
        const totalFrames = Math.min(frames, Math.ceil((gateSeconds + voice.release) * sampleRate));
        const phaseStep = frequency / sampleRate;
        for (let i = 0; i < totalFrames; i++) {
          const t = i / sampleRate;
          const level = envelope(voice, t, gateSeconds);
          if (level <= 0) continue;
          addAt(startFrame + i, oscillator(voice.wave, 2 * Math.PI * phaseStep * i) * level * gain);
        }
      }
    }
  }

  let peak = 0;
  for (const value of mix) {
    ok(Number.isFinite(value), 'Non-finite sample in mix; render refused');
    peak = Math.max(peak, Math.abs(value));
  }
  ok(Number.isFinite(peak) && peak > 0, 'Silent render refused: project produced no audio');
  const targetPeak = Math.pow(10, targetPeakDb / 20);
  const gain = peak > targetPeak ? targetPeak / peak : 1;
  if (gain !== 1) for (let i = 0; i < mix.length; i++) mix[i] *= gain;

  const wav = Buffer.alloc(wavBytes);
  wav.write('RIFF', 0, 'ascii');
  wav.writeUInt32LE(wavBytes - 8, 4);
  wav.write('WAVE', 8, 'ascii');
  wav.write('fmt ', 12, 'ascii');
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20); // PCM
  wav.writeUInt16LE(channels, 22);
  wav.writeUInt32LE(sampleRate, 24);
  wav.writeUInt32LE(sampleRate * channels * 2, 28);
  wav.writeUInt16LE(channels * 2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36, 'ascii');
  wav.writeUInt32LE(frames * channels * 2, 40);
  let maxPcm = 0;
  for (let i = 0; i < mix.length; i++) {
    const clamped = Math.max(-1, Math.min(1, mix[i]));
    const pcm = Math.round(clamped * 32767);
    maxPcm = Math.max(maxPcm, Math.abs(pcm));
    wav.writeInt16LE(pcm, 44 + i * 2);
  }
  ok(maxPcm > 0, 'Silent render refused: audio quantized to zero PCM');

  return {
    wav, sampleRate, channels, frames,
    durationSeconds: frames / sampleRate,
    exactDurationSeconds,
    peakBeforeHeadroom: peak,
    peakAfterHeadroom: peak * gain,
    appliedGainDb: 20 * Math.log10(gain),
    loopEndTick,
  };
}
