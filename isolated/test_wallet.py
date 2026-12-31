"""Synthetic data and mocked helpers only. No D-Bus or KWallet required."""

import os
import subprocess
import unittest
from unittest.mock import patch

from wallet import Wallet, WalletError


def reply(code=0, data=b""):
    return subprocess.CompletedProcess((), code, data)


UNKNOWN = reply(4, b"Failed to read entry FreefallIsolated-v1 value from the kdewallet wallet.\n")


class WalletTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch("wallet.subprocess.run"))
        self.enterContext(patch.dict(os.environ, {"UNRELATED_SECRET": "excluded"}, clear=True))
        self.wallet = Wallet()

    def test_round_trip(self):
        saved = {}

        def fake(command, **options):
            self.assertEqual(command[0:3], ("/usr/bin/kwallet-query", "--folder", "Passwords"))
            self.assertEqual(command[4:], ("FreefallIsolated-v1", "kdewallet"))
            self.assertNotIn("sample-private", str(command))
            self.assertNotIn("UNRELATED_SECRET", options["env"])
            self.assertEqual(options["stderr"], subprocess.DEVNULL)
            self.assertTrue(options["close_fds"])
            self.assertGreater(options["timeout"], 0)
            if command[3] == "--write-password":
                saved["raw"] = options["input"]
                return reply()
            self.assertEqual(command[3], "--read-password")
            self.assertEqual(options["input"], b"")
            return reply(0, saved["raw"])

        self.run.side_effect = fake
        data = {"access": "sample-private\na", "metadata": ["\u03b1", None, True, 2]}
        self.wallet.write(data)
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(saved["raw"].count(b"\n"), 1)
        self.assertEqual(self.wallet.read(), data)
        self.wallet.clear()
        self.assertEqual(saved["raw"], b"null\n")
        self.assertIsNone(self.wallet.read())

    def test_missing_needs_confirmation(self):
        self.run.side_effect = [UNKNOWN, reply(0, b"(true,)\n")]
        self.assertIsNone(self.wallet.read())
        args = self.run.call_args.args[0]
        self.assertEqual(args[0], "/usr/bin/gdbus")
        self.assertEqual(args[-4:], ("org.kde.KWallet.keyDoesNotExist", "kdewallet",
                                     "Passwords", "FreefallIsolated-v1"))
        for status in (reply(1), reply(0, b"(false,)\n"), reply(0, b"garbage")):
            self.run.side_effect = [UNKNOWN, status]
            with self.assertRaises(WalletError):
                self.wallet.read()

    def test_clear_empty(self):
        self.run.return_value = reply(0, b"null\n")
        self.wallet.clear()
        self.run.assert_called_once()

    def test_read_failures_are_not_first_use(self):
        for status in (reply(1), reply(2), reply(4), reply(4, UNKNOWN.stdout.replace(b".", b"")),
                       reply(0, b""), reply(0, b"\xff"), reply(0, b"[]"), reply(0, b'{"x":1,"x":2}'),
                       reply(0, b'{"x":NaN}'), reply(0, b"x" * 65536)):
            self.run.return_value = status
            with self.assertRaises(WalletError):
                self.wallet.read()

    def test_write_must_be_verified(self):
        for statuses in ([reply(4)], [reply(), reply(0, b"{}")],
                         [reply(), UNKNOWN, reply(0, b"(true,)\n")]):
            self.run.side_effect = statuses
            with self.assertRaises(WalletError):
                self.wallet.write({"field": "dummy"})
        self.run.side_effect = [reply(0, b"{}"), reply(), reply(0, b"{}")]
        with self.assertRaises(WalletError):
            self.wallet.clear()

    def test_reject_bad_records_before_calling_helper(self):
        for data in (None, [], {"x": float("nan")}, {1: "x"}, {"x": "a" * (65536 - 8)}):
            with self.assertRaises(WalletError):
                self.wallet.write(data)
        self.run.assert_not_called()

    def test_redact_errors(self):
        for effect in (OSError("sample-private"), subprocess.TimeoutExpired("sample-private", 1),
                       reply(0, b"sample-private"), reply(1, b"sample-private")):
            self.run.side_effect = [effect]
            with self.assertRaises(WalletError) as caught:
                self.wallet.read()
            self.assertNotIn("sample-private", str(caught.exception))
