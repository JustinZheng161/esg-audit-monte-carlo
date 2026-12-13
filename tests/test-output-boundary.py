"""Check CLI output isolation and exact configuration provenance."""

import csv
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OutputBoundaryTest(unittest.TestCase):
    def make_checkout(self):
        directory = tempfile.TemporaryDirectory(prefix="esg-cli-check-")
        self.addCleanup(directory.cleanup)
        checkout = Path(directory.name)
        for relative in ("src/esg-monte-carlo.py", "config/dgp.yaml", "data/public/synthetic-example-null.csv"):
            target = checkout / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        return checkout

    def run_cli(self, checkout, *args):
        return subprocess.run(
            [sys.executable, str(checkout / "src/esg-monte-carlo.py"), *args],
            cwd=checkout.parent, text=True, capture_output=True, timeout=60,
            env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "MPLBACKEND": "Agg",
                 "MPLCONFIGDIR": str(checkout / "mpl"), "XDG_CACHE_HOME": str(checkout / "cache")},
        )

    def test_run_records_exact_custom_yaml_and_preserves_sample(self):
        checkout = self.make_checkout()
        packaged_sample = checkout / "data/public/synthetic-example-null.csv"
        original_sample = packaged_sample.read_bytes()
        default = (checkout / "config/dgp.yaml").read_bytes()
        custom_config = checkout / "custom.yaml"
        custom_config.write_bytes(default + b"\n# Known provenance test.\n")
        output = checkout / "scratch-run"
        result = self.run_cli(checkout, "--config", str(custom_config), "--output", str(output),
                              "--seed", "3211", "--reps", "1", "--sensitivity-reps", "1",
                              "--bootstrap-reps", "7")
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["config_sha256"], hashlib.sha256(custom_config.read_bytes()).hexdigest())
        self.assertNotEqual(manifest["config_sha256"], hashlib.sha256(default).hexdigest())
        self.assertEqual(manifest["base_seed"], 3211)
        self.assertEqual(manifest["primary_repetitions"], 1)
        self.assertEqual(manifest["sensitivity_repetitions"], 1)
        self.assertEqual(manifest["bootstrap_replications"], 7)
        self.assertEqual(packaged_sample.read_bytes(), original_sample)
        self.assertTrue((output / "data/synthetic-example-null.csv").is_file())
        self.assertNotEqual((output / "data/synthetic-example-null.csv").read_bytes(), original_sample)
        with (output / "data/synthetic-example-null.csv").open(newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 3000)
        with (output / "tables/table-2-monte-carlo-operating-characteristics.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 9)
        for row in rows:
            self.assertEqual(int(row["repetitions"]), 1)
            self.assertEqual(float(row["mean_n_obs"]), int(row["firms"]) * 8)
            for label, mcse in (("firm_rejection_5pct", "firm_mcse"),
                                ("two_way_rejection_5pct", "two_way_mcse")):
                rejection = float(row[label])
                self.assertIn(rejection, (0., 1.))
                self.assertEqual(float(row[mcse]), math.sqrt(rejection*(1-rejection)))

    def test_invalid_repetitions_are_rejected_before_output_creation(self):
        checkout = self.make_checkout()
        for flag, bad in (("--reps", "0"), ("--sensitivity-reps", "-1"), ("--bootstrap-reps", "0")):
            with self.subTest(flag=flag):
                output = checkout / "must-not-create"
                result = self.run_cli(checkout, "--output", str(output), flag, bad)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"{flag} must be a positive integer", result.stderr)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
