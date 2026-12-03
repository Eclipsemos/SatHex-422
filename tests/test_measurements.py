import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from gs422 import tmg
from gs422.measurements import Measurements,write_snapshot


class MeasurementsTests(unittest.TestCase):
    def config(self,root):
        return dict(npu_temp_path=str(Path(root)/'npu'),smi=str(Path(root)/'missing-hm-smi'),card=0,
                    voltage=None,power=None,utc_verified=True)

    def test_invalid_markers_and_physical_boundaries(self):
        for field,marker in tmg.INVALID.items():
            self.assertIsNone(tmg.physical_value(field,marker))
            with self.assertRaises(ValueError):tmg.raw_value(field,255 if marker==255 else 655.35)
        self.assertEqual(tmg.raw_value('TMG006',254),254)
        self.assertEqual(tmg.physical_value('TMG034',1250),12.5)

    def test_missing_houmo_is_invalid_not_rk_npu_or_zero(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root)/'npu').write_text('48076')
            value=Measurements(self.config(root)).sample()
            self.assertEqual(value['values']['TMG007'],48)
            self.assertEqual(value['values']['TMG006'],255)
            self.assertEqual(value['values']['TMG005'],65535)
            self.assertEqual(value['values']['TMG034'],65535)
            target=Path(root)/'snapshot.json';write_snapshot(target,value)
            self.assertEqual(json.loads(target.read_text()),value)

    def test_legacy_soc_path_is_not_used_for_either_temperature(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            soc, npu = root/'thermal_zone0', root/'thermal_zone6'
            for zone, name, temp in ((soc,'soc-thermal','53000'),(npu,'npu-thermal','41000')):
                zone.mkdir()
                (zone/'type').write_text(name)
                (zone/'temp').write_text(temp)
            c = self.config(root)
            del c['npu_temp_path']
            c['soc_temp_path'] = str(soc/'temp')
            with patch.object(Path,'glob',return_value=[soc,npu]):
                values = dict.fromkeys(tmg.BY_ID,0)
                values.update(Measurements(c).sample()['values'])
                self.assertEqual(tmg.pack(values)[7:11],bytes.fromhex('ffffff29'))
                (npu/'temp').unlink()
                self.assertEqual(Measurements(c).sample()['values']['TMG007'],255)

    def test_houmo_sample_voltage_and_power_explicit_scaling(self):
        with tempfile.TemporaryDirectory() as root:
            c=self.config(root)
            for name,value in [('npu','49000'),('voltage','12531'),('power','10000000')]:
                (Path(root)/name).write_text(value)
            c['voltage']={'path':str(Path(root)/'voltage'),'divisor':1000,'verified':True}
            c['power']={'path':str(Path(root)/'power'),'divisor':1000000,'verified':True}
            with patch('gs422.measurements.subprocess.run',return_value=subprocess.CompletedProcess([],0,'device0 detail infos\nTemperature:\n core: 52.25 C\nBoard_Power: 8 W\n')):
                values=Measurements(c).sample()['values']
            self.assertEqual((values['TMG006'],values['TMG007'],values['TMG034'],values['TMG005']),(52,49,1253,1000))

    def test_board_power_and_temperature_follow_selected_card(self):
        with tempfile.TemporaryDirectory() as root:
            c=self.config(root)
            c['power']={'source':'houmo_board_power'}
            text=('device0 detail infos\nTemperature :\n Core0 : 47.6 C\n DDR4 : 48.6 C\n Board_Power : 5.41 W\n'
                  'device1 detail infos\nTemperature :\n Core0 : 60 C\n Board_Power : 9.20 W\n')
            for card,expected in [(0,(541,49)),(1,(920,60)),(2,(65535,255))]:
                c['card']=card
                with patch('gs422.measurements.subprocess.run',return_value=subprocess.CompletedProcess([],0,text)):
                    v=Measurements(c).sample()['values']
                self.assertEqual((v['TMG005'],v['TMG006']),expected)

    def test_unverified_clock_scale_and_invalid_measurement_refused(self):
        with tempfile.TemporaryDirectory() as root:
            c=self.config(root);c['utc_verified']=False
            self.assertNotIn('TMG004',Measurements(c).sample()['values'])
            c['utc_verified']=True;c['voltage']={'path':str(Path(root)/'v'),'divisor':1000,'verified':False}
            with self.assertRaises(ValueError):Measurements(c)
            c['voltage']=None;(Path(root)/'npu').write_text('nan')
            self.assertEqual(Measurements(c).sample()['values']['TMG007'],255)
