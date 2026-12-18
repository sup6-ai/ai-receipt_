"""Verify source, generated hook configuration and distributed clients agree."""
import json, sys, tempfile, unittest, zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'integration'))
from install_hooks import install
from repair_workspace import repair

class UpgradeTests(unittest.TestCase):
    def test_repair_moved_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); path=root/'.github/hooks/ai-receipt.json';path.parent.mkdir(parents=True)
            original=json.dumps({'version':1,'hooks':{'userPromptTransformed':[{'type':'command','powershell':'old-path hook.py transform modern','bash':'old-path hook.py transform modern'}]}})
            path.write_text(original);other=path.with_name('other.json');other.write_text('{}')
            result=install(root,transform=True,explicit_mode=True,replace=True)
            cfg=json.loads(result.read_text())
            self.assertIn('userPromptSubmitted',cfg['hooks'])
            self.assertIn('reuse_prompt modern',cfg['hooks']['userPromptSubmitted'][0]['powershell'])
            self.assertIn(str(ROOT/'integration/hook.py'),cfg['hooks']['userPromptSubmitted'][0]['powershell'])
            self.assertNotIn('old-path',result.read_text())
            self.assertEqual(next(path.parent.glob('ai-receipt.json.backup-*')).read_text(),original)
            self.assertEqual(other.read_text(),'{}')
            self.assertEqual(install(root,transform=True,explicit_mode=True,replace=True),result)
            self.assertEqual(len(list(path.parent.glob('ai-receipt.json.backup-*'))),1)
    def test_repair_preserves_existing_harness_and_disable_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.assertIsNone(repair(root))
            path=install(root,legacy=True,explicit_mode=True)
            cfg=json.loads(path.read_text());cfg['disableAllHooks']=True
            path.write_text(json.dumps(cfg))
            repaired=json.loads(repair(root).read_text())
            self.assertTrue(repaired['disableAllHooks'])
            self.assertIn('UserPromptSubmit',repaired['hooks'])
            self.assertNotIn('userPromptSubmitted',repaired['hooks'])
    def test_legacy_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg=json.loads(install(tmp,legacy=True,explicit_mode=True).read_text())
            self.assertIn('UserPromptSubmit',cfg['hooks']);self.assertIn('Stop',cfg['hooks'])
            self.assertIn('prompt legacy',cfg['hooks']['UserPromptSubmit'][0]['powershell'])
    def test_all_client_copies_identical(self):
        source=ROOT/'integration';runtime=ROOT/'vscode-extension/runtime'
        with zipfile.ZipFile(ROOT/'backend/downloads/ai-receipt-connect.vsix') as v, zipfile.ZipFile(ROOT/'backend/downloads/portable-setup-template.zip') as p:
            for f in source.rglob('*.py'):
                if f.name.startswith(('probe_','test_')):continue
                rel=f.relative_to(source).as_posix();data=f.read_bytes()
                self.assertEqual((runtime/rel).read_bytes(),data,rel)
                self.assertEqual(v.read('extension/runtime/'+rel),data,rel)
                self.assertEqual(p.read('runtime/'+rel),data,rel)
        version=json.loads((ROOT/'vscode-extension/package.json').read_text())['version']
        self.assertEqual((ROOT/f'ai-receipt-connect-{version}.vsix').read_bytes(),(ROOT/'backend/downloads/ai-receipt-connect.vsix').read_bytes())
if __name__=='__main__':unittest.main()
