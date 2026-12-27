import importlib.util,struct,tempfile,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('exporter',Path(__file__).with_name('export-megadrive.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def fake(folder,n,command,gd3_body=b''):
    # Complete realistic VGM 1.71 header: EOF offset, version, GD3 offset,
    # total/loop samples, full-piece loop at the data start (0x40, given
    # by a zero data offset), and a GD3 footer ending the file.
    p=bytearray(64);p[:4]=b'Vgm '
    body=command+b'\x66';gd3=64+len(body)
    footer=b'Gd3 '+struct.pack('<II',0x100,len(gd3_body))+gd3_body
    struct.pack_into('<I',p,0x04,gd3+len(footer)-4)
    struct.pack_into('<I',p,0x08,0x171)
    struct.pack_into('<I',p,0x14,gd3-0x14);struct.pack_into('<I',p,0x18,n)
    struct.pack_into('<I',p,0x1c,64-0x1c);struct.pack_into('<I',p,0x20,n)
    path=Path(folder)/'test.vgm';path.write_bytes(p+body+footer);return path
class ExportTests(unittest.TestCase):
    def test_exact_loop_padding(self):
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,100,b'\x61\x64\x00');m.pad_vgm(p,123);s=p.read_bytes()
            self.assertEqual(struct.unpack_from('<I',s,0x18)[0],123)
            self.assertEqual(struct.unpack_from('<I',s,0x20)[0],123)
            self.assertIn(b'\x61\x17\x00\x66',s)
    def test_final_psg_mute_tail_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,200,b'\x61\xc8\x00\x50\xff');m.pad_vgm(p,190);s=p.read_bytes()
            self.assertIn(b'\x61\xbe\x00\x50\xff\x66',s)
            self.assertEqual(struct.unpack_from('<I',s,0x20)[0],190)
    def test_other_tail_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,200,b'\x61\xc8\x00\x50\xf1')
            with self.assertRaises(ValueError):m.pad_vgm(p,190)
    def test_xgm_loop_and_single_pcm_start(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'test.xgm'
            header=bytearray(0x104);header[:4]=b'XGM ';header[0x102]=1
            for i in range(63):struct.pack_into('<HH',header,4+i*4,65535,1)
            body=b'\x50\x00\x00\x7e\x00\x00\x00'
            p.write_bytes(header+struct.pack('<I',len(body))+body)
            self.assertEqual(m.verify_xgm1(p,735)['loop_command'],(1,0))
            # Two real PCM starts (id 1) in one frame are rejected; id 0
            # above is a channel stop, not a start.
            struct.pack_into('<HH',header,4,0,1)
            struct.pack_into('<H',header,0x100,1)
            body=b'\x50\x01\x51\x01\x00\x7e\x00\x00\x00'
            p.write_bytes(header+bytes(256)+struct.pack('<I',len(body))+body)
            with self.assertRaises(ValueError):m.verify_xgm1(p,735)
    def test_unknown_converter_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'genvgm.py';p.write_text('unrecognized code')
            with self.assertRaises(ValueError):m.prepare_pcm_converter(p,d)


def _vlq(n):
    b=[n&127]
    while (n:=n>>7):b.insert(0,(n&127)|128)
    return bytes(b)
def _meta(kind,body):return b'\xff'+bytes([kind])+_vlq(len(body))+body
def _track(events):
    body=b''.join(_vlq(d)+e for d,e in events)
    return b'MTrk'+struct.pack('>I',len(body))+body
def _smf(conductor,extra=b'',tracks=2,fmt=1,ppq=480,hdrlen=6):
    return b'MThd'+struct.pack('>IHHH',hdrlen,fmt,tracks,ppq)+conductor+extra
_TEMPO=_meta(0x51,(500000).to_bytes(3,'big'))
_LS=_meta(6,b'loopStart');_LE=_meta(6,b'loopEnd');_EOT=_meta(0x2f,b'')
_NOTE=_track([(0,b'\xc0\x05'),(0,b'\x90\x3c\x64'),(1896,b'\x80\x3c\x00'),(24,_EOT)])
_COND=_track([(0,_meta(3,b'Title')),(0,_TEMPO),(0,_meta(0x58,bytes([4,2,24,8]))),
              (0,_LS),(1920,_LE),(0,_EOT)])
class LoopSamplesTests(unittest.TestCase):
    def samples(self,data):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.mid';p.write_bytes(data);return m.loop_samples(p)
    def rejected(self,data,pattern):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.mid';p.write_bytes(data)
            with self.assertRaisesRegex(ValueError,pattern):m.loop_samples(p)
    def test_own_exporter_shape_accepted(self):
        # Conductor/title/tempo/time-signature/markers plus program and
        # note events ending exactly at loopEnd, as encodeSMF writes.
        self.assertEqual(self.samples(_smf(_COND,_NOTE)),88200)
        running=_track([(0,b'\x99\x24\x64'),(120,b'\x26\x64'),(1800,_EOT)])
        self.assertEqual(self.samples(_smf(_COND,running)),88200)
    def test_missing_and_duplicate_markers_rejected(self):
        self.rejected(_smf(_track([(0,_TEMPO),(1920,_EOT)]),_NOTE),'missing loopStart')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(1920,_EOT)]),_NOTE),'missing loopEnd')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(0,_LS),(1920,_LE),(0,_EOT)]),_NOTE),
                      'duplicate loopStart')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(1920,_LE),(0,_LE),(0,_EOT)]),_NOTE),
                      'duplicate loopEnd')
        self.rejected(_smf(_track([(0,_TEMPO),(480,_LS),(1440,_LE),(0,_EOT)]),_NOTE),
                      'loopStart marker must be at tick 0')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(960,_LE),(960,_EOT)]),_NOTE),
                      'does not match conductor End-of-Track')
    def test_tempo_validation(self):
        self.rejected(_smf(_track([(0,_LS),(1920,_LE),(0,_EOT)]),_NOTE),'missing tempo')
        self.rejected(_smf(_track([(0,_meta(0x51,b'\x07\xa1')),(0,_LS),(1920,_LE),(0,_EOT)]),_NOTE),
                      'exactly 3 bytes')
        self.rejected(_smf(_track([(0,_meta(0x51,b'\x00\x00\x00')),(0,_LS),(1920,_LE),(0,_EOT)]),_NOTE),
                      'must be positive')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(960,_meta(0x51,(250000).to_bytes(3,'big'))),
                                   (960,_LE),(0,_EOT)]),_NOTE),'tempo changed or duplicated')
        self.rejected(_smf(_track([(480,_TEMPO),(0,_LS),(1440,_LE),(0,_EOT)]),_NOTE),
                      'tempo must be at tick 0')
        other=_track([(0,_TEMPO),(1920,_EOT)])
        self.rejected(_smf(_COND,other),'tempo event outside conductor')
    def test_header_and_chunk_bounds(self):
        good=_smf(_COND,_NOTE)
        self.rejected(b'','invalid SMF header')
        self.rejected(b'MThd'+b'\x00\x00','invalid SMF header')
        self.rejected(_smf(_COND,_NOTE,fmt=0),'format 1')
        self.rejected(_smf(_COND,_NOTE,tracks=1),'at least one music track')
        self.rejected(_smf(_COND,_NOTE,tracks=5),'chunk header missing')
        self.rejected(_smf(_COND,_NOTE,ppq=0xE728),'PPQ division required')
        self.rejected(good[:-3],'exceeds file')
        self.rejected(good+b'XYZ','trailing bytes')
        self.rejected(b'MThd'+struct.pack('>IHHH',6,1,2,480)+b'MTrk'+
                      struct.pack('>I',9999)+_vlq(0)+_TEMPO,'exceeds file')
    def test_truncated_and_invalid_events(self):
        def raw(body):return _smf(b'MTrk'+struct.pack('>I',len(body))+body,_NOTE)
        self.rejected(raw(b'\x81\x81'),'truncated VLQ')
        self.rejected(raw(b'\x80\x00'+_TEMPO),'non-canonical VLQ')
        self.rejected(raw(b'\x81\x81\x81\x81\x01'+_TEMPO),'invalid VLQ')
        self.rejected(raw(_vlq(0)+b'\xff\x06\x09loop'),'truncated meta event body')
        self.rejected(raw(_vlq(0)+b'\x90\x3c'),'truncated channel event')
        self.rejected(raw(_vlq(0)+b'\x90\xbc\x64'),'data byte out of range')
        self.rejected(raw(_vlq(0)+b'\x3c\x64'),'without running status')
        self.rejected(raw(_vlq(0)+b'\xf4\x00'),'invalid status byte')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(1920,_LE)]),_NOTE),
                      'missing End-of-Track')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(1920,_LE),(0,_EOT),(0,_TEMPO)]),_NOTE),
                      'events after End-of-Track')
        self.rejected(_smf(_track([(0,_TEMPO),(0,_LS),(1920,_LE),(0,_meta(0x2f,b'x'))]),_NOTE),
                      'non-empty body')
    def test_inconsistent_eot_rejected(self):
        early=_track([(0,b'\x90\x3c\x64'),(480,_EOT)])
        self.rejected(_smf(_COND,early),'End-of-Track at tick 480, expected loop end 1920')
        late=_track([(0,b'\x90\x3c\x64'),(2400,_EOT)])
        self.rejected(_smf(_COND,late),'End-of-Track at tick 2400, expected loop end 1920')


    def test_loop_markers_outside_conductor_rejected(self):
        # Valid conductor plus the same loop markers duplicated in a music
        # track: exactly-one guarantee must hold across the whole file.
        dup=_track([(0,_LS),(1920,_LE),(0,_EOT)])
        self.rejected(_smf(_COND,dup),'loopStart marker outside conductor')
        dup_end=_track([(1920,_LE),(0,_EOT)])
        self.rejected(_smf(_COND,dup_end),'loopEnd marker outside conductor')
        # Markers only outside the conductor are not a substitute.
        bare=_track([(0,_TEMPO),(1920,_EOT)])
        self.rejected(_smf(bare,dup),'missing loopStart')
        # Other markers in music tracks remain valid.
        other=_track([(0,_meta(6,b'chorus')),(0,b'\x90\x3c\x64'),(1920,_EOT)])
        self.assertEqual(self.samples(_smf(_COND,other)),88200)
    def test_loop_must_round_to_positive_samples(self):
        # One tick at PPQ 32767 and tempo 1 us is far below one sample.
        tiny_cond=_track([(0,_meta(0x51,(1).to_bytes(3,'big'))),(0,_LS),(1,_LE),(0,_EOT)])
        tiny_note=_track([(1,_EOT)])
        self.rejected(_smf(tiny_cond,tiny_note,ppq=32767),'rounds to zero samples')
        # A short but representable loop still passes: 1 tick at PPQ 480
        # and 500000 us is 45.9375 samples, rounding to 46.
        short_cond=_track([(0,_TEMPO),(0,_LS),(1,_LE),(0,_EOT)])
        self.assertEqual(self.samples(_smf(short_cond,tiny_note)),46)


