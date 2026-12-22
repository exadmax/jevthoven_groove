/** Local OpenAI-compatible decision adapter (Ollama / LM Studio).
 * Each answer is a discrete choice from a finite validated menu.
 * This provider does not infer calibrated probabilities; one-hot scores
 * represent the selected choice only, and confidence is explicitly zero. */
import {createHash} from 'node:crypto';
import type {ChoiceRequest,ChoiceResponse,DecisionProvider,ProviderReceipt} from '../core/types.js';
import {ProviderError} from './provider.js';
import type {AppConfig} from './config.js';
export function loopbackEndpoint(value:string):URL {
  const u=new URL(value);
  if(u.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(u.hostname)||u.username||u.password||u.search||u.hash)
    throw new Error('Local provider endpoint must be an HTTP loopback URL');
  if(u.pathname!=='/v1/chat/completions')throw new Error('Use /v1/chat/completions');
  return u;
}
export class LocalProvider implements DecisionProvider {
  constructor(private cfg:AppConfig){}
  async evaluate(request:ChoiceRequest,signal:AbortSignal):Promise<ProviderReceipt>{
    if(!this.cfg.localModel)throw new ProviderError('Set LOCAL_MUSIC_MODEL to a loaded local model',{retryable:false,code:'local_model_missing'});
    const url=loopbackEndpoint(this.cfg.localEndpoint);
    const messages=[
      {role:'system',content:'You are a video-game music composition selector. Select exactly one listed candidate ID for each question, respecting groove, register, motif continuity, loop boundaries and style. Return only a JSON object mapping every question ID to a listed candidate ID. Never invent IDs or add commentary.'},
      {role:'user',content:JSON.stringify({state:request.state,questions:request.questions})}];
    const body=JSON.stringify({model:this.cfg.localModel,messages,temperature:0.2,stream:false,response_format:{type:'json_object'}});
    if(Buffer.byteLength(body)>this.cfg.maxProviderBodyBytes)throw new ProviderError('Local request exceeds payload limit',{retryable:false,code:'context_limit'});
    const ac=new AbortController(),timer=setTimeout(()=>ac.abort(),this.cfg.providerAttemptTimeoutMs);
    const abort=()=>ac.abort();if(signal.aborted)abort();else signal.addEventListener('abort',abort,{once:true});
    const started=performance.now();
    try {
      const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body,signal:ac.signal,redirect:'error'});
      if(!r.ok)throw new ProviderError('Local model HTTP '+r.status,{status:r.status,retryable:r.status>=500,code:'local_model_http'});
      const reader=r.body?.getReader();if(!reader)throw new Error('Missing response');
      let size=0;const parts:Uint8Array[]=[];
      for(;;){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>this.cfg.maxProviderBodyBytes){ac.abort();throw new Error('Local response exceeds payload limit');}parts.push(value);}
      const text=Buffer.concat(parts).toString('utf8');
      const result=JSON.parse(text), raw=result.choices?.[0]?.message?.content;
      if(typeof raw!=='string')throw new Error('Missing local model JSON');
      const picks=JSON.parse(raw);
      if(!picks||Array.isArray(picks)||typeof picks!=='object'||Object.keys(picks).length!==Object.keys(request.questions).length)throw new Error('Invalid choice object');
      const response:ChoiceResponse={model:'local:'+this.cfg.localModel,answers:{},usage:{input_tokens:0,output_tokens:0}};
      for(const [id,q] of Object.entries(request.questions)){
        const choice=picks[id];
        if(typeof choice!=='string'||!Object.hasOwn(q.criteria,choice))throw new Error('Invalid candidate for '+id);
        response.answers[id]={type:'choice',choice,probabilities:Object.fromEntries(Object.keys(q.criteria).map(k=>[k,k===choice?1:0])),confidence:0};
      }
      for(const [src,dst] of [['prompt_tokens','input_tokens'],['completion_tokens','output_tokens']] as const){
        const n=result.usage?.[src];if(Number.isSafeInteger(n)&&n>=0)response.usage[dst]=n;
      }
      return {response,rawResponseHash:createHash('sha256').update(text).digest('hex'),latencyMs:Math.round(performance.now()-started),httpStatus:r.status};
    }catch(e:any){
      if(e instanceof ProviderError)throw e;
      throw new ProviderError(ac.signal.aborted?'Local model timeout/cancelled':'Local model rejected: '+String(e?.message||e),{retryable:false,code:'local_model_error'});
    }finally{clearTimeout(timer);signal.removeEventListener('abort',abort);}
  }
}
