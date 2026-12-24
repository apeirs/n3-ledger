import unittest

from n3ledger.codec import address_to_le, format_amount, le_to_address, to_address, to_hash


class CodecTests(unittest.TestCase):
    def test_address_round_trip(self):
        le = address_to_le("NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p")
        self.assertEqual(le[::-1].hex(), "52503b1be0a2eac672ac67415fdcd0a266b192f4")
        self.assertEqual(le_to_address(le), "NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p")

    def test_script_hash_input(self):
        self.assertEqual(to_address("0x52503b1be0a2eac672ac67415fdcd0a266b192f4"), "NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p")
        self.assertEqual(to_hash("NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p"), "0x52503b1be0a2eac672ac67415fdcd0a266b192f4")

    def test_bad_address(self):
        with self.assertRaises(ValueError):
            to_address("NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3q")  # checksum
        with self.assertRaises(ValueError):
            to_address("hello")
        with self.assertRaisesRegex(ValueError, "Neo Legacy"):
            to_address("AVVn2ZNRxVbUwGAoSVxMDQDkFdFvhkdWoL")

    def test_amounts_are_exact(self):
        self.assertEqual(format_amount(1124309, 8), "0.01124309")
        self.assertEqual(format_amount(-46700000000, 8), "-467")
        self.assertEqual(format_amount(1903, 0), "1903")
        self.assertEqual(format_amount(0, 8), "0")


if __name__ == "__main__":
    unittest.main()
