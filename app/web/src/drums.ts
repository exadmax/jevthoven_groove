/** Original synthesized arcade percussion — no recordings/assets or network.
 * A distinct waveform per GM drum, including low electronic bass drum. */
export function drumSample(midi:number,rate=22050):Float32Array {
  const kick=midi===36,clap=midi===39,snare=midi===38||midi===37;
  const cymbal=[42,46,49].includes(midi);
  const seconds=kick?.27:midi===49?.28:midi===46?.16:midi===42?.07:.15;
  const out=new Float32Array(Math.ceil(rate*seconds));
  let phase=0,seed=(midi+1)*9349,prev=0;
  const tom:Record<number,number>={45:78,47:108,50:150};
  for(let i=0;i<out.length;i++){
    const t=i/rate;
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    const n=seed/4294967296*2-1,hp=n-prev;prev=n;
    const f=kick?46+128*Math.exp(-t*42):tom[midi]??185;
    phase+=2*Math.PI*f/rate;
    const burst=(x:number)=>Math.exp(-Math.pow((t-x)/.005,2));
    let x=kick?Math.tanh(2*Math.sin(phase)*Math.exp(-t*10))*.80+.08*hp*Math.exp(-t*140)
      :clap?.36*hp*(burst(.007)+burst(.02)+burst(.032)+.32*Math.exp(-t*24))
      :snare?.32*hp*Math.exp(-t*35)+.25*Math.sin(phase)*Math.exp(-t*27)
      :cymbal?.21*hp*Math.exp(-t*(midi===42?75:20))
      :.67*Math.sin(phase)*Math.exp(-t*27)+.1*Math.sin(2*phase)*Math.exp(-t*48);
    x*=Math.min(1,i/10,(out.length-1-i)/16);
    out[i]=Math.max(-1,Math.min(1,x));
  }
  return out;
}
