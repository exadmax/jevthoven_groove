#!/usr/bin/env python3
"""Convert loop-marked SMF to candidate Mega Drive VGM using local midi2vgm.
No downloading, no cloud, no original music samples. Optional SGDK xgmtool.
Source tool: https://github.com/akiyan/midi2vgm (MIT).
"""
import argparse, hashlib, math, random, shutil, struct, subprocess, sys, tempfile, wave
from pathlib import Path

def vlq(data, pos):
    n=0
    for _ in range(4):
        b=data[pos];pos+=1;n=(n<<7)|(b&127)
        if not b&128:return n,pos
    raise ValueError("invalid VLQ")

def loop_samples(midi):
    data=Path(midi).read_bytes()
    if data[:4]!=b'MThd' or data[14:18]!=b'MTrk':raise ValueError("expected standard MIDI with conductor")
    _,tracks,ppq=struct.unpack_from('>HHH',data,8)
    if not 0<ppq<0x8000:raise ValueError("PPQ required")
    pos=22;end=pos+struct.unpack_from('>I',data,18)[0];tick=0;tempo=None;markers={}
    while pos<end:
        d,pos=vlq(data,pos);tick+=d
        if data[pos]!=255:raise ValueError("conductor contains non-meta event")
        kind=data[pos+1];pos+=2;n,pos=vlq(data,pos);body=data[pos:pos+n];pos+=n
        if kind==81:
            if tick!=0 or tempo is not None:raise ValueError("only constant tempo loop supported")
            tempo=int.from_bytes(body,'big')
        elif kind==6:markers[body.decode('utf-8')]=tick
        elif kind==47:break
    if markers.get('loopStart',0)!=0 or markers.get('loopEnd',tick)!=tick or not tempo or not tick:raise ValueError("expected full-piece loop")
    return round(tick*tempo*44100/(ppq*1_000_000))

def pad_vgm(path, samples):
    p=bytearray(Path(path).read_bytes())
    if p[:4]!=b'Vgm ':raise ValueError("converter did not produce VGM")
    old=struct.unpack_from('<I',p,0x18)[0];gd3=struct.unpack_from('<I',p,0x14)[0]+0x14
    if struct.unpack_from('<I',p,0x1c)[0]==0:raise ValueError("converter did not emit loop")
    if p[gd3-1]!=0x66 or p[gd3:gd3+4]!=b'Gd3 ':raise ValueError("unsupported VGM footer layout")
    if old>samples:
        # midi2vgm's PSG percussion can emit a final noise mute a few ms
        # after the grid. Only adjust an explicit final wait followed
        # solely by PSG noise volume=15 (mute), never a note-on or pitch
        # command. Every earlier register write stays at its original time.
        excess=old-samples
        if excess>441 or p[gd3-6]!=0x61 or p[gd3-3:gd3]!=b'\x50\xff\x66':
            raise ValueError(f"VGM extends {excess} samples past the loop, shorten final notes before export")
        wait=struct.unpack_from('<H',p,gd3-5)[0]
        if wait<excess:raise ValueError("no safe final wait to trim")
        struct.pack_into('<H',p,gd3-5,wait-excess);old=samples
    n=samples-old;waits=bytearray()
    while n:
        step=min(n,65535);waits.extend(b'\x61'+struct.pack('<H',step));n-=step
    p[gd3-1:gd3-1]=waits
    for off,val in [(4,len(p)-4),(0x14,gd3+len(waits)-0x14),(0x18,samples),(0x20,samples)]:
        struct.pack_into('<I',p,off,val)
    Path(path).write_bytes(p)

# The tested MIT converter is patched only in a disposable copy. Keep the
# source checkout unchanged and do not guess at unfamiliar upstream versions.
MIDI2VGM_BLOB = '179577ca7e19aec66ef8f4022487eccce3d8ba93'
def prepare_pcm_converter(source, folder):
    source=Path(source).resolve()
    blob=source.read_bytes()
    digest=hashlib.sha1(b'blob '+str(len(blob)).encode()+b'\0'+blob).hexdigest()
    if digest!=MIDI2VGM_BLOB:raise ValueError('Unsupported midi2vgm version for PCM: use the documented source blob')
    data=blob.decode('utf-8')
    begin=data.index('        if len(u) <= PCM_VOICES:')
    end=data.index('        # ("d", preset,',begin)
    data=data[:begin]+'        units = [u]  # one composite PCM start per NTSC frame\n'+data[end:]
    old='drum_groups.setdefault(int(round(sec * SR)), []).append((note, vel))'
    assert data.count(old)==1
    data=data.replace(old,'drum_groups.setdefault(int(round(sec * 60)) * (SR // 60), []).append((note, vel))')
    old='''            samp = int(round(sec * SR))
            if samp not in emitted_drum_groups:
                emitted_drum_groups.add(samp)
                go = pcm_drum_play(samp)
                if go is not None:
                    emit(sec, go)'''
    assert data.count(old)==1
    data=data.replace(old,'''            samp = int(round(sec * 60)) * (SR // 60)
            if samp not in emitted_drum_groups:
                emitted_drum_groups.add(samp)
                go = pcm_drum_play(samp)
                if go is not None:
                    emit(samp / SR, go)''')
    target=Path(folder)/'genvgm.py';target.write_text(data,encoding='utf-8')
    shutil.copyfile(source.with_name('psg_voice.py'),Path(folder)/'psg_voice.py')
    for license in (source.with_name('LICENSE'),source.parent.parent/'LICENSE'):
        if license.is_file():
            shutil.copyfile(license,Path(folder)/'LICENSE');break
    return target

