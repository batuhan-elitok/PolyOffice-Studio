"""Offline npm-layout fixtures; no executable or model is launched."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from polyoffice.cli_runtime import windows_native, executable
from polyoffice.live_runtime import LiveBlocked

X64='x86_64-pc-windows-msvc'
ARM64='aarch64-pc-windows-msvc'

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'npm prefix with spaces'
        self.scope=self.root/'node_modules'/'@openai'

    def fixture(self, relative):
        p=self.scope/relative
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(b'fixture, not executable')
        return str(p.resolve())

    def test_current_nested_platform_package(self):
        expected=self.fixture(f'codex/node_modules/@openai/codex-win32-x64/vendor/{X64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root],'AMD64'),expected)

    def test_current_hoisted_platform_package(self):
        expected=self.fixture(f'codex-win32-x64/vendor/{X64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root],'x64'),expected)

    def test_legacy_nested_package(self):
        expected=self.fixture(f'codex/node_modules/@openai/codex-win32-x64/vendor/{X64}/codex/codex.exe')
        self.assertEqual(windows_native([self.root],'x86_64'),expected)

    def test_legacy_bundled_package(self):
        expected=self.fixture(f'codex/vendor/{X64}/codex/codex.exe')
        self.assertEqual(windows_native([self.root],'AMD64'),expected)

    def test_bundled_current_bin(self):
        expected=self.fixture(f'codex/vendor/{X64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root],'AMD64'),expected)

    def test_current_preferred_to_legacy(self):
        self.fixture(f'codex/node_modules/@openai/codex-win32-x64/vendor/{X64}/codex/codex.exe')
        expected=self.fixture(f'codex/node_modules/@openai/codex-win32-x64/vendor/{X64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root],'AMD64'),expected)

    def test_arm64_not_x64(self):
        self.fixture(f'codex-win32-x64/vendor/{X64}/bin/codex.exe')
        expected=self.fixture(f'codex-win32-arm64/vendor/{ARM64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root],'ARM64'),expected)

    def test_missing_or_wrong_architecture(self):
        self.fixture(f'codex-win32-arm64/vendor/{ARM64}/bin/codex.exe')
        self.assertIsNone(windows_native([self.root],'AMD64'))
        self.assertIsNone(windows_native([self.root],'unsupported'))

    def test_no_arbitrary_shims_or_directories(self):
        (self.scope/f'codex-win32-x64/vendor/{X64}/bin/codex.exe').mkdir(parents=True)
        self.fixture(f'codex-win32-x64/vendor/{X64}/bin/codex.cmd')
        self.assertIsNone(windows_native([self.root],'AMD64'))

    def test_second_prefix_checked(self):
        expected=self.fixture(f'codex-win32-x64/vendor/{X64}/bin/codex.exe')
        self.assertEqual(windows_native([self.root/'missing',self.root],'AMD64'),expected)

    def test_native_on_path(self):
        path=self.fixture('standalone/codex.exe')
        with patch('polyoffice.cli_runtime.shutil.which',return_value=path):
            self.assertEqual(executable(),path)

    def test_missing_cli(self):
        import os
        with patch('polyoffice.cli_runtime.shutil.which',return_value=None), patch.dict(os.environ,{'APPDATA':'','NPM_CONFIG_PREFIX':''}):
            with self.assertRaises(LiveBlocked):executable()
