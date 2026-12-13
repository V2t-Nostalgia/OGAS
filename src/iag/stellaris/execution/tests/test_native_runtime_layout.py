from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
RUNTIME_ROOT = ROOT / "services" / "stellaris_native_runtime"


class NativeRuntimeLayoutTests(unittest.TestCase):
    def test_action_sources_are_auto_built_and_self_registered(self) -> None:
        cmake = (RUNTIME_ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        registry = (RUNTIME_ROOT / "actions" / "action_registry.cpp").read_text(
            encoding="utf-8"
        )
        self.assertIn("GLOB IAG_NATIVE_RUNTIME_ACTION_SOURCES", cmake)
        self.assertIn("CONFIGURE_DEPENDS", cmake)
        self.assertIn("${IAG_NATIVE_RUNTIME_ACTION_SOURCES}", cmake)
        action_sources = sorted(
            path
            for path in (RUNTIME_ROOT / "actions").glob("*.cpp")
            if path.name != "action_registry.cpp"
        )
        self.assertTrue(action_sources)
        for source in action_sources:
            content = source.read_text(encoding="utf-8")
            if source.name == "capture_action.cpp":
                self.assertIn("ParseCaptureAction", content)
                continue
            if source.name == "captured_actions.cpp":
                generated = (
                    RUNTIME_ROOT / "actions" / "generated_capture_actions.inc"
                ).read_text(encoding="ascii")
                content += generated
            self.assertIn("ActionRegistration", content, msg=source.name)
            self.assertIn(".application_id", content, msg=source.name)
            self.assertIn(".parameters", content, msg=source.name)
            self.assertNotIn(f'#include "{source.stem}.h"', registry)
        self.assertNotIn("AttackFleetDescriptor", registry)
        self.assertNotIn("MoveFleetDescriptor", registry)
        self.assertNotIn("StopResearchDescriptor", registry)

    def test_capture_actions_are_regenerated_from_reviewed_fixtures(self) -> None:
        generator = (
            RUNTIME_ROOT / "tools" / "generate_capture_actions.py"
        )
        completed = subprocess.run(
            [sys.executable, str(generator), "--check"],
            cwd=ROOT,
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(
            completed.returncode,
            0,
            msg=completed.stdout + completed.stderr,
        )

    def test_version_profiles_are_explicit_build_inputs(self) -> None:
        cmake = (RUNTIME_ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        active_profiles = (
            "stellaris_4_5_2.cpp",
            "stellaris_4_5_2_windows.cpp",
            "stellaris_4_5_4.cpp",
            "stellaris_4_5_4_windows.cpp",
        )
        historical_profiles = (
            "stellaris_4_4_6.cpp",
            "stellaris_4_4_6_windows.cpp",
        )
        for profile in active_profiles:
            self.assertIn(f"versions/{profile}", cmake)
        for profile in historical_profiles:
            self.assertNotIn(f"versions/{profile}", cmake)

        verifier = RUNTIME_ROOT / "tools" / "version_profile" / "verify_binary.py"
        self.assertTrue(verifier.is_file())
        for version, platform in (
            ("4_5_2", "linux"), ("4_5_2", "windows"),
            ("4_5_4", "linux"), ("4_5_4", "windows"),
        ):
            manifest_path = (
                RUNTIME_ROOT
                / "versions"
                / "manifests"
                / f"stellaris_{version}_{platform}.json"
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], 1)
            self.assertFalse(manifest["legacy_capture_templates_enabled"])
            self.assertTrue(manifest["anchors"])

        injector = (
            RUNTIME_ROOT / "tools" / "inject_runtime.py"
        ).read_text(encoding="utf-8")
        self.assertIn("verify_exact_binary", injector)
        self.assertIn("stellaris_4_5_2_linux.json", injector)
        self.assertNotIn("c6969e60fd81d738948222a94c0b5a0841abbffc", injector)

    def test_windows_builder_discovers_actions_and_packages_runtime(self) -> None:
        builder = (
            ROOT / "scripts" / "build" / "Build-StellarisNativeRuntime.ps1"
        ).read_text(encoding="utf-8")
        agent_builder = (
            ROOT / "scripts" / "build" / "Build-IAGWindowsAgent.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn('tools/version_profile/verify_binary.py', builder)
        self.assertIn('-DIAG_NATIVE_RUNTIME_BUILD_TESTS=ON', builder)
        self.assertIn("iag_native_runtime_action_contract_test", builder)
        self.assertIn("_internal\\native_runtime", agent_builder)

    @unittest.skipUnless(os.name == "nt", "Windows PE packager uses Windows PowerShell")
    def test_windows_packager_refuses_unknown_pe_without_producing_artifacts(self) -> None:
        builder = ROOT / "scripts" / "build" / "Build-StellarisNativeRuntime.ps1"
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "dist"
            build = Path(temporary) / "build"
            result = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                    "Bypass", "-File", str(builder), "-StellarisExe", sys.executable,
                    "-OutputRoot", str(output), "-BuildRoot", str(build),
                ],
                capture_output=True, text=True, errors="replace", timeout=30,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("No unique supported Windows Stellaris PE matches SHA-256", result.stderr)
            self.assertFalse(output.exists())
            self.assertFalse(build.exists())

    def test_external_action_example_uses_etc_and_declares_parameters(self) -> None:
        example = (
            RUNTIME_ROOT / "examples" / "example_action.cpp.example"
        ).read_text(encoding="utf-8")
        self.assertIn('.application_id = "etc"', example)
        self.assertIn("ActionParameterDescriptor", example)
        self.assertIn("ActionRegistration", example)

    def test_runtime_core_contains_no_action_specific_implementation(self) -> None:
        core = (RUNTIME_ROOT / "runtime.cpp").read_text(encoding="utf-8")
        for private_detail in (
            "move_fleet",
            "stop_research",
            "CFleetFlyToCoordinatesCommand",
            "CCancelResearchCommand",
        ):
            self.assertNotIn(private_detail, core)

    def test_only_common_game_api_submits_native_commands(self) -> None:
        game_api = (RUNTIME_ROOT / "game_api.cpp").read_text(encoding="utf-8")
        self.assertIn("GameApi::PostCommand", game_api)
        for source in (RUNTIME_ROOT / "actions").glob("*.cpp"):
            content = source.read_text(encoding="utf-8")
            self.assertNotIn("PostCommandToSession", content)
            self.assertNotIn(".PostCommand(", content)


if __name__ == "__main__":
    unittest.main()
