"""Offline installer tests. All launchctl, curl and tailscale calls are intercepted."""
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


class InstallerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.state = self.root / "state"
        for directory in (self.repo / "deploy/tailscale", self.repo / "backend",
                          self.repo / "frontend/dist", self.home, self.bin, self.state):
            directory.mkdir(parents=True)
        for name in ("install-darwin.sh", "uninstall-darwin.sh"):
            shutil.copy2(SOURCE / name, self.repo / "deploy/tailscale" / name)
        self.frontend = self.repo / "frontend/dist"
        (self.frontend / "assets").mkdir()
        (self.frontend / "index.html").write_text(
            '<script type="module" src="/assets/index.js"></script>'
            '<link rel="stylesheet" href="./assets/index.css">')
        (self.frontend / "assets/index.js").write_text("document.title = 'Radar';")
        (self.frontend / "assets/index.css").write_text("body { margin: 0; }")
        self.script = self.repo / "deploy/tailscale/install-darwin.sh"
        self.plists = self.home / "Library/LaunchAgents"
        self.plists.mkdir(parents=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.executable("launchctl", f"""#!{sys.executable}
import os, plistlib, sys
from pathlib import Path
state = Path(os.environ['MOCK_STATE'])
args = sys.argv[1:]
with (state / 'calls').open('a') as stream:
    stream.write(' '.join(args) + '\\n')
command = args[0]
if command == 'bootstrap':
    path = Path(args[2])
    with path.open('rb') as stream:
        label = plistlib.load(stream)['Label']
    (state / label).write_text(str(path))
elif command in ('print', 'bootout'):
    label = args[1].rsplit('/', 1)[-1]
    record = state / label
    if not record.exists():
        sys.exit(1)
    if command == 'print':
        print('path = ' + record.read_text())
        print('state = running')
    else:
        record.unlink()
elif command != 'enable':
    sys.exit(2)
""")
        self.executable("curl", "#!/bin/sh\nexit 0\n")
        self.executable("sleep", "#!/bin/sh\nexit 0\n")
        self.executable("tailscale", "#!/bin/sh\necho 100.79.185.58\n")
        # Only the simulated tailnet bind is bypassed. No real services are launched.
        self.executable("python-wrapper", f"""#!/bin/bash
if [[ $# == 4 && $1 == - && $2 == 100.79.185.58 ]]; then
    cat >/dev/null
    exit 0
fi
exec "{sys.executable}" "$@"
""")
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(self.bin) + ":/usr/bin:/bin",
                        PYTHON=str(self.bin / "python-wrapper"), MOCK_STATE=str(self.state),
                        RADAR_PORT=str(self.port))
        for key in ("RADAR_DATA", "RADAR_LABEL", "RADAR_TS_IP", "RADAR_COLLECTOR_ENV"):
            self.env.pop(key, None)

    def executable(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def run_script(self, *args, success=True):
        result = subprocess.run([str(self.script), *args], env=self.env, text=True,
                                capture_output=True, timeout=30)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def job(self, label):
        with (self.plists / (label + ".plist")).open("rb") as stream:
            return plistlib.load(stream)

    def test_full_repeat_and_uninstall(self):
        self.run_script()
        self.run_script()
        collector = self.job("com.macroradar.collector")
        local = self.job("com.macroradar.loopback-http")
        tail = self.job("com.macroradar.tailnet-http")
        data = str(self.repo / "backend/var")
        for job in (collector, local, tail):
            self.assertEqual(job["EnvironmentVariables"]["RADAR_DATA"], data)
        self.assertEqual(collector["ProgramArguments"][-1], data)
        self.assertIn("collect --recover-history", collector["ProgramArguments"][2])
        self.assertEqual(collector["ExitTimeOut"], 30)
        self.assertIn("127.0.0.1", local["ProgramArguments"])
        self.assertIn("100.79.185.58", tail["ProgramArguments"])
        result = subprocess.run([str(self.script.with_name("uninstall-darwin.sh"))],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.plists.iterdir()), [])

    def test_recover_preserves_legacy_tailnet(self):
        label = "com.macroradar.tailnet-http"
        path = self.plists / (label + ".plist")
        legacy = {"Label": label, "WorkingDirectory": str(self.repo / "backend"),
                  "ProgramArguments": [sys.executable, "-m", "radar", "serve",
                                       "--host", "100.79.185.58", "--port", str(self.port)],
                  "EnvironmentVariables": {"RADAR_DATA": str(self.repo / "backend/var")}}
        path.write_bytes(plistlib.dumps(legacy))
        (self.state / label).write_text(str(path))
        before = path.read_bytes()
        self.run_script("--recover")
        self.assertEqual(path.read_bytes(), before)
        calls = (self.state / "calls").read_text()
        self.assertNotIn("bootout gui/" + str(os.getuid()) + "/" + label, calls)
        self.env["RADAR_DATA"] = str(self.root / "other")
        result = self.run_script("--recover", success=False)
        self.assertIn("data/port differs", result.stderr)
        result = self.run_script("--collector-only", success=False)
        self.assertIn("HTTP data differs", result.stderr)

    def test_foreign_label_is_preserved(self):
        label = "com.macroradar.collector"
        path = self.plists / (label + ".plist")
        path.write_bytes(plistlib.dumps({"Label": label, "ProgramArguments": ["/bin/sleep"]}))
        (self.state / label).write_text(str(path))
        result = self.run_script("--collector-only", success=False)
        self.assertIn("unrecognized LaunchAgent", result.stderr)
        self.assertTrue((self.state / label).exists())

    def test_occupied_new_port_preserves_loaded_jobs(self):
        self.run_script()
        before = {path.name: path.read_bytes() for path in self.plists.iterdir()}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.env["RADAR_PORT"] = str(sock.getsockname()[1])
            result = self.run_script(success=False)
        self.assertIn("is unavailable", result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in self.plists.iterdir()}, before)
        for name in before:
            self.assertTrue((self.state / Path(name).stem).exists())

    def test_missing_frontend_entry_preserves_loaded_jobs(self):
        self.run_script()
        before = {path.name: path.read_bytes() for path in self.plists.iterdir()}
        (self.frontend / "assets/index.js").unlink()

        result = self.run_script(success=False)

        self.assertIn("missing or invalid frontend asset: /assets/index.js", result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in self.plists.iterdir()}, before)
        self.assertTrue(all((self.state / Path(name).stem).exists() for name in before))

    def test_failed_readiness_restores_all_replaced_jobs(self):
        self.run_script()
        before = {path.name: path.read_bytes() for path in self.plists.iterdir()}
        self.env["RADAR_DATA"] = str(self.root / "replacement")
        self.executable("curl", '#!/bin/sh\ncase "$*" in *127.0.0.1*/api/v1/macro) exit 1;; esac\nexit 0\n')
        result = self.run_script(success=False)
        self.assertIn("did not become healthy", result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in self.plists.iterdir()}, before)
        for name in before:
            self.assertTrue((self.state / Path(name).stem).exists())


    def test_missing_served_asset_rolls_back_despite_ready_html_and_api(self):
        self.run_script()
        before = {path.name: path.read_bytes() for path in self.plists.iterdir()}
        self.executable("curl", '#!/bin/sh\ncase "$*" in */assets/index.js) exit 22;; esac\nexit 0\n')

        result = self.run_script(success=False)

        self.assertIn("did not become healthy", result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in self.plists.iterdir()}, before)
        self.assertTrue(all((self.state / Path(name).stem).exists() for name in before))


if __name__ == "__main__":
    unittest.main()
