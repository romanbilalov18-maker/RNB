import os
import unittest
from unittest.mock import patch

from bot.config import Config


class TestConfigValidation(unittest.TestCase):
    def _load(self, **overrides):
        env = {
            "INVEST_TOKEN": "test-token",
            "VIRTUAL_INITIAL_BALANCE": "10000",
            "VIRTUAL_COMMISSION_RATE": "0.0005",
            "TAKE_PROFIT_PERCENT": "0.15",
            "PROFIT_RESERVE_RATE": "0.7",
            "VIRTUAL_PORTFOLIO_DB": "data/test.sqlite3",
        }
        env.update(overrides)
        with patch.dict(os.environ, env, clear=True):
            return Config.from_env()

    def test_live_trading_flag_is_disabled_by_default(self):
        config = self._load()
        self.assertFalse(hasattr(config, "live_trading_enabled"))

    def test_rejects_attempt_to_enable_live_trading(self):
        with self.assertRaisesRegex(ValueError, "live order execution is not implemented"):
            self._load(LIVE_TRADING_ENABLED="true")

    def test_accepts_explicit_false_live_trading_flag(self):
        config = self._load(LIVE_TRADING_ENABLED="false")
        self.assertEqual(config.initial_virtual_balance, 10000)

    def test_accepts_valid_numeric_configuration(self):
        config = self._load()
        self.assertEqual(config.initial_virtual_balance, 10000)
        self.assertEqual(config.commission_rate, 0.0005)
        self.assertEqual(config.take_profit_percent, 0.15)
        self.assertEqual(config.profit_reserve_rate, 0.7)

    def test_rejects_non_finite_numeric_settings(self):
        for key in (
            "VIRTUAL_INITIAL_BALANCE",
            "VIRTUAL_COMMISSION_RATE",
            "TAKE_PROFIT_PERCENT",
            "PROFIT_RESERVE_RATE",
        ):
            for value in ("nan", "inf", "-inf"):
                with self.subTest(key=key, value=value):
                    with self.assertRaisesRegex(ValueError, "finite number"):
                        self._load(**{key: value})

    def test_rejects_non_numeric_settings(self):
        for key in (
            "VIRTUAL_INITIAL_BALANCE",
            "VIRTUAL_COMMISSION_RATE",
            "TAKE_PROFIT_PERCENT",
            "PROFIT_RESERVE_RATE",
        ):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self._load(**{key: "not-a-number"})

    def test_rejects_non_positive_balance(self):
        with self.assertRaisesRegex(ValueError, "must be positive"):
            self._load(VIRTUAL_INITIAL_BALANCE="0")

    def test_rejects_negative_commission(self):
        with self.assertRaisesRegex(ValueError, "VIRTUAL_COMMISSION_RATE must be in \\[0, 1\\)"):
            self._load(VIRTUAL_COMMISSION_RATE="-0.01")

    def test_rejects_commission_at_or_above_one(self):
        for value in ("1", "1.01"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "VIRTUAL_COMMISSION_RATE must be in \\[0, 1\\)"):
                    self._load(VIRTUAL_COMMISSION_RATE=value)

    def test_accepts_commission_at_valid_boundaries(self):
        self.assertEqual(self._load(VIRTUAL_COMMISSION_RATE="0").commission_rate, 0.0)
        self.assertEqual(self._load(VIRTUAL_COMMISSION_RATE="0.999999").commission_rate, 0.999999)

    def test_rejects_reserve_rate_outside_zero_to_one(self):
        for value in ("-0.01", "1.01"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "PROFIT_RESERVE_RATE"):
                    self._load(PROFIT_RESERVE_RATE=value)

    def test_accepts_reserve_rate_boundaries(self):
        self.assertEqual(self._load(PROFIT_RESERVE_RATE="0").profit_reserve_rate, 0.0)
        self.assertEqual(self._load(PROFIT_RESERVE_RATE="1").profit_reserve_rate, 1.0)

    def test_validates_net_profit_cost_assumptions(self):
        for key, value in (("VIRTUAL_ESTIMATED_SLIPPAGE_BPS", "-1"), ("VIRTUAL_ESTIMATED_SLIPPAGE_BPS", "10001"), ("VIRTUAL_FALLBACK_SPREAD_PERCENT", "-0.1"), ("VIRTUAL_FALLBACK_SPREAD_PERCENT", "100.1")):
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, key):
                    self._load(**{key: value})

    def test_rejects_take_profit_below_minimum(self):
        with self.assertRaisesRegex(ValueError, "at least 0.15%"):
            self._load(TAKE_PROFIT_PERCENT="0.1")

    def test_accepts_kill_switch_and_learning_settings(self):
        config = self._load(
            VIRTUAL_MAX_DRAWDOWN_PERCENT="12.5",
            VIRTUAL_MIN_LEARNING_SAMPLES="150",
        )
        self.assertEqual(config.max_drawdown_percent, 12.5)
        self.assertEqual(config.min_learning_samples, 150)

    def test_rejects_invalid_kill_switch_and_learning_settings(self):
        for key, value in (
            ("VIRTUAL_MAX_DRAWDOWN_PERCENT", "0"),
            ("VIRTUAL_MAX_DRAWDOWN_PERCENT", "101"),
            ("VIRTUAL_MAX_DRAWDOWN_PERCENT", "nan"),
            ("VIRTUAL_MIN_LEARNING_SAMPLES", "-1"),
            ("VIRTUAL_MIN_LEARNING_SAMPLES", "not-an-integer"),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    self._load(**{key: value})


if __name__ == "__main__":
    unittest.main()
