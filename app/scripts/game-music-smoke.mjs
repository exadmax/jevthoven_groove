import {mkdtempSync,writeFileSync,mkdirSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import assert from 'node:assert/strict';
process.env.JEV_PROVIDER='fixture';
process.env.TYPESAFE_API_KEY='';
process.env.DATA_DIR=mkdtempSync(join(tmpdir(),'game-music-'));
const {createServer}=await import('../server/index.ts');
const {parseSMF}=await import('../core/midi.ts');
const {app}=createServer({port:0,host:'127.0.0.1',dataDir:process.env.DATA_DIR});
const server=app.listen(0,'127.0.0.1');
await new Promise(r=>server.on('listening',r));
try{
  const base='http://127.0.0.1:'+server.address().port;
  const get=async p=>{const r=await fetch(base+p);assert.equal(r.status,200);return r.json();};
  assert.equal((await get('/api/health')).providerMode,'fixture');
  const response=await fetch(base+'/api/compose',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({prompt:'16 bars, 128 BPM, 4/4, minor, funk carioca 90s, Miami bass, video game instrumental loop, warm mid register, heavy bass, dry clap',commandId:'game-music-fixture'})});
  assert.equal(response.status,202);const ids=await response.json();
  let job;
  for(let i=0;i<240;i++){job=await get('/api/jobs/'+ids.jobId);if(['completed','failed','cancelled'].includes(job.status))break;await new Promise(r=>setTimeout(r,250));}
  assert.equal(job.status,'completed',job.errorMessage);
  const project=(await get('/api/projects/'+ids.projectId)).project;
  assert.equal(project.generation.provenance,'fixture');
  assert.equal(project.lengthBars,16);assert.equal(project.tempoBpm,128);
  const drum=project.tracks.find(t=>t.role==='drums');const lead=project.tracks.find(t=>t.role==='lead');
  assert.ok(drum&&lead);assert.ok(new Set(drum.notes.map(n=>n.velocity)).size>5);
  assert.ok(drum.notes.some(n=>[45,47,50].includes(n.midi)));assert.ok(drum.notes.some(n=>n.midi===39));
  assert.ok(lead.notes.every(n=>n.midi>=60&&n.midi<=72));
  const midi=Buffer.from(await (await fetch(base+'/api/projects/'+ids.projectId+'/export?format=midi')).arrayBuffer());
  const parsed=parseSMF(midi);const marks=parsed.tracks[0].filter(e=>e.metaType===6);
  assert.deepEqual(marks.map(m=>[m.tick,Buffer.from(m.data).toString()]),[[0,'loopStart'],[30720,'loopEnd']]);
  assert.ok(parsed.tracks.every(t=>t.at(-1).tick===30720));
  const out=process.argv[2];
  if(out){mkdirSync(out,{recursive:true});writeFileSync(join(out,'fixture.mid'),midi);writeFileSync(join(out,'fixture.json'),JSON.stringify(project,null,2));}
  console.log(JSON.stringify({passed:true,bars:project.lengthBars,bpm:project.tempoBpm,provenance:project.generation.provenance,tracks:project.tracks.map(t=>({role:t.role,notes:t.notes.length,velocityValues:new Set(t.notes.map(n=>n.velocity)).size,minPitch:Math.min(...t.notes.map(n=>n.midi)),maxPitch:Math.max(...t.notes.map(n=>n.midi))})),loopMarkers:[0,30720]},null,2));
}finally{server.close();}
