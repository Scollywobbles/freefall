"""Real Linux isolation checks using a temporary synthetic home and worker."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import sandbox


class Boundary(unittest.TestCase):
    def test_real_worker_offline_diagnostics(self):
        with sandbox.worker("--doctor") as proc:
            output, _ = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 0, "Required isolation unavailable")
            self.assertEqual(json.loads(output), {"offline": True})

    def test_same_file_boundary_in_login_and_diagnostic_workers(self):
        # The fixture attempts to observe only temporary synthetic markers.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = root / ".codex" / "auth.json"
            secret.parent.mkdir()
            secret.write_text("synthetic-only")
            (root / "identity.py").touch()
            (root / "plan.py").touch()
            (root / "worker.py").write_text(f"""
import os, socket, ssl, sys
assert not os.path.exists({str(secret)!r})
assert not os.path.exists('/run') and not os.path.exists('/home')
assert not os.path.exists('/app/wallet.py')
assert not os.path.exists('/app/broker.py')
assert not set(os.environ) & {{'CODEX_HOME','FREEFALL_ACCESS_TOKEN','OPENAI_API_KEY',
    'DBUS_SESSION_BUS_ADDRESS','WAYLAND_DISPLAY','PYTHONPATH','SSLKEYLOGFILE','HTTPS_PROXY'}}
assert os.environ['HOME'] == '/tmp/home' and not os.listdir('/tmp/home')
assert b'synthetic-only' not in open('/proc/self/environ','rb').read()
for family in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
    permitted = sys.argv[1] in ('--login', '--ask') and family != socket.AF_UNIX
    try:
        with socket.socket(family, socket.SOCK_STREAM):
            assert permitted is True
    except PermissionError:
        assert permitted is False
if sys.argv[1] in ('--login', '--ask'):
    assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0
print('passed')
""")
            env = dict(HOME=directory, CODEX_HOME=str(secret.parent), FREEFALL_ACCESS_TOKEN="synthetic-only",
                       OPENAI_API_KEY="synthetic-only", WAYLAND_DISPLAY="synthetic-only",
                       DBUS_SESSION_BUS_ADDRESS="synthetic-only", HTTPS_PROXY="synthetic-only",
                       SSLKEYLOGFILE="synthetic-only", PYTHONPATH="synthetic-only")
            with patch.object(sandbox, "HERE", root), patch.dict(os.environ, env):
                for mode in ("--doctor", "--login", "--ask"):
                    with self.subTest(mode=mode), sandbox.worker(mode) as proc:
                        output, _ = proc.communicate(timeout=15)
                        self.assertEqual((proc.returncode, output), (0, b"passed\n"))
            self.assertEqual(secret.read_text(), "synthetic-only")

    def test_real_callback_denial_stays_local(self):
        # No browser, wallet, external request or real account. The synthetic
        # rejection must end the attempt before any code exchange.
        with sandbox.worker("--login") as proc:
            proc.stdin.write(b'{"host_id":"urn:uuid:bed01a00-0000-4000-9000-000000000001"}\n')
            proc.stdin.flush()
            line = proc.stdout.readline()
            self.assertTrue(line)
            params = parse_qs(urlsplit(json.loads(line)["url"]).query)
            callback = urlsplit(params["redirect_uri"][0])
            self.assertEqual(callback.hostname, "127.0.0.1")
            self.assertEqual(callback.path, "/auth/callback")
            denial = urlencode({"state": params["state"][0], "error": "access_denied"})
            conn = http.client.HTTPConnection("127.0.0.1", callback.port, timeout=5)
            try:
                conn.request("GET", callback.path + "?" + denial)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertNotIn(denial.encode(), response.read())
            finally:
                conn.close()
            result, _ = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(json.loads(result), {"error": "login"})

    def test_no_unsandboxed_fallback(self):
        with patch("sandbox.subprocess.Popen", side_effect=FileNotFoundError) as popen:
            with self.assertRaises(FileNotFoundError):
                sandbox.worker("--login")
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0][0], "/usr/bin/bwrap")

    def test_executable_and_legacy_environment(self):
        for mode in ("--doctor", "--probe"):
            result = subprocess.run(
                [sandbox.HERE.parent / "freefall-isolated", mode], timeout=15, capture_output=True,
                env={"CODEX_HOME": "synthetic-only", "FREEFALL_ACCESS_TOKEN": "synthetic-only"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"Worker checks passed", result.stdout)
            self.assertNotIn(b"synthetic-only", result.stdout + result.stderr)
