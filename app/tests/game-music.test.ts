import {test,assert} from 'vitest';
import {readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {createServer} from 'node:http';
import {performedVelocity} from '../core/expression.js';
import {barCandidatesFor} from '../core/barpatterns.js';
import {encodeSMF,parseSMF} from '../core/midi.js';
import {applyEvent} from '../core/score.js';
import {LocalProvider,loopbackEndpoint} from '../server/local-provider.js';
import {loadConfig} from '../server/config.js';
import {validateChoiceResponse} from '../core/validate.js';
import {drumSample} from '../web/src/drums.js';
import type {ChoiceRequest,ProjectFile} from '../core/types.js';
const base=JSON.parse(readFileSync(fileURLToPath(new URL('../fixtures/hand-authored-project.json',import.meta.url)),'utf8')) as ProjectFile;
const grooveArgs={span:1920,slot:{startTick:0,endTick:1920,rootPitchClass:0,quality:'minor' as const},vocab:'minor',tonic:0,lastPitch:null,prevVoicing:null,holdNoteIds:[],motif:null,seed:91};
test('dynamics: kick and hats independently accented at same time, stable velocities',()=>{
  assert.isAbove(performedVelocity('drums',36,0,1920),performedVelocity('drums',42,0,1920)+30);
  assert.isAbove(performedVelocity('bass',36,0,1920),performedVelocity('harmony',60,0,1920)+25);
  assert.equal(performedVelocity('drums',39,480,1920,11),performedVelocity('drums',39,480,1920,11));
  const r=applyEvent([],0,{id:'drum',kind:'note',pitches:[36,42],stepTicks:120,gateTicks:60},'d',{velocityByPitch:p=>performedVelocity('drums',p,0,1920)});
  assert.notEqual(r.notes[0].velocity,r.notes[1].velocity);
});
test('Volt grammar: recurring kick, clap, toms and aligned bass onsets',()=>{
  const c=barCandidatesFor({...grooveArgs,role:'drums',groove:{kick:'volt',snare:'clap',hats:'eighths',accent:'toms'}});
  const positions=(events:typeof c[number]['events'],pitch?:number)=>{let t=0;const res:number[]=[];for(const e of events){if(e.kind==='note'&&(pitch===undefined||e.pitches.includes(pitch)))res.push(t);t+=e.durationTicks;}assert.equal(t,1920);return res;};
  for(const b of c){assert.deepEqual(positions(b.events,36),[0,360,720,960,1320,1680]);assert.deepEqual(positions(b.events,39),[480,1440]);assert.isAbove(positions(b.events,45).length,0);}
  const bass=barCandidatesFor({...grooveArgs,role:'bass',groove:{rhythm:'volt',pitches:'root_fifth'}});
  assert.deepEqual(positions(bass[0].events),positions(c[0].events,36));
});
test('silent drum lanes stay silent; mid-register stays bounded',()=>{
  const c=barCandidatesFor({...grooveArgs,role:'drums',groove:{kick:'off',snare:'off',hats:'off',accent:'none'}});
  assert.isTrue(c.every(b=>b.events.every(e=>e.kind==='rest')));
  const lead=barCandidatesFor({...grooveArgs,role:'lead',lastPitch:84,groove:{register:'mid',density:'medium'}});
  assert.isTrue(lead.every(b=>b.events.every(e=>e.pitches.every(p=>p>=60&&p<=72))));
});
test('MIDI loop export: both explicit markers, exact end, no off outside',()=>{
  const m=parseSMF(encodeSMF(base,{loopMarkers:true}));const markers=m.tracks[0].filter(e=>e.metaType===6);
  assert.deepEqual(markers.map(e=>[e.tick,Buffer.from(e.data!).toString()]),[[0,'loopStart'],[7680,'loopEnd']]);
  assert.isTrue(m.tracks.every(t=>t.at(-1)?.tick===7680));
});
test('original synthesized percussion distinct, deterministic and bounded',()=>{
  const kick=drumSample(36),hat=drumSample(42);
  assert.isAbove(kick.length,hat.length*2);assert.deepEqual(kick,drumSample(36));
  assert.equal(kick[0],0);assert.equal(kick.at(-1),0);
  assert.isTrue([...kick,...hat].every(n=>Number.isFinite(n)&&Math.abs(n)<=1));
});
test('local provider denies nonloopback/redirect URLs, validates mocked local choices',async()=>{
  assert.throws(()=>loopbackEndpoint('https://api.typesafe.ai/v1/chat/completions'));
  assert.throws(()=>loopbackEndpoint('http://localhost:1234/elsewhere'));
  let bad=false;
  const srv=createServer((req,res)=>{
    assert.equal(req.url,'/v1/chat/completions');
    res.setHeader('Content-Type','application/json');
    res.end(JSON.stringify({choices:[{message:{content:JSON.stringify({next:bad?'invented':'B'})}}],usage:{prompt_tokens:20,completion_tokens:4}}));
  });
  await new Promise<void>(r=>srv.listen(0,'127.0.0.1',r));
  try{
    const addr=srv.address() as {port:number};
    const p=new LocalProvider({...loadConfig(),localModel:'test-model',localEndpoint:'http://127.0.0.1:'+addr.port+'/v1/chat/completions'});
    const req:ChoiceRequest={model:'local',state:{},questions:{next:{type:'choice',instructions:'Pick one',criteria:{A:'one',B:'two'}}}};
    const receipt=await p.evaluate(req,new AbortController().signal);
    assert.equal(receipt.response.model,'local:test-model');assert.equal(validateChoiceResponse(receipt.response,req).choice,'B');
    assert.equal(receipt.response.answers.next.confidence,0);
    bad=true;await p.evaluate(req,new AbortController().signal).then(()=>assert.fail('invalid choice accepted'),()=>{});
  }finally{await new Promise<void>(r=>srv.close(()=>r()));}
});
