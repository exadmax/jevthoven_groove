#!/usr/bin/env python3
"""Convert loop-marked SMF to candidate Mega Drive VGM using local midi2vgm.
No downloading, no cloud, no original music samples. Optional SGDK xgmtool.
Source tool: https://github.com/akiyan/midi2vgm (MIT).
"""
import argparse, hashlib, math, os, random, shutil, struct, subprocess, sys, tempfile, wave
from pathlib import Path

def _vlq(data, pos, end, what):
    """Strict canonical SMF variable-length quantity, bounded by `end`."""
    value=0
    for i in range(4):
        if pos>=end:raise ValueError(f"truncated VLQ ({what})")
        byte=data[pos];pos+=1
        if i==0 and byte==0x80:raise ValueError(f"non-canonical VLQ ({what})")
        value=(value<<7)|(byte&127)
        if not byte&128:return value,pos
    raise ValueError(f"invalid VLQ over 4 bytes ({what})")

def _track_events(data, pos, end, index):
    """Parse one MTrk body strictly; return (events, eot_tick).

    Events are (tick, kind, payload): meta payload is (type, body),
    channel payload is (status, data bytes), sysex payload is the body.
    Bounds, running status, data-byte ranges and a single terminal
    End-of-Track are all enforced; nothing is defaulted or skipped."""
    events=[];tick=0;running=None;eot_tick=None
    while pos<end:
        if eot_tick is not None:
            raise ValueError(f"track {index}: events after End-of-Track")
        delta,pos=_vlq(data,pos,end,f"track {index} delta time")
        tick+=delta
        if pos>=end:raise ValueError(f"track {index}: truncated event at tick {tick}")
        status=data[pos]
        if status==0xFF:
            running=None
            if pos+1>=end:raise ValueError(f"track {index}: truncated meta event")
            kind=data[pos+1];pos+=2
            length,pos=_vlq(data,pos,end,f"track {index} meta length")
            if pos+length>end:
                raise ValueError(f"track {index}: truncated meta event body (type {kind:#x})")
            body=data[pos:pos+length];pos+=length
            if kind==0x2F:
                if length!=0:raise ValueError(f"track {index}: End-of-Track with non-empty body")
                eot_tick=tick
            events.append((tick,'meta',(kind,body)))
        elif status in (0xF0,0xF7):
            running=None;pos+=1
            length,pos=_vlq(data,pos,end,f"track {index} sysex length")
            if pos+length>end:raise ValueError(f"track {index}: truncated sysex body")
            events.append((tick,'sysex',data[pos:pos+length]));pos+=length
        elif status>=0xF0:
            raise ValueError(f"track {index}: invalid status byte {status:#x} in SMF")
        else:
            if status>=0x80:
                running=status;pos+=1
            elif running is None:
                raise ValueError(f"track {index}: data byte without running status")
            else:
                status=running
            count=1 if status&0xF0 in (0xC0,0xD0) else 2
            if pos+count>end:raise ValueError(f"track {index}: truncated channel event")
            payload=data[pos:pos+count]
            if any(byte>=0x80 for byte in payload):
                raise ValueError(f"track {index}: channel data byte out of range")
            pos+=count
            events.append((tick,'channel',(status,payload)))
    if pos!=end:raise ValueError(f"track {index}: event overruns track chunk")
    if eot_tick is None:raise ValueError(f"track {index}: missing End-of-Track")
    return events,eot_tick

