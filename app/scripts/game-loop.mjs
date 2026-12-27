/** Generate a procedural original game loop (MIDI + project JSON) offline.
 * Usage: node --import tsx scripts/game-loop.mjs <out-dir> [--bars 8|16|32] [--bpm N] [--seed N] [--tonic 0-11]
 * No provider call, no samples, no API credits. */
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import assert from 'node:assert/strict';
const {generateGameLoop,encodeGameLoopSMF,gameLoopDurationSeconds,gameLoopFileStem}=await import('../core/game-loop.ts');
const {parseSMF}=await import('../core/midi.ts');

const args=process.argv.slice(2);
const out=args[0];
assert.ok(out&&!out.startsWith('--'),'Usage: game-loop.mjs <out-dir> [--bars 8|16|32] [--bpm N] [--seed N] [--tonic 0-11]');
const opt=(name,fallback)=>{const i=args.indexOf(name);return i>=0?Number(args[i+1]):fallback;};
const bars=opt('--bars',16),bpm=opt('--bpm',128),seed=opt('--seed',1),tonicPitchClass=opt('--tonic',0);
const project=generateGameLoop({bars,bpm,seed,tonicPitchClass});
const midi=encodeGameLoopSMF(project);
const parsed=parseSMF(midi);
const end=bars*1920;
assert.ok(parsed.tracks.every(t=>t.at(-1).tick===end),'exact loop end');
mkdirSync(out,{recursive:true});
const stem=gameLoopFileStem({bars,bpm,seed,tonicPitchClass});
writeFileSync(join(out,stem+'.mid'),midi);
writeFileSync(join(out,stem+'.json'),JSON.stringify(project,null,2));
console.log(JSON.stringify({
  passed:true,id:project.id,bars,bpm,seed,tonicPitchClass,
  durationSeconds:gameLoopDurationSeconds(bars,bpm),
  loopMarkers:[0,end],
  tracks:project.tracks.map(t=>({role:t.role,notes:t.notes.length})),
  midiTracks:parsed.tracks.length,
  files:[stem+'.mid',stem+'.json'],
},null,2));
