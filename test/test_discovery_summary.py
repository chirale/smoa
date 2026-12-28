"""Assistant discovery summaries are bounded views, never replacement reports."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import discovery_summary
from test import test_discovery


class DiscoverySummaryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_candidate_summary_is_smaller_and_disk_report_stays_complete(self):
        output = self.fixture.launch("--json", "--summary")
        summary = json.loads(output)
        config = json.loads(self.fixture.cfg.read_text())
        report_text = self.fixture.report.read_text()
        report = json.loads(report_text)
        self.assertEqual(summary["kind"], "smoa-discovery-summary-v1")
        self.assertEqual(summary["configured"], report["configured"])
        self.assertEqual(summary["diagnostic_code"], report["diagnostic_code"])
        self.assertEqual(summary["issues"], report["issues"])
        self.assertEqual(summary["full_report"], str(self.fixture.report))
        self.assertEqual(summary["totals"]["models"], len(report["models"]))
        self.assertEqual(summary["omitted"], {})
        self.assertEqual(summary["checks_configured"], bool(config["checks"]))
        self.assertLess(len(output.encode()), len(report_text.encode()) * 0.7)
        self.assertNotIn("kind", report)
        self.assertIn("opencode_config_files", report)
        self.assertIn("metadata", report["models"][0])
        self.assertEqual(summary["opencode_config_files"], report["opencode_config_files"])
        self.assertNotIn("provenance", output)
        self.assertNotIn("SUPPORT PROMPT", output)
        self.assertNotIn("local-secret", output)
        for alias, row in report["profiles"].items():
            self.assertEqual(summary["profiles"][alias]["selected"], row.get("selected"))
            self.assertEqual(summary["profiles"][alias]["routes"], row["routes"])
        self.assertEqual(json.loads(self.fixture.cfg.read_text()), config)

    def test_inventory_summary_creates_no_files_and_reports_how_to_retrieve_more(self):
        before = set(self.fixture.home.rglob("*"))
        output = self.fixture.launch("--inventory-only", "--summary", "--no-history")
        summary = json.loads(output)
        self.assertIsNone(summary["full_report"])
        self.assertIn("rerun without --summary into a local file", summary["more"])
        self.assertEqual(summary["history_mode"], "excluded")
        self.assertEqual(set(self.fixture.home.rglob("*")), before)
        self.assertFalse(self.fixture.cfg.exists())
        self.assertFalse(self.fixture.report.exists())

    def test_summary_requires_a_json_output_mode_before_discovery_or_writes(self):
        with patch("discovery.discover", side_effect=AssertionError("Unexpected discovery")), \
                self.assertRaisesRegex(ValueError, "--inventory-only or --json"):
            self.fixture.launch("--summary")
        self.assertFalse(self.fixture.cfg.exists())
        self.assertFalse(self.fixture.report.exists())

    def test_existing_full_json_mode_keeps_the_complete_report(self):
        output = self.fixture.launch("--json")
        self.assertEqual(json.loads(output), json.loads(self.fixture.report.read_text()))
        self.assertNotIn("smoa-discovery-summary-v1", output)


class SummaryBoundsTest(unittest.TestCase):
    def inventory(self):
        models = [{"path": f"/models/model-{i:02d}", "name": f"model-{i:02d}",
                   "format": "gguf", "bytes": i + 1, "complete": True,
                   "metadata": {"architecture": "example", "quantization": {"label": "Q4", "bits": 4,
                       "private": "secret-metadata"}, "provenance": {"secret": "verbose"}},
                   "apiKey": "secret-model"} for i in range(35)]
        routes = [{"provider": "local", "model": f"model-{i:02d}", "server_id": f"served-{i:02d}",
                   "port": 8123, "engine": "omlx", "apiKey": "secret-route"} for i in range(30)]
        profiles = {f"candidate-{i:02d}": {"selected": "/models/model-34", "match": "manual",
                    "candidates": [row["path"] for row in models],
                    "routes": ["local/" + row["model"] for row in routes],
                    "issues": ["weights_ambiguous"], "missing": ["Choose exact weights"]}
                    for i in range(25)}
        config = {"checks": [["private-check", "secret-argument"]],
                  "profiles": {alias: {"engine": "omlx", "opencode_model": "local/model-29",
                                        "start": ["secret-command"]} for alias in profiles}}
        report = {"configured": False, "diagnostic_code": 1000000128,
                  "issues": ["weights_ambiguous"], "missing": ["Choose weights"],
                  "models": models, "local_providers": routes, "profiles": profiles,
                  "binaries": {"omlx": "/bin/omlx", "private": "secret-binary"},
                  "binary_hints": {"dwarfstar": [f"/bin/server-{i}" for i in range(10)]},
                  "executable_search": {"dwarfstar": {"truncated": True, "candidates": ["/bin/server-0"]}},
                  "required_env": ["LOCAL_TOKEN"], "env_missing": ["LOCAL_TOKEN"],
                  "opencode_config_files": [f"/config/source-{i}.json" for i in range(8)],
                  "auth_missing": {"candidate-00": "secret-error-text"},
                  "history": "secret-history", "start": ["secret-command"],
                  "environment": {"LOCAL_TOKEN": "secret-env"}}
        return config, report

    def test_large_inventories_bound_every_choice_and_make_omissions_explicit(self):
        config, report = self.inventory()
        before = copy.deepcopy(report)
        summary = discovery_summary.summarize(config, report)
        self.assertEqual(summary["totals"], {"models": 35, "routes": 30, "profiles": 25, "commands": 0})
        self.assertEqual(len(summary["models"]), 20)
        self.assertEqual(len(summary["routes"]), 20)
        self.assertEqual(len(summary["profiles"]), 20)
        for collection, count in (("models", 15), ("routes", 10), ("profiles", 5)):
            self.assertEqual(summary["omitted"][collection], count)
        self.assertEqual(summary["omitted"]["binary_candidates.dwarfstar"], 5)
        self.assertEqual(summary["omitted"]["opencode_config_files"], 3)
        self.assertEqual(len(summary["opencode_config_files"]), 5)
        self.assertEqual(summary["executable_search_truncated"], ["dwarfstar"])
        self.assertEqual(len(summary["binary_candidates"]["dwarfstar"]), 5)
        for alias, row in summary["profiles"].items():
            self.assertEqual(row["selected"], "/models/model-34")
            self.assertEqual(len(row["candidates"]), 5)
            self.assertEqual(len(row["routes"]), 5)
            self.assertEqual(summary["omitted"][f"profiles.{alias}.candidates"], 30)
            self.assertEqual(summary["omitted"][f"profiles.{alias}.routes"], 25)
        self.assertIn("Omitted entries are not absent", summary["more"])
        self.assertEqual(report, before)
        self.assertEqual(summary, discovery_summary.summarize(config, report))

    def test_executable_search_explains_scope_limits_and_nonexecutable_candidates(self):
        config, report = self.inventory()
        report["executable_search"]["dwarfstar"].update(
            roots=[{"path": f"/search/{i}", "resolved_path": f"/resolved/{i}", "private": "secret-root"}
                   for i in range(8)],
            truncation_reasons=["depth_limit", "entry_limit"],
            truncation_details=[{"reason": "depth_limit", "path": f"/deep/{i}", "private": "secret-detail"}
                                for i in range(8)], truncation_details_omitted=2,
            not_executable=[f"/engine-{i}/ds4-server" for i in range(9)], not_executable_omitted=3,
            counts={"entries_seen": 50000, "directories_scanned": 19, "candidates": 1,
                    "not_executable": 12, "private": "secret-count"},
            limits={"max_depth": 6, "max_entries": 50000})
        summary = discovery_summary.summarize(config, report)
        search = summary["executable_search"]["dwarfstar"]
        self.assertEqual(search["roots"][0], {"path": "/search/0", "resolved_path": "/resolved/0"})
        self.assertEqual(search["truncation_reasons"], ["depth_limit", "entry_limit"])
        self.assertEqual(search["counts"]["not_executable"], 12)
        self.assertEqual(search["not_executable"][0], "/engine-0/ds4-server")
        self.assertEqual(summary["omitted"]["executable_search.dwarfstar.roots"], 3)
        self.assertEqual(summary["omitted"]["executable_search.dwarfstar.truncation_details"], 5)
        self.assertEqual(summary["omitted"]["executable_search.dwarfstar.not_executable"], 7)
        self.assertNotIn("secret-", json.dumps(summary))

    def test_selected_weights_and_routes_are_visible_before_unselected_entries(self):
        config, report = self.inventory()
        summary = discovery_summary.summarize(config, report)
        self.assertEqual(summary["models"][0]["path"], "/models/model-34")
        self.assertEqual(summary["routes"][0]["id"], "local/model-29")

    def test_only_allowlisted_metadata_and_credential_categories_are_exposed(self):
        config, report = self.inventory()
        summary = discovery_summary.summarize(config, report, report_path=Path("/tmp/full.json"))
        payload = json.dumps(summary)
        self.assertNotIn("secret-", payload)
        self.assertNotIn("provenance", payload)
        self.assertNotIn("start", summary)
        self.assertEqual(summary["required_env"], ["LOCAL_TOKEN"])
        self.assertEqual(summary["env_missing"], ["LOCAL_TOKEN"])
        self.assertEqual(summary["credential_missing_profiles"], ["candidate-00"])
        self.assertEqual(summary["models"][0]["quantization"], {"label": "Q4", "bits": 4})
        self.assertEqual(summary["full_report"], "/tmp/full.json")


if __name__ == "__main__":
    unittest.main()