def loop_samples(midi):
    """Validate a loop-marked SMF strictly and return its loop length in
    44.1 kHz samples. The conductor must carry exactly one constant tempo
    at tick 0, one loopStart marker at tick 0 and one loopEnd marker at
    the final tick; every track must end (End-of-Track) exactly there.
    Missing, duplicated or misplaced markers, invalid or changed tempo,
    truncated/invalid chunks, VLQs and events, and inconsistent
    End-of-Track are rejected with explicit messages instead of being
    defaulted. SMF written by this project's own exporter satisfies
    every check."""
    data=Path(midi).read_bytes()
    if len(data)<14 or data[:4]!=b'MThd':
        raise ValueError("invalid SMF header: missing MThd")
    header_length=struct.unpack_from('>I',data,4)[0]
    if header_length<6 or 8+header_length>len(data):
        raise ValueError("invalid SMF header: truncated header chunk")
    fmt,track_count,ppq=struct.unpack_from('>HHH',data,8)
    if fmt!=1:raise ValueError(f"expected SMF format 1 with conductor, got format {fmt}")
    if track_count<2:raise ValueError("expected conductor plus at least one music track")
    if not 0<ppq<0x8000:raise ValueError("PPQ division required (SMPTE not supported)")
    pos=8+header_length
    tracks=[]
    for index in range(track_count):
        if pos+8>len(data) or data[pos:pos+4]!=b'MTrk':
            raise ValueError(f"invalid SMF: track {index} chunk header missing or truncated")
        length=struct.unpack_from('>I',data,pos+4)[0]
        start=pos+8;stop=start+length
        if stop>len(data):
            raise ValueError(f"track {index}: chunk length {length} exceeds file (truncated track)")
        tracks.append(_track_events(data,start,stop,index))
        pos=stop
    if pos!=len(data):
        raise ValueError("invalid SMF: trailing bytes after last track")
    conductor,loop_end=tracks[0]
    tempo=None;markers={}
    for tick,kind,payload in conductor:
        if kind!='meta':
            raise ValueError("conductor contains non-meta event")
        meta_type,body=payload
        if meta_type==0x51:
            if tempo is not None:
                raise ValueError("tempo changed or duplicated: only one constant tempo supported")
            if tick!=0:raise ValueError("tempo must be at tick 0 for a constant-tempo loop")
            if len(body)!=3:raise ValueError("invalid tempo: body must be exactly 3 bytes")
            tempo=int.from_bytes(body,'big')
            if tempo<=0:raise ValueError("invalid tempo: microseconds per quarter must be positive")
        elif meta_type==0x06:
            try:name=body.decode('utf-8')
            except UnicodeDecodeError:raise ValueError("invalid marker: not valid UTF-8")
            if name in ('loopStart','loopEnd'):
                if name in markers:raise ValueError(f"duplicate {name} marker")
                markers[name]=tick
    if tempo is None:raise ValueError("missing tempo in conductor")
    if 'loopStart' not in markers:raise ValueError("missing loopStart marker")
    if 'loopEnd' not in markers:raise ValueError("missing loopEnd marker")
    if markers['loopStart']!=0:
        raise ValueError(f"loopStart marker must be at tick 0, got {markers['loopStart']}")
    if loop_end<=0:raise ValueError("loop end tick must be positive")
    if markers['loopEnd']!=loop_end:
        raise ValueError(f"loopEnd marker at tick {markers['loopEnd']} does not match conductor End-of-Track at {loop_end}")
    for index,(events,eot_tick) in enumerate(tracks):
        if eot_tick!=loop_end:
            raise ValueError(f"track {index}: End-of-Track at tick {eot_tick}, expected loop end {loop_end}")
        for tick,kind,payload in events:
            if kind!='meta' or index==0:continue
            if payload[0]==0x51:
                raise ValueError(f"track {index}: tempo event outside conductor (tempo change not supported)")
            if payload[0]==0x06:
                try:name=payload[1].decode('utf-8')
                except UnicodeDecodeError:raise ValueError(f"track {index}: invalid marker: not valid UTF-8")
                if name in ('loopStart','loopEnd'):
                    raise ValueError(f"track {index}: {name} marker outside conductor "
                                     "(exactly one loopStart/loopEnd pair, in the conductor)")
    samples=round(loop_end*tempo*44100/(ppq*1_000_000))
    if samples<=0:
        raise ValueError(f"loop too short: {loop_end} ticks at PPQ {ppq} and tempo {tempo} us "
                         "rounds to zero samples at 44.1 kHz")
    return samples

