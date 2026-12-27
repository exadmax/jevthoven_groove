import {test,assert} from 'vitest';
import {execFileSync} from 'node:child_process';
import {mkdtempSync,readdirSync,readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {generateGameLoop,encodeGameLoopSMF,GAME_LOOP_BARS} from '../core/game-loop.js';
import {renderProjectToWav} from '../core/render-wav.js';
import type {ProjectFile} from '../core/types.js';

const samples=(wav:Buffer)=>{
  const out=new Float32Array((wav.length-44)/2);
  for(let i=0;i<out.length;i++)out[i]=wav.readInt16LE(44+i*2)/32767;
  return out;
};
const rms=(xs:Float32Array)=>Math.sqrt(xs.reduce((a,x)=>a+x*x,0)/xs.length);

test('wav timing: 8/16/32 bars render to exact frame counts within one sample',()=>{
  for(const bars of GAME_LOOP_BARS){
    for(const bpm of [40,127,128,220]){
      const rendered=renderProjectToWav(generateGameLoop({bars,bpm,seed:42}),{sampleRate:22050,channels:1});
      const exact=bars*4*60/bpm;
      assert.equal(rendered.frames,Math.round(exact*22050));
      assert.isAtMost(Math.abs(rendered.frames-exact*22050),1);
      assert.equal(rendered.wav.length,44+rendered.frames*2);
      assert.equal(rendered.wav.toString('ascii',0,4),'RIFF');
      assert.equal(rendered.wav.toString('ascii',8,12),'WAVE');
      assert.equal(rendered.wav.readUInt32LE(24),22050);
      assert.equal(rendered.wav.readUInt16LE(22),1);
      assert.equal(rendered.wav.readUInt32LE(40),rendered.frames*2);
    }
  }
});

test('wav identity: same seed/config byte-identical, different seed or tonic differs, MIDI unchanged',()=>{
  const a=generateGameLoop({bars:8,bpm:128,seed:42,tonicPitchClass:0});
  const b=generateGameLoop({bars:8,bpm:128,seed:42,tonicPitchClass:0});
  const otherSeed=generateGameLoop({bars:8,bpm:128,seed:7,tonicPitchClass:0});
  const otherTonic=generateGameLoop({bars:8,bpm:128,seed:42,tonicPitchClass:5});
  assert.deepEqual(renderProjectToWav(a).wav,renderProjectToWav(b).wav);
  assert.notDeepEqual(renderProjectToWav(a).wav,renderProjectToWav(otherSeed).wav);
  assert.notDeepEqual(renderProjectToWav(a).wav,renderProjectToWav(otherTonic).wav);
  // Rendering must not mutate the project or its default MIDI export.
  const before=encodeGameLoopSMF(a);
  renderProjectToWav(a);
  assert.deepEqual(encodeGameLoopSMF(a),before);
});

test('wav headroom and content: peak at or below -1 dBFS, no clipping, no undue silence',()=>{
  const rendered=renderProjectToWav(generateGameLoop({bars:8,bpm:128,seed:42}));
  assert.isAtMost(rendered.peakAfterHeadroom,Math.pow(10,-1/20)+1e-9);
  assert.isAbove(rendered.peakAfterHeadroom,.1);
  const xs=samples(rendered.wav);
  assert.isTrue(xs.every(x=>Math.abs(x)<1));
  assert.isAbove(rms(xs),.01);
  // Every bar carries signal: no silent bar inside the loop.
  const framesPerBar=rendered.frames/8;
  for(let bar=0;bar<8;bar++){
    const slice=xs.subarray(Math.floor(bar*framesPerBar)*2,Math.floor((bar+1)*framesPerBar)*2);
    assert.isAbove(rms(slice),.005,`bar ${bar} silent`);
  }
});

test('wav seam: loop boundary is continuous and the tick-0 attack survives',()=>{
  const rendered=renderProjectToWav(generateGameLoop({bars:8,bpm:128,seed:42}),{channels:1});
  const xs=samples(rendered.wav);
  let maxInternalStep=0;
  for(let i=1;i<xs.length;i++)maxInternalStep=Math.max(maxInternalStep,Math.abs(xs[i]-xs[i-1]));
  const seamStep=Math.abs(xs[0]-xs[xs.length-1]);
  assert.isAtMost(seamStep,maxInternalStep);
  // Attack preserved: strong signal right after the seam, not faded away.
  assert.isAbove(rms(xs.subarray(0,Math.floor(rendered.sampleRate*.05))),.01);
  assert.isAbove(rms(xs.subarray(xs.length-Math.floor(rendered.sampleRate*.05))),.001);
});

test('wav seam: release tail crossing the end wraps into the loop start',()=>{
  const project=generateGameLoop({bars:8,bpm:128,seed:42});
  const silent:ProjectFile=JSON.parse(JSON.stringify(project));
  for(const track of silent.tracks)track.notes=[];
  const harmony=silent.tracks.find(t=>t.role==='harmony')!;
  harmony.notes=[{id:'tail',startTick:8*1920-120,durationTicks:120,midi:60,velocity:110,locked:false,
    source:{kind:'derived',decisionIds:['test'],parentNoteIds:[]}}];
  const rendered=renderProjectToWav(silent,{channels:1});
  const xs=samples(rendered.wav);
  // The organ release (.1 s) starts at the loop end and must be audible
  // wrapped into the first samples instead of being cut off.
  assert.isAbove(rms(xs.subarray(0,Math.floor(rendered.sampleRate*.05))),.001);
});

test('wav negatives: invalid options, oversize and silent projects are refused',()=>{
  const project=generateGameLoop({bars:8,seed:42});
  assert.throws(()=>renderProjectToWav(project,{sampleRate:12345 as never}));
  assert.throws(()=>renderProjectToWav(project,{channels:3 as never}));
  assert.throws(()=>renderProjectToWav(project,{targetPeakDb:3}));
  assert.throws(()=>renderProjectToWav(project,{maxBytes:1024}));
  const silent:ProjectFile=JSON.parse(JSON.stringify(project));
  for(const track of silent.tracks)track.notes=[];
  assert.throws(()=>renderProjectToWav(silent),/Silent render/);
  const muted:ProjectFile=JSON.parse(JSON.stringify(project));
  for(const track of muted.tracks)track.muted=true;
  assert.throws(()=>renderProjectToWav(muted),/Silent render/);
});

test('wav CLI: --wav writes one short review WAV beside MIDI/JSON with matching stem',()=>{
  const dir=mkdtempSync(join(tmpdir(),'game-loop-wav-'));
  const out=JSON.parse(execFileSync(process.execPath,
    ['--import','tsx','scripts/game-loop.mjs',dir,'--bars','8','--bpm','128','--seed','42','--wav'],
    {cwd:fileURLToPath(new URL('..',import.meta.url)),encoding:'utf8'}));
  assert.equal(out.wav.frames,15*44100);
  assert.equal(out.wav.channels,2);
  assert.isAtMost(out.wav.peakAfterHeadroom,Math.pow(10,-1/20)+1e-9);
  const files=readdirSync(dir).sort();
  assert.deepEqual(files,out.files.slice().sort());
  const wav=readFileSync(join(dir,out.wav.file));
  assert.equal(wav.length,out.wav.bytes);
  assert.equal(wav.toString('ascii',0,4),'RIFF');
  assert.ok(out.wav.file.startsWith(out.id));
});

test('wav negatives: out-of-schema mixer values cannot overflow to Infinity/NaN',()=>{
  const base=generateGameLoop({bars:8,seed:42});
  const single=(volumeDb:number,pan=0):ProjectFile=>{
    const project:ProjectFile=JSON.parse(JSON.stringify(base));
    for(const track of project.tracks)track.notes=[];
    const harmony=project.tracks.find(t=>t.role==='harmony')!;
    harmony.volumeDb=volumeDb;harmony.pan=pan;
    harmony.notes=[{id:'bug',startTick:0,durationTicks:480,midi:60,velocity:127,locked:false,
      source:{kind:'derived',decisionIds:['test'],parentNoteIds:[]}}];
    return project;
  };
  // Exact reported reproduction: previously Infinity peak, NaN after
  // headroom and an all-zero WAV instead of a rejection.
  for(const volumeDb of [800,1000,7,-61,Number.NaN,Number.POSITIVE_INFINITY])
    assert.throws(()=>renderProjectToWav(single(volumeDb)),/volumeDb/);
  for(const pan of [2,-2,Number.NaN,Number.POSITIVE_INFINITY])
    assert.throws(()=>renderProjectToWav(single(-10,pan)),/pan/);
  // Schema boundaries are accepted and stay finite with non-zero PCM.
  for(const [volumeDb,pan] of [[6,1],[-60,-1],[-10,0]] as const){
    const rendered=renderProjectToWav(single(volumeDb,pan));
    assert.isTrue(Number.isFinite(rendered.peakBeforeHeadroom));
    assert.isTrue(Number.isFinite(rendered.peakAfterHeadroom));
    assert.isTrue(Number.isFinite(rendered.appliedGainDb));
    assert.isAbove(rendered.peakAfterHeadroom,0);
    assert.isTrue(samples(rendered.wav).some(x=>x!==0));
  }
  // Audio too quiet to survive PCM16 quantization is refused, not zeroed.
  const whisper=single(-60);
  whisper.tracks.find(t=>t.role==='harmony')!.notes[0].velocity=1;
  assert.throws(()=>renderProjectToWav(whisper),/zero PCM/);
});

test('wav negatives: maxBytes may only reduce the 64 MiB safe limit',()=>{
  const project=generateGameLoop({bars:8,seed:42});
  assert.throws(()=>renderProjectToWav(project,{maxBytes:64*1024*1024+1}),/safe limit/);
  assert.throws(()=>renderProjectToWav(project,{maxBytes:Number.MAX_SAFE_INTEGER}),/safe limit/);
  const atLimit=renderProjectToWav(project,{maxBytes:64*1024*1024});
  assert.isAbove(atLimit.frames,0);
});

test('wav identity: default 8-bar review render is byte-for-byte stable',async()=>{
  const {createHash}=await import('node:crypto');
  const rendered=renderProjectToWav(generateGameLoop({bars:8,bpm:128,seed:42,tonicPitchClass:0}));
  assert.equal(createHash('sha256').update(rendered.wav).digest('hex'),
    '44cff39f63c70043664fc4e164dc0f56df19183fc0be09aa7ea31fee5cd2135b');
});

test('wav CLI: non-default settings coexist with the default WAV, rerun identical',async()=>{
  const {createHash}=await import('node:crypto');
  const hash=(path:string)=>createHash('sha256').update(readFileSync(path)).digest('hex');
  const dir=mkdtempSync(join(tmpdir(),'game-loop-wav-coexist-'));
  const cwd=fileURLToPath(new URL('..',import.meta.url));
  const run=(extra:string[])=>JSON.parse(execFileSync(process.execPath,
    ['--import','tsx','scripts/game-loop.mjs',dir,'--bars','8','--bpm','128','--seed','42','--wav',...extra],
    {cwd,encoding:'utf8'}));
  const stereo=run([]);
  const mono=run(['--mono','--sample-rate','22050']);
  assert.equal(stereo.wav.naming,'default');
  assert.equal(mono.wav.naming,'suffixed');
  assert.equal(mono.wav.sampleRate,22050);
  assert.equal(mono.wav.channels,1);
  assert.ok(mono.wav.file.endsWith('-22050hz-mono.wav'));
  assert.notEqual(stereo.wav.file,mono.wav.file);
  // MIDI/JSON keep the musical stem; both WAVs coexist beside them.
  const files=readdirSync(dir).sort();
  assert.equal(files.length,4);
  assert.ok(files.includes(stereo.wav.file)&&files.includes(mono.wav.file));
  const stereoHash=hash(join(dir,stereo.wav.file));
  const monoHash=hash(join(dir,mono.wav.file));
  assert.equal(stereoHash,'44cff39f63c70043664fc4e164dc0f56df19183fc0be09aa7ea31fee5cd2135b');
  assert.notEqual(stereoHash,monoHash);
  // Identical reruns reproduce both files byte-for-byte, no overwrite drift.
  run([]);run(['--mono','--sample-rate','22050']);
  assert.equal(hash(join(dir,stereo.wav.file)),stereoHash);
  assert.equal(hash(join(dir,mono.wav.file)),monoHash);
  assert.equal(readdirSync(dir).length,4);
});
