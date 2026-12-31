"""Synthetic sign-in events. Never launch a browser or access the real wallet."""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

import broker
import worker

HOST = "urn:uuid:bed01a00-0000-4000-9000-000000000001"
REG = dict(client_id="oaiapp_fake", sub="test-subject")
SAVED = dict(REG, host_id=HOST)
SESSION = dict(REG, access_token="TEST-ACCESS-ONLY", refresh_token="TEST-REFRESH-ONLY")


def fake_url(saved=False, **changes):
    fields = dict(client_id=REG["client_id"] if saved else "dynamic_agent_client",
                  ext_agent_host_id=HOST, response_type="code", scope=broker.SCOPE,
                  resource="https://api.openai.com/v1", code_challenge_method="S256",
                  redirect_uri="http://127.0.0.1:45000/auth/callback",
                  state="s"*43, code_challenge="c"*43, nonce="n"*43)
    if not saved:
        fields["agent_name_hint"] = "Freefall Isolated"
    fields.update(changes)
    return "https://auth.openai.com/api/accounts/authorize?" + urlencode(fields)


def child(*events):
    proc = MagicMock()
    proc.stdout = io.BytesIO(b"".join(json.dumps(e).encode() + b"\n" for e in events))
    proc.stdin = io.BytesIO()
    return proc


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.wallet = self.enterContext(patch.object(broker, "Wallet")).return_value
        self.wallet.read.return_value = {"host_id": HOST}
        self.browser = self.enterContext(patch("broker.subprocess.run"))
        self.browser.return_value.returncode = 0
        self.out = self.enterContext(redirect_stdout(io.StringIO()))

    def test_first_login_saves_only_approved_fields(self):
        self.wallet.read.return_value = None
        proc = child({"url": fake_url()}, {"registration": REG}, {"models": 2})
        with patch("broker.uuid.uuid4", return_value=broker.uuid.UUID(HOST)):
            broker.online(proc, "--login")
        self.assertEqual([c.args[0] for c in self.wallet.write.call_args_list],
                         [{"host_id": HOST}, SAVED])
        self.assertEqual(self.browser.call_args.args[0], ["/usr/bin/xdg-open", fake_url()])
        self.assertEqual([json.loads(line) for line in proc.stdin.getvalue().splitlines()],
                         [{"host_id": HOST}, {"catalog": True}])
        self.assertNotIn(HOST, self.out.getvalue())

    def test_one_question_requires_new_browser_auth(self):
        self.wallet.read.return_value = SAVED
        proc = child({"url": fake_url(True)}, {"registration": REG}, {"answer": "A"})
        with patch("builtins.input", return_value="Question?"):
            broker.online(proc, "--ask")
        self.browser.assert_called_once()
        self.wallet.write.assert_not_called()
        self.assertEqual([json.loads(l) for l in proc.stdin.getvalue().splitlines()],
                         [SAVED, {"question": "Question?"}])
        self.assertTrue(self.out.getvalue().endswith("A\n"))

    def test_rejects_swaps_unexpected_secrets_and_terminal_control(self):
        self.wallet.read.return_value = SAVED
        for record in (dict(REG, sub="different"), dict(REG, client_id="oaiapp_other"),
                       dict(REG, token="synthetic"), {"sub": "only"}, dict(REG, sub="\n")):
            proc = child({"url": fake_url(True)}, {"registration": record})
            with self.assertRaises(broker.BrokerError):
                broker.online(proc, "--login")
        self.wallet.write.assert_not_called()
        proc = child({"url": fake_url(True)}, {"registration": REG}, {"answer": "\033[2J"})
        with patch("builtins.input", return_value="anything"), self.assertRaises(broker.BrokerError):
            broker.online(proc, "--ask")
        self.assertNotIn("\033", self.out.getvalue())

    def test_browser_origin_scope_and_callback_are_fixed(self):
        url = fake_url()
        for value in (url.replace("auth.openai.com", "auth.openai.com@other.invalid"),
                      url.replace("https:", "http:"), url + "&state=duplicate",
                      url + "#frag", url + "&unexpected=1", fake_url(scope="offline_access"),
                      fake_url(redirect_uri="http://localhost:4000/auth/callback"),
                      fake_url(client_id="oaiapp_unexpected"), fake_url(state="bad"),
                      fake_url(code_challenge_method="plain"), "file:///tmp/example"):
            with self.assertRaises((broker.BrokerError, ValueError)):
                broker.open_browser(value, {"host_id": HOST})
        self.browser.assert_not_called()

    def test_no_implicit_modes_or_piped_prompts(self):
        with patch("broker.worker") as start, patch("broker.sys.stdin.isatty", return_value=False):
            broker.run([])
            for args in (["--ask"], ["--login", "--demo"], ["--bar"], ["--account", "default"],
                         ["--update"], ["--trace"], ["--token", "test"]):
                with self.assertRaises(broker.BrokerError):
                    broker.run(args)
            start.assert_not_called()
            self.wallet.read.assert_not_called()
            self.browser.assert_not_called()

    def test_forget_keeps_host_id(self):
        self.wallet.read.return_value = SAVED
        with patch("broker.worker") as start:
            broker.run(["--forget-registration"])
            self.wallet.write.assert_called_once_with({"host_id": HOST})
            start.assert_not_called()
            self.browser.assert_not_called()

    def test_worker_never_serializes_bearer(self):
        with (patch.object(worker, "check"), patch.object(worker, "receive",
              side_effect=[SAVED, {"catalog": True}]),
              patch.object(worker.identity, "login", return_value=SESSION),
              patch.object(worker.plan, "count_models", return_value=2)):
            worker.run("--login")
        self.assertEqual([json.loads(l) for l in self.out.getvalue().splitlines()],
                         [{"registration": REG}, {"models": 2}])

    def test_failure_cannot_send_prompt_or_overwrite(self):
        proc = child({"url": fake_url()}, {"error": "login"})
        with self.assertRaises(broker.BrokerError):
            broker.online(proc, "--ask")
        self.wallet.write.assert_not_called()
        self.assertEqual(len(proc.stdin.getvalue().splitlines()), 1)