def pad_vgm(path, samples):
    """Pad/trim a converter VGM to exactly `samples` loop samples.

    Everything is validated before anything is written, and the result
    replaces the file atomically, so an invalid input stays byte-for-byte
    identical: header size/ident/version, EOF offset ending the file,
    data offset, GD3 offset with a complete footer ending the file, a
    full-piece loop point at the data-stream start, total samples equal
    to loop samples, and the end command immediately before the GD3
    footer. Padding inserts explicit waits before the end command; the
    only trim allowed is the verified final PSG noise-mute tail of at
    most 441 samples. The GD3 footer bytes are preserved exactly."""
    if not isinstance(samples,int) or isinstance(samples,bool) or not 1<=samples<=0xFFFFFFFF:
        raise ValueError("loop samples must be an unsigned 32-bit positive integer")
    original=Path(path).read_bytes()
    p=bytearray(original)
    if len(p)<0x40 or p[:4]!=b'Vgm ':
        raise ValueError("converter did not produce VGM (truncated or bad header)")
    u32=lambda off:struct.unpack_from('<I',p,off)[0]
    version=u32(0x08)
    if not 0x150<=version<=0x171 or (version&0xFF)>0x99 or (version&0x0F)>9:
        raise ValueError(f"unsupported VGM version {version:#x}")
    if 4+u32(0x04)!=len(p):
        raise ValueError("VGM EOF offset does not end the file")
    data_offset=u32(0x34)
    data_start=0x40 if data_offset==0 else 0x34+data_offset
    if not 0x40<=data_start<len(p):
        raise ValueError("VGM data offset outside file")
    gd3_offset=u32(0x14)
    if gd3_offset==0:raise ValueError("converter did not emit GD3 footer")
    gd3=0x14+gd3_offset
    if not data_start<gd3 or gd3+12>len(p) or p[gd3:gd3+4]!=b'Gd3 ':
        raise ValueError("unsupported VGM footer layout")
    if gd3+12+u32(gd3+8)!=len(p):
        raise ValueError("GD3 footer length does not end the file")
    if p[gd3-1]!=0x66:
        raise ValueError("VGM end command missing before GD3 footer")
    loop_offset=u32(0x1c)
    if loop_offset==0:raise ValueError("converter did not emit loop")
    if 0x1c+loop_offset!=data_start:
        raise ValueError("VGM loop point is not the full-piece data-stream start")
    old=u32(0x18);loop_samples=u32(0x20)
    if old==0 or loop_samples!=old:
        raise ValueError("VGM total samples must equal positive loop samples")
    if old>samples:
        # midi2vgm's PSG percussion can emit a final noise mute a few ms
        # after the grid. Only adjust an explicit final wait followed
        # solely by PSG noise volume=15 (mute), never a note-on or pitch
        # command. Every earlier register write stays at its original time.
        excess=old-samples
        if excess>441 or gd3-6<data_start or p[gd3-6]!=0x61 or p[gd3-3:gd3]!=b'\x50\xff\x66':
            raise ValueError(f"VGM extends {excess} samples past the loop, shorten final notes before export")
        wait=struct.unpack_from('<H',p,gd3-5)[0]
        if wait<excess:raise ValueError("no safe final wait to trim")
        struct.pack_into('<H',p,gd3-5,wait-excess);old=samples
    n=samples-old;waits=bytearray()
    while n:
        step=min(n,65535);waits.extend(b'\x61'+struct.pack('<H',step));n-=step
    p[gd3-1:gd3-1]=waits
    if len(p)-4>0xFFFFFFFF:raise ValueError("padded VGM exceeds 32-bit EOF offset")
    for off,val in [(4,len(p)-4),(0x14,gd3+len(waits)-0x14),(0x18,samples),(0x20,samples)]:
        struct.pack_into('<I',p,off,val)
    fd,tmp=tempfile.mkstemp(dir=str(Path(path).parent),suffix='.vgm.tmp')
    try:
        with os.fdopen(fd,'wb') as f:f.write(p)
        os.replace(tmp,path)
    except BaseException:
        try:os.unlink(tmp)
        except OSError:pass
        raise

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
    """Validate uncompressed XGM 1.01 (SGDK bin/xgm.txt) and a terminal
    loop at exactly the grid end. This is not a console test.

    Strictly checks: ident and version 0x01; flags (PAL bit, GD3 bit,
    multi-track rejected as unsupported here, reserved bits zero);
    sample table entries (empty sentinel address $FFFF with size $0000
    or $0001 -- the spec text says $0001 but the real SGDK XGMTool emits
    $0000; neither is referenceable -- or offset+size inside the SLEN
    sample block, in 256-byte units);
    sample/music block bounds; optional GD3 block present exactly when
    flagged and ending the file; command bounds; no premature END
    ($7F); exactly one loop command ($7E) as the final command, back to
    offset 0 after exactly the expected frames; at most one PCM start
    per frame, with sample id 0 treated as channel stop, not a start."""
    p=Path(path).read_bytes()
    if len(p)<0x104 or p[:4]!=b'XGM ':raise ValueError('Not an XGM1 file')
    if not isinstance(samples,int) or samples<=0:
        raise ValueError('Expected loop length must be a positive sample count')
    slen_units=struct.unpack_from('<H',p,0x100)[0]
    version=p[0x102];flags=p[0x103]
    if version!=0x01:raise ValueError(f'Unsupported XGM version {version:#x}, expected 0x01')
    if flags&0xF8:raise ValueError(f'XGM reserved flag bits set: {flags:#x}')
    if flags&0x04:raise ValueError('Multi-track XGM not supported by this verifier')
    fps=50 if flags&1 else 60
    has_gd3=bool(flags&0x02)
    entries=[]
    for sid in range(1,64):
        offset,size=struct.unpack_from('<HH',p,4+(sid-1)*4)
        if offset==0xFFFF:
            if size not in (0,1):
                raise ValueError(f'Sample {sid}: empty entry must have size $0000 or $0001, got {size}')
            entries.append(None)
        elif size==0 or offset+size>slen_units:
            raise ValueError(f'Sample {sid}: offset {offset} + size {size} outside '
                             f'sample block of {slen_units} units')
        else:
            entries.append((offset,size))
    sample_bytes=slen_units*256
    mlen_at=0x104+sample_bytes
    if mlen_at+4>len(p):raise ValueError('Truncated XGM sample block')
    length=struct.unpack_from('<I',p,mlen_at)[0]
    start=mlen_at+4
    if length==0:raise ValueError('Empty XGM music block')
    if start+length>len(p):raise ValueError('Truncated XGM music')
    tail=p[start+length:]
    if has_gd3:
        if len(tail)<12 or tail[:4]!=b'Gd3 ':
            raise ValueError('GD3 flag set but no GD3 block after music data')
        gd3_length=struct.unpack_from('<I',tail,8)[0]
        if 12+gd3_length!=len(tail):
            raise ValueError('GD3 block length does not end the file')
    elif tail:
        raise ValueError('Trailing bytes after XGM music data without GD3 flag')
    data=p[start:start+length];pos=frames=pcm_starts=pcm_stops=0
    starts_at=set();loop=None;ended=False
    while pos<len(data):
        op=data[pos]
        if ended:
            raise ValueError('Bytes after final XGM END command')
        if loop is not None and op!=0x7f:
            raise ValueError('Command between XGM loop and final END: '
                             'only one final END may follow the loop')
        if op==0:frames+=1;n=1
        elif op==0x7e:
            if pos+4>len(data):raise ValueError('Truncated XGM loop')
            loop=(frames,int.from_bytes(data[pos+1:pos+4],'little'));n=4
        elif op==0x7f:
            if loop is None:
                raise ValueError('Premature XGM END command before terminal loop')
            ended=True;n=1
        elif op>>4 in (1,4):
            n=2+(op&15)
            if pos+n>len(data):raise ValueError('Truncated XGM register command')
        elif op>>4 in (2,3):
            n=1+2*((op&15)+1)
            if pos+n>len(data):raise ValueError('Truncated XGM register command')
        elif op>>4==5:
            if pos+2>len(data):raise ValueError('Truncated PCM command')
            sid=data[pos+1]
            if sid>63:raise ValueError('PCM ID outside XGM1 table')
            if sid==0:
                pcm_stops+=1
            else:
                if frames in starts_at:raise ValueError('More than one PCM start in a video frame')
                if entries[sid-1] is None:raise ValueError('PCM ID refers to empty sample')
                pcm_starts+=1;starts_at.add(frames)
            n=2
        else:raise ValueError(f'Unknown XGM command {op:#x}')
        pos+=n
    if pos!=len(data):raise ValueError('Truncated XGM command')
    expected=round(samples*fps/44100)
    if expected<=0:raise ValueError('Expected loop length rounds to zero frames')
    if loop is None:raise ValueError('Missing terminal XGM loop command')
    if frames!=expected or loop!=(expected,0):
        raise ValueError(f'XGM loop mismatch: {frames=} {expected=} loop={loop}')
    return {'frames':frames,'fps':fps,'loop_command':loop,'final_end':ended,
            'pcm_starts':pcm_starts,'pcm_stops':pcm_stops,'gd3':has_gd3}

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
