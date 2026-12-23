#!/usr/bin/env python3
"""Local validation for polymarket-edge-scanner Apify Actor package."""

from __future__ import annotations

import ast
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import polyedge_paper_bot as bot  # noqa: E402


class TestPolymarketActorPackage(unittest.TestCase):
    def test_actor_schemas_and_syntax(self) -> None:
        for rel in (".actor/actor.json", ".actor/input_schema.json", ".actor/dataset_schema.json", ".actor/output_schema.json"):
            data = json.loads((ROOT / rel).read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
        ast.parse((ROOT / "src" / "main.py").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "Dockerfile").exists())

    def test_offline_demo_scan(self) -> None:
        snap = bot.scan_once(offline_demo=True)
        self.assertEqual(snap["summary"]["active_liquid_crypto_markets"], 3)
        self.assertIn("pricing_model", snap["markets"][0])


if __name__ == "__main__":
    unittest.main()
