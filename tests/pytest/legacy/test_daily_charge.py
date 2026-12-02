# Future statements
from __future__ import annotations

# Standard imports
import datetime
import random
import unittest

# Local imports
import cog.core.sql_abstract
import cog.daily_charge


# TODO: specify downtime_list with argument
class TestIsForgivable(unittest.TestCase):
    # downtime_list = [
    #     {
    #         "start": "2025-03-14 09:03:00+0800",
    #         "end": "2025-04-12 16:26:35+0800",
    #         "is_restored": true
    #     }
    # ]

    def test_is_forgivable(self) -> None:
        test_cases_true = [
            "2025-03-13 00:00:00",
            "2025-03-13 23:59:59",
            "2025-03-14 00:00:00",
            "2025-03-14 23:59:59",
        ]

        test_cases_false = [
            "2025-03-12 23:59:59",
            "2025-03-15 00:00:00",
        ]

        for last_charge in test_cases_true:
            with self.subTest(last_charge=last_charge):
                self.assertTrue(
                    cog.daily_charge.Charge.is_forgivable(
                        datetime.datetime.strptime(last_charge, "%Y-%m-%d %H:%M:%S")
                    )
                )

        for last_charge in test_cases_false:
            with self.subTest(last_charge=last_charge):
                self.assertFalse(
                    cog.daily_charge.Charge.is_forgivable(
                        datetime.datetime.strptime(last_charge, "%Y-%m-%d %H:%M:%S")
                    )
                )


class TestIsCrossDay(unittest.TestCase):
    def test_cross_day(self) -> None:
        test_cases_true = [
            ("2024-01-01 01:00:00", "2024-01-03 00:00:00"),
            ("2024-01-01 01:00:00", "2024-01-03 00:59:59"),
            ("2024-01-01 01:00:00", "2024-01-03 01:00:00"),
        ]
        test_cases_false = [
            ("2024-01-01 01:00:00", "2024-01-02 10:10:00"),
            ("2024-01-01 01:00:00", "2024-01-02 01:00:00"),
            ("2024-01-01 01:00:00", "2024-01-02 23:59:59"),
        ]

        for last_charge, executed_at in test_cases_true:
            with self.subTest(last_charge=last_charge, executed_at=executed_at):
                self.assertTrue(
                    cog.daily_charge.Charge.is_cross_day(
                        datetime.datetime.strptime(last_charge, "%Y-%m-%d %H:%M:%S"),
                        datetime.datetime.strptime(executed_at, "%Y-%m-%d %H:%M:%S"),
                    )
                )

        for last_charge, executed_at in test_cases_false:
            with self.subTest(last_charge=last_charge, executed_at=executed_at):
                self.assertFalse(
                    cog.daily_charge.Charge.is_cross_day(
                        datetime.datetime.strptime(last_charge, "%Y-%m-%d %H:%M:%S"),
                        datetime.datetime.strptime(executed_at, "%Y-%m-%d %H:%M:%S"),
                    )
                )


class TestDailyChargeIntegrationTest(unittest.TestCase):
    @staticmethod
    def _random_uid() -> int:
        return random.randint(0, 1 << 64 - 1)

    def test_last_charge_before_downtime(self) -> None:
        uid = self._random_uid()
        last_charge = datetime.datetime(2025, 3, 13, 9, 5, 0)
        charge_at = datetime.datetime(2025, 4, 12, 17, 26, 0)
        is_forgivable = cog.daily_charge.Charge.is_forgivable(last_charge)
        self.assertTrue(is_forgivable)

        delta = cog.daily_charge.Charge.reward(
            user_or_uid=uid,
            last_charge=last_charge,
            executed_at=charge_at,
            orig_combo=11,
            orig_point=1445,
            orig_ticket=4,
            is_forgivable=is_forgivable,
            testing=True,
        )
        expected = cog.core.sql_abstract.UserRecord(
            uid=uid,
            charge_combo=12,
            point=1450,
            last_charge=charge_at,
        )
        self.assertEqual(delta, expected)

    def test_last_charge_before_downtime_lost_combo(self) -> None:
        uid = self._random_uid()
        last_charge = datetime.datetime(2025, 3, 12, 21, 15, 0)
        charge_at = datetime.datetime(2025, 4, 12, 20, 56, 0)
        is_forgivable = cog.daily_charge.Charge.is_forgivable(last_charge)
        self.assertFalse(is_forgivable)

        delta = cog.daily_charge.Charge.reward(
            user_or_uid=uid,
            last_charge=last_charge,
            executed_at=charge_at,
            orig_combo=24,
            orig_point=2564,
            orig_ticket=4,
            is_forgivable=is_forgivable,
            testing=True,
        )
        expected = cog.core.sql_abstract.UserRecord(
            uid=uid,
            charge_combo=1,
            point=2569,
            last_charge=charge_at,
        )
        self.assertEqual(delta, expected)

    def test_last_charge_on_downtime_and_charge_in_next_day(self) -> None:
        uid = self._random_uid()
        last_charge = datetime.datetime(2025, 4, 12, 16, 27, 0)
        charge_at = datetime.datetime(2025, 4, 13, 2, 47, 0)
        is_forgivable = cog.daily_charge.Charge.is_forgivable(last_charge)
        self.assertFalse(is_forgivable)

        delta = cog.daily_charge.Charge.reward(
            user_or_uid=uid,
            last_charge=last_charge,
            executed_at=charge_at,
            orig_combo=2,
            orig_point=2751 - 5,
            orig_ticket=8,
            is_forgivable=is_forgivable,
            testing=True,
        )
        expected = cog.core.sql_abstract.UserRecord(
            uid=uid,
            charge_combo=3,
            point=2751,
            last_charge=charge_at,
        )
        self.assertEqual(delta, expected)


if __name__ == "__main__":
    unittest.main()
