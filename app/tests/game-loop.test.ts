import {test,assert} from 'vitest';
import {generateGameLoop,encodeGameLoopSMF,gameLoopEndTick,gameLoopDurationSeconds,gameLoopFileStem,gameLoopConfigHash,GAME_LOOP_BARS} from '../core/game-loop.js';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {mkdtempSync,readdirSync,readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {parseSMF} from '../core/midi.js';

const trackNames=(m:ReturnType<typeof parseSMF>)=>m.tracks.map(t=>{
  const name=t.find(e=>e.metaType===3);
  return name?Buffer.from(name.data!).toString():'';
});

test('game loop: 8/16/32 bars close exactly with loop markers and exact track ends',()=>{
  for(const bars of GAME_LOOP_BARS){
    const project=generateGameLoop({bars,bpm:128,seed:42});
    const end=gameLoopEndTick(bars);
    assert.equal(project.lengthBars,bars);
    assert.equal(end,bars*1920);
    assert.equal(gameLoopDurationSeconds(bars,128),bars*4*60/128);
    assert.isTrue(project.tracks.every(t=>t.notes.length>0));
    assert.isTrue(project.tracks.every(t=>t.notes.every(n=>n.startTick>=0&&n.startTick+n.durationTicks<=end)));
    const midi=parseSMF(encodeGameLoopSMF(project));
    const markers=midi.tracks[0].filter(e=>e.metaType===6);
    assert.deepEqual(markers.map(e=>[e.tick,Buffer.from(e.data!).toString()]),[[0,'loopStart'],[end,'loopEnd']]);
    assert.isTrue(midi.tracks.every(t=>t.at(-1)?.tick===end));
    // No note-off at or beyond the seam: the loop restarts cleanly at tick 0.
    assert.isTrue(midi.tracks.every(t=>t.filter(e=>e.type==='off').every(e=>e.tick<end)));
    assert.isTrue(midi.tracks.some(t=>t.some(e=>e.type==='on'&&e.tick===0)));
  }
});

test('game loop: same seed reproduces project and MIDI byte-for-byte; other seed differs',()=>{
  const a=generateGameLoop({bars:16,bpm:128,seed:20261227});
  const b=generateGameLoop({bars:16,bpm:128,seed:20261227});
  const c=generateGameLoop({bars:16,bpm:128,seed:7});
  assert.deepEqual(a,b);
  assert.deepEqual(encodeGameLoopSMF(a),encodeGameLoopSMF(b));
  assert.notDeepEqual(encodeGameLoopSMF(a),encodeGameLoopSMF(c));
  assert.equal(a.generation.provenance,'derived');
  assert.equal(a.generation.selection.seed,20261227);
});

test('game loop: funk carioca preset keeps kick/bass locked, clap and toms present, lead mid-register',()=>{
  const project=generateGameLoop({bars:8,bpm:128,seed:99});
  const drums=project.tracks.find(t=>t.role==='drums')!;
  const bass=project.tracks.find(t=>t.role==='bass')!;
  const lead=project.tracks.find(t=>t.role==='lead')!;
  for(let bar=0;bar<8;bar++){
    const inBar=(notes:typeof drums.notes,pitch?:number)=>notes
      .filter(n=>n.startTick>=bar*1920&&n.startTick<(bar+1)*1920&&(pitch===undefined||n.midi===pitch))
      .map(n=>n.startTick-bar*1920).sort((x,y)=>x-y);
    assert.deepEqual(inBar(drums.notes,36),[0,360,720,960,1320,1680]);
    assert.deepEqual(inBar(bass.notes),inBar(drums.notes,36));
    assert.deepEqual(inBar(drums.notes,39),[480,1440]);
    assert.isAbove(inBar(drums.notes,45).length+inBar(drums.notes,47).length+inBar(drums.notes,50).length,0);
  }
  assert.isTrue(lead.notes.every(n=>n.midi>=60&&n.midi<=72));
  assert.isTrue(bass.notes.every(n=>n.velocity>=90));
});

test('game loop: MIDI export splits drums into separate tracks per piece',()=>{
  const midi=parseSMF(encodeGameLoopSMF(generateGameLoop({bars:8,seed:5})));
  const names=trackNames(midi);
  for(const expected of ['Drums — Kick','Drums — Clap/Snare','Drums — Hats','Drums — Toms/Accents','Bass','Harmony','Lead'])
    assert.include(names,expected);
  const pitchesOf=(name:string)=>[...new Set(midi.tracks[names.indexOf(name)]
    .filter(e=>e.type==='on').map(e=>e.midi))].sort((x,y)=>x!-y!);
  assert.deepEqual(pitchesOf('Drums — Kick'),[36]);
  assert.deepEqual(pitchesOf('Drums — Clap/Snare'),[39]);
  assert.isTrue(pitchesOf('Drums — Hats').every(p=>[42,46].includes(p!)));
  assert.isTrue(pitchesOf('Drums — Toms/Accents').every(p=>[45,47,50].includes(p!)));
  for(const name of names.filter(n=>n.startsWith('Drums —')))
    assert.isTrue(midi.tracks[names.indexOf(name)].filter(e=>e.type==='on').every(e=>e.channel===9));
});

test('game loop: groove parameters are honored and invalid options rejected',()=>{
  const sparse=generateGameLoop({bars:8,seed:3,groove:{drums:{kick:'sparse',snare:'off',hats:'off',accent:'none'}}});
  const drums=sparse.tracks.find(t=>t.role==='drums')!;
  assert.isTrue(drums.notes.every(n=>n.midi===36));
  assert.throws(()=>generateGameLoop({bars:12 as never}));
  assert.throws(()=>generateGameLoop({bpm:500}));
  assert.throws(()=>generateGameLoop({seed:-1}));
  assert.throws(()=>generateGameLoop({tonicPitchClass:12}));
});

test('game loop identity: tonic and groove changes get distinct IDs, stems and MIDI',()=>{
  const base={bars:16,bpm:128,seed:42} as const;
  const tonic0=generateGameLoop({...base,tonicPitchClass:0});
  const tonic5=generateGameLoop({...base,tonicPitchClass:5});
  const groove=generateGameLoop({...base,groove:{drums:{hats:'sixteenths'}}});
  assert.notEqual(tonic0.id,tonic5.id);
  assert.notEqual(tonic0.id,groove.id);
  assert.notEqual(tonic5.id,groove.id);
  assert.include(tonic0.id,'-tonic0-');
  assert.include(tonic5.id,'-tonic5-');
  assert.notDeepEqual(encodeGameLoopSMF(tonic0),encodeGameLoopSMF(tonic5));
  assert.notDeepEqual(encodeGameLoopSMF(tonic0),encodeGameLoopSMF(groove));
  assert.equal(gameLoopFileStem({...base,tonicPitchClass:0}),tonic0.id);
  assert.notEqual(gameLoopFileStem({...base,tonicPitchClass:0}),gameLoopFileStem({...base,tonicPitchClass:5}));
  assert.notEqual(gameLoopFileStem(base),gameLoopFileStem({...base,groove:{bass:{pitches:'root'}}}));
});

test('game loop identity: equivalent spellings normalize to same ID and byte-identical MIDI',()=>{
  const implicit=generateGameLoop({seed:42});
  const explicit=generateGameLoop({bars:16,bpm:128,seed:42,tonicPitchClass:0,
    groove:{lead:{syncopation:'mixed',density:'medium',register:'mid'},
      drums:{accent:'toms',hats:'eighths',snare:'clap',kick:'volt'}}});
  assert.equal(implicit.id,explicit.id);
  assert.deepEqual(implicit,explicit);
  assert.deepEqual(encodeGameLoopSMF(implicit),encodeGameLoopSMF(explicit));
  assert.equal(gameLoopConfigHash({seed:42}),gameLoopConfigHash({bars:16,bpm:128,seed:42,tonicPitchClass:0}));
});

test('game loop identity: default export bytes unchanged from first slice (golden hash)',()=>{
  const midi=encodeGameLoopSMF(generateGameLoop({bars:16,bpm:128,seed:42,tonicPitchClass:0}));
  assert.equal(createHash('sha256').update(midi).digest('hex'),
    '0a28d440d3d7fa6136d66bac0e35e9ba7757a79f9418052c4a2ae1757e791a01');
});

test('game loop CLI: two tonics coexist in one directory, rerun reproduces bytes',()=>{
  const dir=mkdtempSync(join(tmpdir(),'game-loop-cli-'));
  const run=(tonic:number)=>execFileSync(process.execPath,
    ['--import','tsx','scripts/game-loop.mjs',dir,'--bars','8','--bpm','128','--seed','42','--tonic',String(tonic)],
    {cwd:fileURLToPath(new URL('..',import.meta.url)),encoding:'utf8'});
  const out0=JSON.parse(run(0)),out5=JSON.parse(run(5));
  assert.notEqual(out0.id,out5.id);
  assert.notDeepEqual(out0.files,out5.files);
  const files=readdirSync(dir).sort();
  assert.deepEqual(files,[...out0.files,...out5.files].sort());
  const before=Object.fromEntries(files.map(f=>[f,readFileSync(join(dir,f))]));
  assert.notDeepEqual(before[out0.files[0]],before[out5.files[0]]);
  run(0); // identical parameters: same names, byte-identical contents
  for(const f of files)assert.deepEqual(readFileSync(join(dir,f)),before[f]);
});
