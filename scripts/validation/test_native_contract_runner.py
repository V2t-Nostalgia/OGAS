import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class NativeContractRunnerTests(unittest.TestCase):
    @staticmethod
    def load_runner():
        path = Path(__file__).with_name("run_native_contract_tests.py")
        spec = importlib.util.spec_from_file_location("native_contract_runner_test_target", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_ci_invokes_pytest_for_both_native_trees_and_keeps_failure(self):
        runner = self.load_runner()
        invoke = Mock(return_value=1)
        with patch.dict(sys.modules, pytest=SimpleNamespace(main=invoke)), patch.object(sys, "path", list(sys.path)):
            self.assertEqual(runner.main(["--quiet"]), 1)
        args = invoke.call_args.args[0]
        self.assertIn("--import-mode=importlib", args)
        self.assertIn("-q", args)
        for relative in runner.TEST_DIRECTORIES:
            self.assertIn(str(runner.ROOT / relative), args)
        workflow = (runner.ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("python scripts/validation/run_native_contract_tests.py --quiet", workflow)

    def test_wire_fixture_is_explicit_and_missing_file_is_not_a_skip(self):
        runner = self.load_runner()
        invoke = Mock(return_value=0)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=False):
            fixture = Path(directory) / "native-fixture"
            with patch.dict(sys.modules, pytest=SimpleNamespace(main=invoke)), patch.object(sys, "path", list(sys.path)):
                with self.assertRaises(SystemExit) as raised:
                    runner.main(["--wire-fixture", str(fixture)])
                self.assertEqual(raised.exception.code, 2)
                invoke.assert_not_called()
                fixture.touch()
                self.assertEqual(runner.main(["--wire-fixture", str(fixture)]), 0)
                self.assertEqual(os.environ["IAG_CONSTRAINT_CODEC_TEST_EXE"], str(fixture.resolve()))
