import unittest
from unittest.mock import patch

from modules.voice.server import moss_balance, moss_cloud


class BalanceTests(unittest.TestCase):
    def test_only_available_credit(self):
        self.assertEqual(moss_balance._available("Available credits: 1,250.75 (20 frozen)\nUsed today: 18"), "1,250.75")
        self.assertEqual(moss_balance._available("可用积分：0"), "0")
        for invalid in ("Used today: 10", "Available credits: 1.2.3", "Available credits: --"):
            with self.assertRaises(ValueError):
                moss_balance._available(invalid)

    @patch.object(moss_balance, "_usage")
    def test_memory_only_session_and_errors(self, usage):
        account = moss_cloud.Account(None)
        balance = account.balance
        balance.refresh()
        usage.assert_not_called()
        usage.return_value = "123"
        balance._update(True)
        self.assertEqual(account.snapshot()["balance"], "123")
        store = usage.call_args.args[0]
        usage.side_effect = RuntimeError("private")
        balance._update(False)
        usage.assert_called_with(store, False)
        self.assertIsNone(account.snapshot()["balance"])
        self.assertNotIn("private", account.snapshot()["balanceError"])
        account.configure("disable")
        self.assertIsNot(account.balance, balance)
        self.assertFalse(account.balance.snapshot()["balanceBusy"])
