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
if __name__=='__main__':unittest.main()
