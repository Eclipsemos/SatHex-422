import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock
from gs422.durable_demo import DurableDemo
from gs422.space_commands import CommandError


@unittest.skipUnless(sys.platform.startswith('linux'),'flock and directory fsync')
class DurableTests(unittest.TestCase):
    def test_scope0_refuses_without_verified_recovery_archive(self):
        with tempfile.TemporaryDirectory() as root:
            b=self.make(root);b.active=2;b.retained=1;b.slots[1]={'version':'v1','image_id':'sha256:'+'a'*64}
            self.assertEqual(b.ota('erase',{'region':1,'scope':0},None),255)
            self.assertIsNotNone(b.slots[1]);self.assertEqual(b.retained,1);b.close()

    def test_scope0_with_archive_preserves_other_files_and_active_slot(self):
        import hashlib
        with tempfile.TemporaryDirectory() as root:
            data=b'trusted-image';digest=hashlib.sha256(data).hexdigest()
            entry={'version':'v1','image_id':'sha256:'+'a'*64}
            b=DurableDemo(root,{digest:entry},runner=lambda *args:'')
            archive=Path(root)/'packages';archive.mkdir();(archive/(digest+'.tar')).write_bytes(data)
            b.active=2;b.retained=1;b.slots[1]=entry
            foreign=Path(root)/'keep.txt';foreign.write_text('keep')
            self.assertEqual(b.ota('erase',{'region':1,'scope':0},None),0)
            self.assertIsNone(b.slots[1]);self.assertIsNone(b.retained)
            self.assertEqual(b.active,2);self.assertEqual(foreign.read_text(),'keep')
            self.assertEqual(b.archived_package(entry).read_bytes(),data)
            b.close()
    def make(self,root,runner=None):
        return DurableDemo(root,{},runner=runner or (lambda *args:''))

    def test_stop_intent_and_legacy_state_migration(self):
        with tempfile.TemporaryDirectory() as root:
            b=self.make(root)
            try:
                b.software='a'*64
                b.owned=[b.software]
                b._state=Mock(return_value={'Running':False})
                b.runner=Mock()
                b._health=Mock()
                b.execute('software_stop',{})
                saved=json.loads(b.state_path.read_text())['committed']
                b._restore(saved)
                with self.assertRaises(CommandError):b.ensure_algorithm_service()
                b.runner.assert_called_once_with('stop','-t','2',b.software)
                b.execute('software_resume',{})
                self.assertIsNone(b.operator_stopped)
                del saved['operator_stopped']
                b._restore(saved)
                b.runner.reset_mock()
                b.ensure_algorithm_service()
                b.runner.assert_called_once_with('start',b.software)
                b._health.assert_called_with(b.software,b.release)
            finally:b.close()

    def test_single_owner_and_persisted_identity(self):
        with tempfile.TemporaryDirectory() as root:
            one=self.make(root);prefix=one.prefix
            with self.assertRaises(BlockingIOError):self.make(root)
            one.close();two=self.make(root)
            self.assertEqual(two.prefix,prefix)
            self.assertEqual(two.version(),'UNCONFIGURED');two.close()

    def test_corrupt_identity_refuses_before_docker_operations(self):
        with tempfile.TemporaryDirectory() as root:
            one=self.make(root);one.close()
            p=Path(root)/'state.json';s=json.loads(p.read_text());s['committed']['owned']=['arbitrary;command']
            p.write_text(json.dumps(s));calls=[]
            with self.assertRaises(ValueError):self.make(root,lambda *args:calls.append(args))
            self.assertEqual(calls,[])

    def test_recovery_never_trusts_foreign_container_label(self):
        with tempfile.TemporaryDirectory() as root:
            one=self.make(root);one.close()
            cid='a'*64
            def run(*args):
                if args[0]=='ps':return cid
                if args[0]=='inspect':return json.dumps([{'Id':cid,'Config':{'Labels':{'sathex.demo':'someone-else'}}}])
                self.fail('must not mutate foreign container')
            with self.assertRaises(CommandError):self.make(root,run)

    def test_interrupted_creation_cleans_only_matching_orphan(self):
        with tempfile.TemporaryDirectory() as root:
            one=self.make(root);prefix=one.prefix;one._save('activation');one.close()
            cid='a'*64;calls=[]
            def run(*args):
                calls.append(args)
                if args[0]=='ps':return cid
                if args[0]=='inspect':return json.dumps([{'Id':cid,'Config':{'Labels':{'sathex.demo':prefix}}}])
                return ''
            two=self.make(root,run)
            self.assertIn(('rm','-f',cid),calls)
            self.assertEqual(two.owned,[]);two.close()

    def test_candidate_cleanup_preserves_retained_slot_and_foreign_paths(self):
        with tempfile.TemporaryDirectory() as root:
            b=self.make(root);b.active=2;b.retained=1;b.slots[1]={'version':'old'}
            directory=Path(root)/'candidate-1';directory.mkdir()
            (directory/'package.tar').write_bytes(b'candidate')
            foreign=Path(root)/'keep';foreign.write_text('keep')
            self.assertEqual(b.ota('erase',{'region':1,'scope':1},None),0)
            self.assertFalse((directory/'package.tar').exists())
            self.assertEqual(b.slots[1],{'version':'old'});self.assertEqual(foreign.read_text(),'keep')
            (directory/'unexpected').write_text('keep')
            self.assertEqual(b.ota('erase',{'region':1,'scope':1},None),255)
            self.assertEqual(b.ota('erase',{'region':2,'scope':1},None),255)
            b.close()