def _xgm(body,slen=0,version=1,flags=0,entries=None,sample_data=None,trailing=b''):
    h=bytearray(0x104);h[:4]=b'XGM '
    for i in range(63):struct.pack_into('<HH',h,4+i*4,65535,1)
    for sid,(off,size) in (entries or {}).items():
        struct.pack_into('<HH',h,4+(sid-1)*4,off,size)
    struct.pack_into('<H',h,0x100,slen);h[0x102]=version;h[0x103]=flags
    if sample_data is None:sample_data=bytes(slen*256)
    return bytes(h)+sample_data+struct.pack('<I',len(body))+body+trailing
_GD3=b'Gd3 '+struct.pack('<II',0x100,4)+b'\x00\x00\x00\x00'
class VerifyXgm1Tests(unittest.TestCase):
    def verify(self,data,samples=735):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.xgm';p.write_bytes(data);return m.verify_xgm1(p,samples)
    def rejected(self,data,pattern,samples=735):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.xgm';p.write_bytes(data)
            with self.assertRaisesRegex(ValueError,pattern):m.verify_xgm1(p,samples)
    def test_positives_ntsc_pal_gd3_pcm_and_stop(self):
        loop=b'\x00\x7e\x00\x00\x00'
        self.assertEqual(self.verify(_xgm(loop))['fps'],60)
        self.assertEqual(self.verify(_xgm(loop,flags=1),882)['fps'],50)
        info=self.verify(_xgm(loop,flags=0x02,trailing=_GD3))
        self.assertTrue(info['gd3'])
        info=self.verify(_xgm(b'\x50\x01\x00\x7e\x00\x00\x00',slen=2,
                              entries={1:(1,1)}))
        self.assertEqual(info['pcm_starts'],1)
        # id 0 is a channel stop, not a start: two stops share a frame.
        info=self.verify(_xgm(b'\x50\x00\x51\x00\x00\x7e\x00\x00\x00'))
        self.assertEqual((info['pcm_starts'],info['pcm_stops']),(0,2))
    def test_stream_must_end_with_terminal_loop(self):
        self.rejected(_xgm(b'\x00\x7e\x00\x00\x00\x10\x9f'),'only one final END')
        self.rejected(_xgm(b'\x7f\x00\x7e\x00\x00\x00'),'Premature XGM END')
        self.rejected(_xgm(b'\x00\x7f'),'Premature XGM END')
        self.rejected(_xgm(b'\x00'),'Missing terminal XGM loop')
        self.rejected(_xgm(b'\x00\x7e\x01\x00\x00'),'loop mismatch')
        self.rejected(_xgm(b'\x00\x00\x7e\x00\x00\x00'),'loop mismatch')
        self.rejected(_xgm(b'\x10'),'Truncated XGM register command')
        self.rejected(_xgm(b'\x20\x22'),'Truncated XGM register command')
        self.rejected(_xgm(b'\x60\x00\x7e\x00\x00\x00'),'Unknown XGM command')
    def test_sample_table_bounds_and_sentinel(self):
        body=b'\x50\x01\x00\x7e\x00\x00\x00'
        self.rejected(_xgm(body,entries={1:(6,1)}),'outside sample block')
        self.rejected(_xgm(body,slen=1,entries={1:(0,2)}),'outside sample block')
        self.rejected(_xgm(body,slen=1,entries={1:(0,0)}),'outside sample block')
        self.rejected(_xgm(b'\x00\x7e\x00\x00\x00',entries={3:(65535,2)}),
                      'empty entry must have size')
        self.rejected(_xgm(body),'PCM ID refers to empty sample')
        self.rejected(_xgm(b'\x50\x40\x00\x7e\x00\x00\x00'),'outside XGM1 table')
    def test_version_flags_blocks_and_gd3(self):
        loop=b'\x00\x7e\x00\x00\x00'
        self.rejected(_xgm(loop,version=2),'Unsupported XGM version')
        self.rejected(_xgm(loop,flags=0x08),'reserved flag bits')
        self.rejected(_xgm(loop,flags=0x04),'Multi-track XGM not supported')
        self.rejected(_xgm(loop,flags=0x02),'no GD3 block')
        self.rejected(_xgm(loop,trailing=_GD3),'without GD3 flag')
        self.rejected(_xgm(loop,flags=0x02,trailing=_GD3+b'XX'),
                      'GD3 block length does not end')
        self.rejected(_xgm(loop,slen=4,sample_data=bytes(100)),
                      'Truncated XGM sample block')
        truncated=_xgm(loop)[:-2]
        self.rejected(truncated,'Truncated XGM music')
        self.rejected(_xgm(b''),'Empty XGM music block')
        self.rejected(b'XGM ','Not an XGM1 file')


    def test_real_xgmtool_output_shape_accepted(self):
        # Equivalent to real SGDK XGMTool output (synthetic noise writes,
        # no music): SLEN=0, version 1, flags 0, all 63 entries empty as
        # (FFFF,0) -- diverging from the spec text's size $0001 -- and the
        # stream ends loop + final END. 60 NTSC frames = 44100 samples.
        body=b''.join(b'\x10\xe0\x00' for _ in range(60))+b'\x7e\x00\x00\x00\x7f'
        data=_xgm(body,entries={sid:(65535,0) for sid in range(1,64)})
        info=self.verify(data,44100)
        self.assertEqual(info['frames'],60)
        self.assertTrue(info['final_end'])
        self.assertEqual(info['pcm_starts'],0)
        # Spec-text sentinel size 1 with final END is equally accepted.
        info=self.verify(_xgm(b'\x00\x7e\x00\x00\x00\x7f'))
        self.assertTrue(info['final_end'])
    def test_final_end_and_sentinel_negatives(self):
        loop=b'\x00\x7e\x00\x00\x00'
        self.rejected(_xgm(loop+b'\x7f\x7f'),'Bytes after final XGM END')
        self.rejected(_xgm(loop+b'\x7f\x00'),'Bytes after final XGM END')
        self.rejected(_xgm(loop+b'\x10\x9f\x7f'),'only one final END')
        self.rejected(_xgm(b'\x00\x7f\x7e\x00\x00\x00'),'Premature XGM END')
        self.rejected(_xgm(loop,entries={3:(65535,2)}),'empty entry must have size')
        # Empty sentinel with size 0 is still not referenceable.
        self.rejected(_xgm(b'\x50\x01\x00\x7e\x00\x00\x00',
                           entries={1:(65535,0)}),'PCM ID refers to empty sample')


