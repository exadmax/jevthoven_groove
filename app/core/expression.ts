/** Deterministic musical performance layer. No model call or new random state.
 * Dynamics are a rendering decision, not a claim about model output. */
import type {LaneRole} from './types.js';
const clamp=(n:number,lo:number,hi:number)=>Math.max(lo,Math.min(hi,n));
export function performedVelocity(role:LaneRole,pitch:number,tick:number,barTicks:number,seed:number=0):number {
  const pos=tick%barTicks;
  const beat=pos%480, down=pos===0, onBeat=beat===0, eighth=beat===240;
  // Stable bounded variation. Accent remains tied to the musical grid.
  let hash=Math.imul((seed^Math.imul(tick+1,0x9e3779b1)^Math.imul(pitch+1,0x45d9f3b))>>>0,0x85ebca6b);
  hash^=hash>>>16;
  const jitter=((hash>>>0)%7)-3;
  let v=84;
  if(role==='drums'){
    if(pitch===36)v=down?124:onBeat?114:106;
    else if(pitch===38||pitch===39)v=onBeat?119:79;
    else if(pitch===42)v=down?76:eighth?63:onBeat?68:48;
    else if(pitch===46)v=74;
    else if(pitch===49)v=down?99:74;
    else v=onBeat?94:85;
  }else if(role==='bass')v=down?112:onBeat?101:94;
  else if(role==='lead')v=down?96:onBeat?91:eighth?84:79;
  else v=down?68:onBeat?63:57;
  return clamp(v+jitter,1,127);
}
