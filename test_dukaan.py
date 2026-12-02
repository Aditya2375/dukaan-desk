import unittest
from fractions import Fraction
from dukaan_desk import Shop, paise, rupees


class T(unittest.TestCase):
    def setUp(self):
        self.s = Shop()

    def test_parse_hinglish(self):
        p = self.s.parse("2 kilo chawal aur teen packet maggi udhaar")
        self.assertEqual(p["payment_mode"], "credit")
        self.assertEqual([(l["sku"], l["qty"]) for l in p["lines"]], [("rice", Fraction(2)), ("maggi", Fraction(3))])

    def test_ambiguous_oil(self):
        self.assertEqual(self.s.handle_message("9810000003", "1 litre oil", "a")["status"], "clarify")
        self.assertEqual(self.s.bills, [])

    def test_credit_limit_blocks(self):
        r = self.s.handle_message("9810000002", "2 kg toor dal udhaar", "a")
        self.assertEqual(r["status"], "needs_approval")
        self.assertEqual(self.s.customers["9810000002"]["balance_p"], 90000)

    def test_approve_is_idempotent(self):
        self.s.handle_message("9810000002", "2 kg toor dal udhaar", "a")
        self.assertEqual(self.s.approve(1)["status"], "billed")
        self.assertEqual(self.s.approve(1)["status"], "already_approved")
        self.assertEqual(len(self.s.bills), 1)

    def test_duplicate(self):
        self.s.handle_message("9810000003", "1 kg sugar", "m1")
        self.assertEqual(self.s.handle_message("9810000003", "1 kg sugar", "m1")["status"], "duplicate")
        self.assertEqual(len(self.s.bills), 1)

    def test_partial_fill_and_stock(self):
        r = self.s.handle_message("9810000003", "10 kg moong dal", "a")
        self.assertEqual(r["status"], "billed")
        self.assertTrue(r["short"])
        self.assertEqual(self.s.items["moong_dal"]["stock"], 0)
        self.assertEqual(self.s.bills[0]["total_p"], paise(130) * 3)

    def test_money_is_integer(self):
        self.s.handle_message("9810000003", "250 gm toor dal", "a")
        self.assertIsInstance(self.s.bills[0]["total_p"], int)
        self.assertEqual(self.s.bills[0]["total_p"], 3500)
        self.assertEqual(rupees(3500), "Rs 35")

    def test_no_real_messages_sent(self):
        self.s.handle_message("9810000003", "1 kg sugar", "a")
        self.assertTrue(self.s.outbox)  # outbox only, nothing leaves the process

    def test_invariants(self):
        for i, t in enumerate(["5 bread udhaar", "2 kg toor dal udhaar", "3 packet maggi"]):
            self.s.handle_message("9810000002", t, f"m{i}")
        self.assertEqual(self.s.check_invariants(), [])


if __name__ == "__main__":
    unittest.main()