class PadVgmTests(unittest.TestCase):
    def rejected_unchanged(self,data,pattern,samples=123):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'x.vgm';p.write_bytes(data)
            with self.assertRaisesRegex(ValueError,pattern):m.pad_vgm(p,samples)
            self.assertEqual(p.read_bytes(),data)
    def mutated(self,off,val,n=100,command=b'\x61\x64\x00'):
        with tempfile.TemporaryDirectory() as d:
            data=bytearray(fake(d,n,command).read_bytes())
        struct.pack_into('<I',data,off,val);return bytes(data)
    def test_padding_preserves_footer_and_updates_offsets(self):
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,100,b'\x61\x64\x00',gd3_body=b'T\x00i\x00t\x00l\x00e\x00\x00\x00')
            before=p.read_bytes();footer=before[before.index(b'Gd3 '):]
            m.pad_vgm(p,70000);s=p.read_bytes()
            self.assertTrue(s.endswith(footer))
            self.assertEqual(struct.unpack_from('<I',s,0x04)[0],len(s)-4)
            self.assertEqual(0x14+struct.unpack_from('<I',s,0x14)[0],len(s)-len(footer))
            self.assertEqual(struct.unpack_from('<I',s,0x18)[0],70000)
            self.assertEqual(struct.unpack_from('<I',s,0x20)[0],70000)
            self.assertEqual(s[0x1c+struct.unpack_from('<I',s,0x1c)[0]],0x61)
    def test_explicit_data_offset_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,100,b'\x61\x64\x00')
            data=bytearray(p.read_bytes())
            struct.pack_into('<I',data,0x34,0x40-0x34);p.write_bytes(data)
            m.pad_vgm(p,123)
            self.assertEqual(struct.unpack_from('<I',p.read_bytes(),0x18)[0],123)
    def test_invalid_headers_and_offsets_rejected_atomically(self):
        self.rejected_unchanged(b'Vgm ','truncated or bad header')
        self.rejected_unchanged(b'XXXX'+bytes(100),'truncated or bad header')
        self.rejected_unchanged(self.mutated(0x08,0),'unsupported VGM version')
        self.rejected_unchanged(self.mutated(0x08,0x172),'unsupported VGM version')
        self.rejected_unchanged(self.mutated(0x04,10),'EOF offset')
        self.rejected_unchanged(self.mutated(0x34,0x10000),'data offset outside')
        self.rejected_unchanged(self.mutated(0x14,0),'did not emit GD3')
        self.rejected_unchanged(self.mutated(0x14,0x10000),'footer layout')
        self.rejected_unchanged(self.mutated(0x1c,0),'did not emit loop')
        self.rejected_unchanged(self.mutated(0x1c,0x10000),'loop point')
        self.rejected_unchanged(self.mutated(0x1c,0x40-0x1c+1),'loop point')
        self.rejected_unchanged(self.mutated(0x20,50),'total samples')
        self.rejected_unchanged(self.mutated(0x18,0),'total samples')
    def test_invalid_sample_targets_rejected_atomically(self):
        with tempfile.TemporaryDirectory() as d:
            data=fake(d,100,b'\x61\x64\x00').read_bytes()
        for samples in (0,-1,2**32,1.5,True):
            self.rejected_unchanged(data,'unsigned 32-bit',samples)
    def test_trim_rule_preserved_and_bounded(self):
        # Verified PSG noise mute tail within 441 samples trims exactly.
        with tempfile.TemporaryDirectory() as d:
            p=fake(d,1000,b'\x61\xe8\x03\x50\xff');m.pad_vgm(p,600)
            s=p.read_bytes();self.assertIn(b'\x61\x58\x02\x50\xff\x66',s)
        # Excess beyond 441, or a non-mute tail, is refused unchanged.
        with tempfile.TemporaryDirectory() as d:
            data=fake(d,1000,b'\x61\xe8\x03\x50\xff').read_bytes()
        self.rejected_unchanged(data,'extends 500 samples',500)
        with tempfile.TemporaryDirectory() as d:
            data=fake(d,200,b'\x61\xc8\x00\x50\xf1').read_bytes()
        self.rejected_unchanged(data,'extends 10 samples',190)
if __name__=='__main__':unittest.main()
