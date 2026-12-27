import importlib.util,struct,tempfile,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('exporter',Path(__file__).with_name('export-megadrive.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def fake(folder,n,command):
    p=bytearray(64);p[:4]=b'Vgm '
    body=command+b'\x66';gd3=64+len(body)
    struct.pack_into('<I',p,0x14,gd3-0x14);struct.pack_into('<I',p,0x18,n)
    struct.pack_into('<I',p,0x1c,64-0x1c);struct.pack_into('<I',p,0x20,n)
    path=Path(folder)/'test.vgm';path.write_bytes(p+body+b'Gd3 '+bytes(8));return path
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
            body=b'\x50\x00\x51\x00\x00\x7e\x00\x00\x00'
            p.write_bytes(header+struct.pack('<I',len(body))+body)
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
if __name__=='__main__':unittest.main()
