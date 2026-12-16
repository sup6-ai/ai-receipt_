# ==============================================================================
# File: tests/test_hook_install_upgrade.py
# What this file does in our project:
#   This file contains unit and packaging-consistency tests for hook
#   installation, workspace repair/upgrade, legacy vs. modern hook schemas,
#   and distribution artifact parity.
# What it is responsible for:
#   It verifies that upgrading or repairing `.github/hooks/ai-receipt.json`
#   updates stale paths safely with backups, preserves existing harness modes
#   and `disableAllHooks` flags, supports legacy `UserPromptSubmit`/`Stop`
#   registrations, and ensures all Python runtime files in `integration/` match
#   the copies packaged inside the VS Code extension, `.vsix`, and portable zip.
# ==============================================================================

"""Verify source, generated hook configuration and distributed clients agree."""
# Import json for config parsing, sys for path setup, tempfile for isolated test workspaces, unittest for assertions, and zipfile for inspecting packaged archives.
import json, sys, tempfile, unittest, zipfile
# Import Path for clean, OS-independent filesystem path handling.
from pathlib import Path
# Resolve the repository root directory (one level above tests/) so we can locate integration/, vscode-extension/, and backend/downloads/.
ROOT=Path(__file__).resolve().parents[1]
# Add integration/ to sys.path so install_hooks and repair_workspace can be imported directly.
sys.path.insert(0,str(ROOT/'integration'))
# Import install() which writes or upgrades hook configuration files in a target workspace.
from install_hooks import install
# Import repair() which detects and fixes broken or moved workspace hook configurations.
from repair_workspace import repair