def verify_xgm1(path, samples):
    """Validate uncompressed XGM 1.01 command stream and loop at exactly
    the grid end, using SGDK bin/xgm.txt. This is not a console test."""
    p=Path(path).read_bytes()
    if p[:4]!=b'XGM ' or len(p)<0x108:raise ValueError('Not an XGM1 file')
    size=struct.unpack_from('<H',p,0x100)[0]*256
    fps=50 if p[0x103]&1 else 60
    start=0x108+size
    if start>len(p):raise ValueError('Invalid XGM sample table length')
    length=struct.unpack_from('<I',p,start-4)[0]
    if start+length>len(p):raise ValueError('Truncated XGM music')
    data=p[start:start+length];pos=frames=pcm_starts=0
    starts_at=set();loops=[];boundaries=set()
    while pos<len(data):
        boundaries.add(pos);op=data[pos]
        if op==0:frames+=1;n=1
        elif op==0x7e:
            if pos+4>len(data):raise ValueError('Truncated XGM loop')
            loops.append((frames,int.from_bytes(data[pos+1:pos+4],'little')));n=4
        elif op==0x7f:n=1
        elif op>>4 in (1,4):n=2+(op&15)
        elif op>>4 in (2,3):n=1+2*((op&15)+1)
        elif op>>4==5:
            if frames in starts_at:raise ValueError('More than one PCM start in a video frame')
            if pos+2>len(data):raise ValueError('Truncated PCM command')
            sid=data[pos+1]
            if sid>63:raise ValueError('PCM ID outside XGM1 table')
            if sid and struct.unpack_from('<H',p,4+(sid-1)*4)[0]==65535:raise ValueError('PCM ID refers to empty sample')
            pcm_starts+=1;starts_at.add(frames);n=2
        else:raise ValueError(f'Unknown XGM command {op:#x}')
        pos+=n
    if pos!=len(data):raise ValueError('Truncated XGM command')
    expected=round(samples*fps/44100)
    if frames!=expected or loops!=[(expected,0)] or 0 not in boundaries:
        raise ValueError(f'XGM loop mismatch: {frames=} {expected=} {loops=}')
    return {'frames':frames,'fps':fps,'loop_command':loops[0],'pcm_starts':pcm_starts}

def create_drumkit(folder):
    rate=22050
    for n in [36,37,38,39,42,45,46,47,49,50]:
        rng=random.Random(n+313);duration=.27 if n==36 else .075 if n==42 else .20 if n in (46,49) else .15
        count=round(rate*duration);x=[];phase=last=0.
        for i in range(count):
            t=i/rate;noise=rng.uniform(-1,1);hp=noise-last;last=noise
            freq=46+125*math.exp(-t*42) if n==36 else {45:78,47:108,50:150}.get(n,185)
            phase+=2*math.pi*freq/rate
            if n==36:v=.8*math.tanh(2*math.sin(phase)*math.exp(-t*10))+.08*hp*math.exp(-t*140)
            elif n==39:v=.30*hp*(sum(math.exp(-((t-o)/.005)**2) for o in (.007,.02,.032))+.32*math.exp(-t*24))
            elif n in (37,38):v=.31*hp*math.exp(-t*34)+.25*math.sin(phase)*math.exp(-t*27)
            elif n in (42,46,49):v=.21*hp*math.exp(-t*(75 if n==42 else 20))
            else:v=.67*math.sin(phase)*math.exp(-t*27)+.1*math.sin(2*phase)*math.exp(-t*48)
            v*=min(1,i/10,(count-1-i)/16);x.append(round(max(-1,min(1,v))*32767))
        with wave.open(str(Path(folder)/f'{n}.wav'),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(struct.pack('<'+'h'*len(x),*x))
def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('midi',type=Path);a.add_argument('vgm',type=Path)
    a.add_argument('--converter',required=True,type=Path,help='local scripts/genvgm.py from midi2vgm')
    a.add_argument('--percussion',choices=['pcm','psg'],default='psg')
    a.add_argument('--xgmtool',type=Path,help='optional local SGDK xgmtool executable')
    args=a.parse_args();samples=loop_samples(args.midi)
    if args.midi.resolve()==args.vgm.resolve() or args.vgm.exists():raise ValueError("choose a new output VGM path")
    args.vgm.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        if args.percussion=='pcm':
            create_drumkit(tmp);opts=['--drum-samples='+tmp,'--drum-vel-levels=3'];converter=prepare_pcm_converter(args.converter,tmp)
        else:opts=['--psg-drums'];converter=args.converter.resolve()
        dest=Path(tmp)/'candidate.vgm'
        subprocess.run([sys.executable,str(converter),str(args.midi.resolve()),str(dest),'--atten=6',*opts],check=True)
        pad_vgm(dest,samples);args.vgm.write_bytes(dest.read_bytes())
    print(f'{args.vgm}: loop {samples/44100:.6f} s, {samples} samples, candidate only')
    if args.xgmtool:
        out=args.vgm.with_suffix('.xgm')
        if out.exists():raise ValueError('XGM output exists')
        result=subprocess.run([str(args.xgmtool.resolve()),str(args.vgm.resolve()),str(out.resolve())],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        print(result.stdout)
        if 'more than 1 PCM command' in result.stdout:raise ValueError('SGDK reported removed PCM starts; do not integrate output')
        if not out.is_file() or not out.stat().st_size:raise ValueError('No XGM produced')
        info=verify_xgm1(out,samples)
        print(f'{out}: validated XGM1 stream {info}; still requires ROM playback test')
if __name__=='__main__':main()
