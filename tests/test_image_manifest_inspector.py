#!/usr/bin/env python3
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "scripts" / "inspect_image_manifest.sh"
IMAGE = "docker.io/eceasy/cli-proxy-api:v7.3.4"
RATE_LIMIT = (
    "ERROR: failed to authorize: failed to fetch oauth token: "
    "unexpected status from POST request to https://auth.docker.io/token: "
    "429 Too Many Requests"
)


class ImageManifestInspectorTests(unittest.TestCase):
    def run_inspector(self, mode: str):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            docker = fake_bin / "docker"
            docker.write_text(
                "#!/bin/sh\n"
                "IFS= read -r mode < \"$FAKE_INSPECT_MODES\"\n"
                "sed '1d' \"$FAKE_INSPECT_MODES\" > \"$FAKE_INSPECT_MODES.next\"\n"
                "mv \"$FAKE_INSPECT_MODES.next\" \"$FAKE_INSPECT_MODES\"\n"
                "case \"$mode\" in\n"
                "  ready) printf '%s' '{\"schemaVersion\":2}' ;;\n"
                f"  missing) printf '%s\\n' 'ERROR: {IMAGE}: not found' >&2; exit 1 ;;\n"
                f"  limited) printf 'partial'; printf '%s\\n' '{RATE_LIMIT}' >&2; exit 1 ;;\n"
                "  unexpected) printf '%s\\n' 'ERROR: registry authentication failed' >&2; exit 23 ;;\n"
                "  empty) exit 0 ;;\n"
                "  *) exit 99 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
            sleep = fake_bin / "sleep"
            sleep.write_text("#!/bin/sh\nprintf '%s\\n' \"$1\" >> \"$FAKE_SLEEP_LOG\"\n", encoding="utf-8")
            sleep.chmod(sleep.stat().st_mode | stat.S_IXUSR)
            modes = root / "modes"
            modes.write_text(mode.replace(",", "\n") + "\n", encoding="utf-8")
            sleep_log = root / "sleep.log"
            sleep_log.touch()
            output = root / "manifest.json"
            environment = os.environ.copy()
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
            environment["FAKE_INSPECT_MODES"] = str(modes)
            environment["FAKE_SLEEP_LOG"] = str(sleep_log)
            result = subprocess.run(
                ["sh", str(INSPECTOR), IMAGE, str(output)],
                text=True,
                capture_output=True,
                env=environment,
                check=False,
            )
            return result, output.read_text(encoding="utf-8"), sleep_log.read_text().splitlines()

    def test_ready_manifest_is_retained(self) -> None:
        result, manifest, delays = self.run_inspector("ready")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "ready\n")
        self.assertEqual(manifest, '{"schemaVersion":2}')
        self.assertEqual(delays, [])

    def test_exact_not_found_is_a_visible_defer(self) -> None:
        result, manifest, delays = self.run_inspector("missing")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "defer:image-not-ready\n")
        self.assertEqual(manifest, "")
        self.assertIn(f"ERROR: {IMAGE}: not found", result.stderr)
        self.assertEqual(delays, [])

    def test_unexpected_inspect_error_still_fails(self) -> None:
        result, _, delays = self.run_inspector("unexpected")
        self.assertEqual(result.returncode, 23)
        self.assertEqual(result.stdout, "")
        self.assertIn("registry authentication failed", result.stderr)
        self.assertEqual(delays, [])

    def test_empty_success_still_fails(self) -> None:
        result, _, _ = self.run_inspector("empty")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty manifest", result.stderr)

    def test_rate_limit_retries_and_uses_the_successful_manifest(self) -> None:
        result, manifest, delays = self.run_inspector("limited,ready")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "ready\n")
        self.assertEqual(manifest, '{"schemaVersion":2}')
        self.assertEqual(delays, ["5"])

    def test_persistent_rate_limit_defers_and_clears_partial_manifest(self) -> None:
        result, manifest, delays = self.run_inspector("limited,limited,limited")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "defer:image-rate-limited\n")
        self.assertEqual(manifest, "")
        self.assertEqual(delays, ["5", "15"])

    def test_unexpected_error_during_retry_still_fails(self) -> None:
        result, manifest, delays = self.run_inspector("limited,unexpected")
        self.assertEqual(result.returncode, 23)
        self.assertEqual(result.stdout, "")
        self.assertEqual(manifest, "")
        self.assertEqual(delays, ["5"])