# Test suite covering hook installation, upgrade/repair safety, and client package parity.
class UpgradeTests(unittest.TestCase):
    # Verify that replacing an outdated hook config updates stale paths, creates a single backup, leaves unrelated files untouched, and is idempotent.
    def test_repair_moved_workspace(self):
        # Create an isolated temporary directory acting as a dummy user workspace.
        with tempfile.TemporaryDirectory() as tmp:
            # Build the path to .github/hooks/ai-receipt.json inside the temporary workspace and create parent folders.
            root=Path(tmp); path=root/'.github/hooks/ai-receipt.json';path.parent.mkdir(parents=True)
            # Construct an outdated legacy-format config referencing a stale `old-path` and deprecated `userPromptTransformed` / `transform` command.
            original=json.dumps({'version':1,'hooks':{'userPromptTransformed':[{'type':'command','powershell':'old-path hook.py transform modern','bash':'old-path hook.py transform modern'}]}})
            # Write the outdated ai-receipt.json and an unrelated sibling file other.json to confirm other files are never overwritten.
            path.write_text(original);other=path.with_name('other.json');other.write_text('{}')
            # Run install with replace=True to upgrade the workspace hook config to the current repository's hook.py path.
            result=install(root,transform=True,explicit_mode=True,replace=True)
            # Parse the newly written hook configuration JSON so we can inspect its structure.
            cfg=json.loads(result.read_text())
            # Confirm the modern hook key was migrated to 'userPromptSubmitted'.
            self.assertIn('userPromptSubmitted',cfg['hooks'])
            # Confirm the PowerShell hook command uses the modern 'reuse_prompt modern' subcommand.
            self.assertIn('reuse_prompt modern',cfg['hooks']['userPromptSubmitted'][0]['powershell'])
            # Confirm the PowerShell command points to the actual integration/hook.py file in this repository.
            self.assertIn(str(ROOT/'integration/hook.py'),cfg['hooks']['userPromptSubmitted'][0]['powershell'])
            # Confirm all references to the stale 'old-path' have been removed from the updated config file.
            self.assertNotIn('old-path',result.read_text())
            # Confirm the original config content was preserved verbatim in a timestamped backup file.
            self.assertEqual(next(path.parent.glob('ai-receipt.json.backup-*')).read_text(),original)
            # Confirm the unrelated sibling file other.json remained completely unchanged.
            self.assertEqual(other.read_text(),'{}')
            # Re-run install with the exact same options to verify idempotency (returns the same path without creating extra backups).
            self.assertEqual(install(root,transform=True,explicit_mode=True,replace=True),result)
            # Confirm only 1 backup file exists, proving a second identical install did not create a redundant backup.
            self.assertEqual(len(list(path.parent.glob('ai-receipt.json.backup-*'))),1)
    # Verify that repair() returns None when no hook file exists, and preserves both legacy harness format and disableAllHooks when repairing.
    def test_repair_preserves_existing_harness_and_disable_flag(self):
        # Create an isolated temporary workspace for the repair test.
        with tempfile.TemporaryDirectory() as tmp:
            # Confirm repair() returns None on an empty workspace that has no hook configuration yet.
            root=Path(tmp); self.assertIsNone(repair(root))
            # Install a legacy-mode hook config in the temporary workspace.
            path=install(root,legacy=True,explicit_mode=True)
            # Read the installed config and manually enable the user's `disableAllHooks` preference flag.
            cfg=json.loads(path.read_text());cfg['disableAllHooks']=True
            # Save the modified config containing `disableAllHooks: true` back to disk.
            path.write_text(json.dumps(cfg))
            # Run repair() on the workspace and parse the resulting JSON file.
            repaired=json.loads(repair(root).read_text())
            # Confirm repair() kept `disableAllHooks=True` intact rather than resetting the user's preference.
            self.assertTrue(repaired['disableAllHooks'])
            # Confirm repair() preserved the legacy 'UserPromptSubmit' hook registration.
            self.assertIn('UserPromptSubmit',repaired['hooks'])
            # Confirm repair() did not accidentally switch the config to modern 'userPromptSubmitted' keys.
            self.assertNotIn('userPromptSubmitted',repaired['hooks'])
    # Verify that installing in legacy mode registers both UserPromptSubmit and Stop hooks with the legacy prompt command.
    def test_legacy_registration(self):
        # Create a fresh temporary workspace to test legacy hook installation.
        with tempfile.TemporaryDirectory() as tmp:
            # Install the legacy hook configuration and parse the generated JSON.
            cfg=json.loads(install(tmp,legacy=True,explicit_mode=True).read_text())
            # Confirm both 'UserPromptSubmit' and 'Stop' lifecycle hooks are registered.
            self.assertIn('UserPromptSubmit',cfg['hooks']);self.assertIn('Stop',cfg['hooks'])
            # Confirm the PowerShell command invokes hook.py with 'prompt legacy'.
            self.assertIn('prompt legacy',cfg['hooks']['UserPromptSubmit'][0]['powershell'])
    # Verify that source Python files in integration/ are byte-for-byte identical to the copies in vscode-extension/, the .vsix archive, and the portable zip.
    def test_all_client_copies_identical(self):
        # Point to the canonical source integration/ folder and the unpacked vscode-extension/runtime/ folder.
        source=ROOT/'integration';runtime=ROOT/'vscode-extension/runtime'
        # Open both the packaged VS Code .vsix archive and the portable setup template zip for byte comparison.
        with zipfile.ZipFile(ROOT/'backend/downloads/ai-receipt-connect.vsix') as v, zipfile.ZipFile(ROOT/'backend/downloads/portable-setup-template.zip') as p:
            # Walk every Python file under integration/.
            for f in source.rglob('*.py'):
                # Skip developer probe and test helper scripts that are intentionally not shipped in client bundles.
                if f.name.startswith(('probe_','test_')):continue
                # Compute the POSIX relative path inside integration/ and read the canonical source bytes.
                rel=f.relative_to(source).as_posix();data=f.read_bytes()
                # Verify the unpacked VS Code extension runtime copy matches the source bytes.
                self.assertEqual((runtime/rel).read_bytes(),data,rel)
                # Verify the file inside the .vsix package under extension/runtime/ matches the source bytes.
                self.assertEqual(v.read('extension/runtime/'+rel),data,rel)
                # Verify the file inside the portable setup template zip under runtime/ matches the source bytes.
                self.assertEqual(p.read('runtime/'+rel),data,rel)
        # Read the extension version from vscode-extension/package.json so we can locate the root versioned .vsix file.
        version=json.loads((ROOT/'vscode-extension/package.json').read_text())['version']
        # Confirm the root-level versioned .vsix matches the download copy served by backend/downloads/ai-receipt-connect.vsix.
        self.assertEqual((ROOT/f'ai-receipt-connect-{version}.vsix').read_bytes(),(ROOT/'backend/downloads/ai-receipt-connect.vsix').read_bytes())
# Allow running this test suite directly as a standalone Python script.
if __name__=='__main__':unittest.main()
