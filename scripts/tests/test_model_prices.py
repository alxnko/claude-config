"""Check actual 5.6 rate lookup and cache accounting against synthetic transcripts."""
from pathlib import Path

from test_subagent_usage import Base, rec


class TestModelPrices(Base):
    def test_standard_rates(self):
        prices = Path(__file__).resolve().parents[1] / "prices.json"
        for family, expected in [("opus", 3.72), ("sonnet", 1.86)]:
            with self.subTest(family=family):
                usage = dict(input_tokens=100_000, output_tokens=100_000,
                             cache_read_input_tokens=100_000, cache_creation_input_tokens=200_000,
                             cache_creation=dict(ephemeral_5m_input_tokens=100_000,
                                                 ephemeral_1h_input_tokens=100_000))
                self.write("-p/s.jsonl", [rec("msg", usage, model=f"claude-{family}-5-6")])
                result = self.run_script("--prices", str(prices), "--strict")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertAlmostEqual(self.total(result), expected, places=2)
