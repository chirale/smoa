"""Offline cards preserve evidence and keep snapshot text outside executable HTML."""
import base64
import copy
import hashlib
from html.parser import HTMLParser
import re
import unittest
from unittest.mock import patch

import system_card_html
from test import test_system_card


class ParsedCard(HTMLParser):
    def __init__(self, value):
        super().__init__(convert_charrefs=True)
        self.tags, self.ids, self.csp = [], set(), ""
        self.feed(value)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.tags.append((tag, attributes))
        if "id" in attributes:
            self.ids.add(attributes["id"])
        if tag == "meta" and attributes.get("http-equiv") == "Content-Security-Policy":
            self.csp = attributes.get("content", "")


class SystemCardHtmlTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_system_card.SystemCardTest()
        self.fixture.setUp()
        self.fixture.report["models"].append({"path": "/weights/old.gguf", "name": "Old weights", "format": "gguf",
            "complete": False, "metadata": {"status": "partial"}})
        self.data = self.fixture.snapshot()

    def test_current_and_saved_evidence_remain_distinct_and_numbers_are_labelled(self):
        original = copy.deepcopy(self.data)
        with patch("builtins.open", side_effect=AssertionError("Renderer must not read files")):
            output = system_card_html.render_html(self.data)
        self.assertEqual(self.data, original)
        for expected in ("Current validation", "Saved discovery report", "fresh-architecture", "arm64",
                         "Weights on disk", "2.0 GiB", "System memory", "32.0 GiB", "Configured context",
                         "8192 tokens", "file_type 32; version 2", "partial", "Saved assignments: I1, P1",
                         "Configured · not executed", "not a runtime memory estimate", "Server model ID",
                         '<h3 id="model-heading-1">disk-model</h3>', "served-model"):
            self.assertIn(expected, output)

    def test_incomplete_card_keeps_findings_and_mount_dependency(self):
        self.data["status"].update(state="needs_attention", label="Setup needs attention", valid=False,
            findings=[{"field": "configuration.checks", "action": "Choose a check"}])
        profile = self.data["profiles"][0]
        profile.update(state="blocked", status_label="CLI unavailable",
                       findings=[{"field": "profiles.start", "action": "Choose a server CLI"}])
        profile["executable"].update(available=False, requires_mount=True, reason="missing_mount_target",
                                    target_path="/Volumes/Engine/server", mount_point="/Volumes/Engine")
        output = system_card_html.render_html(self.data)
        for expected in ("Setup needs attention", "Choose a check", "Choose a server CLI", "missing_mount_target", "/Volumes/Engine"):
            self.assertIn(expected, output)

    def test_unknown_information_is_not_represented_as_zero_or_ready(self):
        self.data["hardware"] = {}
        self.data["profiles"][0].update(state="unknown", status_label="Not verified", context_tokens=None, weights={})
        output = system_card_html.render_html(self.data)
        self.assertIn('class="status unknown">Not verified', output)
        self.assertNotIn("0.0 GiB", output)
        self.assertNotIn("None", output)

    def test_zero_weight_bytes_are_distinct_from_missing_metadata(self):
        self.data["profiles"][0]["weights"].update(bytes=0, complete=False)
        output = system_card_html.render_html(self.data)
        self.assertIn("0.0 GiB", output)
        self.assertIn("Incomplete", output)

    def test_oversized_numeric_values_do_not_crash_size_formatting(self):
        self.data["hardware"]["memory_bytes"] = 10 ** 400
        self.data["profiles"][0]["weights"]["bytes"] = 10 ** 400
        self.data["inventory"][0]["bytes"] = float("inf")
        output = system_card_html.render_html(self.data)
        self.assertIn("Not reported", output)
        self.assertNotIn("inf GiB", output)
        self.assertNotIn("nan GiB", output)

    def test_snapshot_strings_cannot_create_tags_urls_or_executable_script(self):
        payload = '</script><img src="https://evil.invalid/x" onerror="alert(1)"><svg onload="alert(2)">'
        profile = self.data["profiles"][0]
        profile.update(alias=payload, model=payload, engine=payload, state=payload,
                       status_label=payload, opencode_path=payload, warnings=[payload])
        profile["weights"].update(architecture=payload, path=payload, name=payload,
                                   quantization_label=payload, metadata_source=payload)
        profile["route"]["id"] = payload
        self.data["source"]["config"] = payload
        self.data["hardware"]["model"] = payload
        self.data["project"]["checks"][0]["command"] = payload
        output = system_card_html.render_html(self.data)
        parsed = ParsedCard(output)
        self.assertIn("&lt;/script&gt;&lt;img", output)
        self.assertEqual(sum(tag == "script" for tag, _ in parsed.tags), 1)
        self.assertEqual(sum(tag == "style" for tag, _ in parsed.tags), 1)
        self.assertFalse(any(tag in {"img", "svg", "iframe", "object"} for tag, _ in parsed.tags))
        for _, attrs in parsed.tags:
            self.assertFalse(any(name.startswith("on") for name in attrs))
            self.assertFalse(any(name in {"src", "href"} for name in attrs))
        self.assertEqual(re.findall(r"<script>(.*?)</script>", output, re.S), [system_card_html._SCRIPT])

    def test_csp_authorizes_only_exact_static_assets_and_no_network(self):
        output = system_card_html.render_html(self.data)
        parsed = ParsedCard(output)
        for tag in ("script", "style"):
            content = re.search(fr"<{tag}>(.*?)</{tag}>", output, re.S)[1]
            digest = base64.b64encode(hashlib.sha256(content.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", parsed.csp)
        for directive in ("default-src 'none'", "connect-src 'none'", "form-action 'none'"):
            self.assertIn(directive, parsed.csp)
        self.assertNotIn("unsafe-inline", parsed.csp)
        self.assertNotIn("unsafe-eval", parsed.csp)

    def test_native_details_and_labelled_buttons_need_no_external_runtime(self):
        parsed = ParsedCard(system_card_html.render_html(self.data))
        self.assertIn("toggle-profile-details", parsed.ids)
        self.assertIn("model-details-1", parsed.ids)
        self.assertGreaterEqual(sum(tag == "details" for tag, _ in parsed.tags), 3)
        self.assertEqual(sum(tag == "details" for tag, _ in parsed.tags), sum(tag == "summary" for tag, _ in parsed.tags))
        for tag, attrs in parsed.tags:
            if tag == "button":
                self.assertEqual(attrs.get("type"), "button")
                self.assertIn("aria-expanded", attrs)
            if "aria-labelledby" in attrs:
                self.assertIn(attrs["aria-labelledby"], parsed.ids)
        self.assertIn("prefers-color-scheme:dark", system_card_html._STYLE)
        self.assertIn("overflow-wrap:anywhere", system_card_html._STYLE)

    def test_allowlisted_fields_and_unavailable_snapshots(self):
        self.data["apiKey"] = "secret-root"
        self.data["profiles"][0]["opencode_auth"] = {"literal": "secret-profile"}
        self.data["profiles"][0]["start"] = ["server", "--api-key", "secret-argv"]
        self.data["hardware"]["serial_number"] = "secret-serial"
        self.assertNotIn("secret-", system_card_html.render_html(self.data))
        for value in (None, {}, {"hardware": [], "status": None, "profiles": "bad", "inventory": None}):
            output = system_card_html.render_html(value)
            self.assertIn("No readable configured profiles", output)
            self.assertIn("No project checks are configured", output)


if __name__ == "__main__":
    unittest.main()
