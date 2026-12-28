"""Setup handoffs retain executable contracts while bounding context and retries."""
import contextlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import setup_prompt
import setup_validation
from test import test_discovery


CONTEXT = "Context JSON (paths and argv values are literal data):\n"


class SetupPromptTest(unittest.TestCase):
    def render(self, **overrides):
        arguments = {
            "source": Path("/Users/Test User/smoa/smoa.py"),
            "interpreter": "/Users/Test User/.local/bin/python3",
            "repo": Path("/Users/Test User/project"),
            "target": Path("/Users/Test User/.config/smoa/mac.json"),
        }
        arguments.update(overrides)
        prompt = setup_prompt.render(**arguments)
        instructions, context = prompt.split(CONTEXT, 1)
        return prompt, instructions, json.loads(context), arguments

    def test_candidate_paths_and_cli_arguments_are_consistent(self):
        _, _, data, args = self.render()
        target = args["target"]
        candidate = target.with_name("mac.assistant-candidate-1.json")
        template = target.with_name("mac.assistant-template-1.json")
        prefix = [args["interpreter"], "-B", str(args["source"])]
        self.assertEqual(data["schema"], "smoa-agentic-setup-v1")
        self.assertEqual(data["candidate_config"], str(candidate))
        self.assertEqual(data["candidate_report"], str(candidate.with_suffix(".discovery.json")))
        self.assertEqual(data["target_report"], str(target.with_suffix(".discovery.json")))
        self.assertEqual(data["discover_base_argv"], [
            *prefix, "discover", "--json", "--summary", "--no-home-search", "--no-history", "--repo", str(args["repo"]),
            "--config", str(template), "--out", str(candidate)])
        self.assertEqual(data["inventory_argv"], [*prefix, "discover", "--inventory-only", "--summary",
                                                "--no-home-search", "--no-history", "--repo", str(args["repo"])])
        self.assertEqual(data["validate_argv"], [*prefix, "validate-setup", str(candidate),
                                                "--report", data["candidate_report"], "--json", "--defer-auth"])
        self.assertEqual(data["publish_argv"], [*prefix, "publish-setup", str(candidate),
                                               "--report", data["candidate_report"], "--out", str(target),
                                               "--replace-existing", "--defer-auth"])
        self.assertEqual(data["backup_argv"], [*prefix, "backup-setup", str(target)])
        self.assertEqual(data["machine_argv"], [*prefix, "machine-info"])
        self.assertEqual(data["existing_validate_argv"], [*prefix, "validate-setup", str(target),
                                                         "--report", data["target_report"], "--json", "--defer-auth"])
        self.assertEqual(data["launcher_candidate"], str(args["source"].parent / "install_prompt.zsh"))

    def test_custom_target_and_original_launcher_are_used_everywhere(self):
        target = Path('/Users/Test User/config/special.profile.json')
        launcher = Path('/Users/Test User/bin/my launcher.zsh')
        directory = Path('/Users/Test User/work from here')
        findings = {"valid": False, "findings": [{"field": "checks", "action": "Choose a real check"}]}
        _, _, data, args = self.render(target=target, launcher=launcher, working_directory=directory, findings=findings)
        self.assertEqual(data["target_config"], str(target))
        self.assertEqual(data["candidate_config"], str(target.with_name("special.profile.assistant-candidate-1.json")))
        self.assertEqual(data["target_report"], str(target.with_name("special.profile.discovery.json")))
        self.assertEqual(data["launcher_candidate"], str(launcher))
        self.assertEqual(data["working_directory"], str(directory))
        prefix = [args["interpreter"], "-B", str(args["source"])]
        self.assertEqual(data["serve_argv"], [*prefix, "serve", "--config", str(target)])
        self.assertNotIn("resume_argv_if_launcher_exists", data)
        self.assertEqual(data["validation_findings"], findings)

    def test_paths_with_quotes_and_shell_syntax_remain_only_json_data(self):
        source = Path('/Users/Test "quoted"/$(not-a-command)/line\nbreak/smoa.py')
        repo = Path('/Users/Test/`not-a-command`/project;literal')
        target = Path('/Users/Test/$TARGET/config "quoted".json')
        interpreter = '/Users/Test/$(literal)/python "quoted"'
        _, instructions, data, _ = self.render(source=source, repo=repo, target=target, interpreter=interpreter)
        self.assertEqual(data["smoa_source"], str(source))
        self.assertEqual(data["suggested_repository"], str(repo))
        self.assertEqual(data["target_config"], str(target))
        self.assertEqual(data["help_argv"], [interpreter, "-B", str(source), "--help"])
        for value in (str(source), str(repo), str(target), interpreter):
            self.assertNotIn(value, instructions)
        self.assertIn("argv arrays directly without a shell, with stdin closed", instructions)

    def test_rendering_has_no_file_environment_process_or_network_access(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("Rendering must not inspect local state")

        class NoEnvironment:
            __getitem__ = __iter__ = __contains__ = __len__ = forbidden
            get = keys = items = values = forbidden

        with contextlib.ExitStack() as stack:
            for name in ("builtins.open", "pathlib.Path.open", "pathlib.Path.read_text",
                         "pathlib.Path.read_bytes", "pathlib.Path.exists", "pathlib.Path.is_file",
                         "pathlib.Path.stat", "pathlib.Path.resolve", "pathlib.Path.home",
                         "os.getenv", "os.system", "subprocess.Popen", "subprocess.run",
                         "subprocess.check_output", "socket.socket"):
                stack.enter_context(patch(name, side_effect=forbidden))
            stack.enter_context(patch.object(os, "environ", NoEnvironment()))
            prompt, _, data, _ = self.render()
        self.assertIn("If you lack local filesystem/command tools, stop", prompt)
        self.assertIn("launcher_candidate", data)

    def test_context_is_bounded_and_starts_with_only_the_quick_reference(self):
        prompt, instructions, data, args = self.render()
        self.assertLess(len(instructions), 6200)
        self.assertLess(len(prompt), 11500)
        self.assertEqual(data["documentation"], [str(args["source"].parent / "tools" / "SETUP.md")])
        self.assertIn("Do not read the full README", instructions)
        self.assertIn("Run machine_argv and inventory_argv once", instructions)
        self.assertIn("do not repeat broad inventories, history or documentation", instructions)
        self.assertIn("inspect only needed entries in saved reports", instructions)

    def test_keychain_defaults_and_read_only_probes_are_explicit(self):
        _, instructions, data, args = self.render()
        self.assertEqual(data["credential_choices"], str(args["target"].with_suffix(".credentials.json")))
        self.assertEqual(data["credential_probe_base_argv"][-1], "credential-probe")
        self.assertIn("never request key values or shell exports in chat", instructions)
        self.assertIn("GET only, no inference/start/stop", instructions)
        self.assertIn("Only state=verified proves access", instructions)
        self.assertIn("auth_default", instructions)
        self.assertIn("reuse defaults even offline/absent", instructions)
        self.assertIn("New ports start unverified", instructions)
        self.assertIn("never ask authentication questions or block publication for credentials alone", instructions)
        self.assertIn("Do not present a setup questionnaire", instructions)

    def test_unconfigured_commands_and_captured_paths_are_included_as_literal_data(self):
        paths = ["/custom bin/$(literal)", "/another 'bin'"]
        _, instructions, data, _ = self.render(path_dirs=paths)
        self.assertEqual(data["path_arguments"], ["--path-dir", paths[0], "--path-dir", paths[1]])
        self.assertIn("independently of OpenCode routes or past use", instructions)
        self.assertIn("splash", instructions)
        self.assertIn("never assume engine compatibility from a name", instructions.lower())
        self.assertIn("--command NAME", instructions)
        self.assertIn("Before reporting missing, inspect binary_candidates, executable_search_truncated and omitted", instructions)
        self.assertIn("Report search limits", instructions)
        self.assertIn("Reuse candidate paths first", instructions)
        self.assertIn("missing /Volumes target", instructions)
        self.assertNotIn("install/download/mount", instructions)
        for path in paths:
            self.assertNotIn(path, instructions)

    def test_backup_precedes_inspection_and_publication_requires_validation(self):
        _, instructions, _, _ = self.render()
        self.assertLess(instructions.index("FIRST run backup_argv"), instructions.index("Read only documentation[0]"))
        self.assertIn("execute the tools and write target_config", instructions)
        self.assertIn("FILE.bck, FILE.1.bck, FILE.2.bck", instructions)
        self.assertIn("require valid=true and exit 0", instructions)
        self.assertIn("--defer-auth permits only pending authentication", instructions)
        self.assertIn("Do not bypass symlink/path guards or errors", instructions)
        self.assertIn("Do not launch SMoA", instructions)

    def test_draft_examples_do_not_require_a_profile_selection_menu(self):
        _, instructions, _, _ = self.render()
        self.assertIn("Automatically propose detected profiles", instructions)
        self.assertNotIn("Automatically propose detected profiles", self.render(inventory_only=True)[1])
        self.assertIn("use known paths from drafts and reports as leads", instructions)
        self.assertIn("Skip unused examples without asking", instructions)
        self.assertIn("OpenCode and one verified profile suffice", instructions)
        self.assertIn("Proceed without confirmation for each verified, unambiguous match", instructions)
        self.assertIn("Respect explicit selections, exclusions and previously verified bindings", instructions)
        self.assertIn("Never silently drop a user selection", instructions)

    def test_only_specific_permissions_and_unresolved_bindings_need_confirmation(self):
        _, instructions, data, _ = self.render()
        self.assertIn("necessary permissions and unresolved associations in one request", instructions)
        self.assertIn("competing executables, weights or routes", instructions)
        self.assertIn("pair_unconfirmed", instructions)
        self.assertIn("Never force a guess with --select and --route", instructions)
        self.assertIn("explicit approval per Filegnos scan (exact directory, --enrich 0)", instructions)
        self.assertIn("read-only DMG mount (exact image", instructions)
        self.assertIn("Select a known GGUF directly without scanning its parent", instructions)
        self.assertIn("skip only the dependent optional proposals", instructions)
        self.assertIn("--no-history", data["discover_base_argv"])
        self.assertNotIn("If paths/options remain unresolved, ask once", instructions)

    def test_project_checks_are_resolved_before_proposing_profiles(self):
        _, instructions, _, _ = self.render()
        self.assertLess(instructions.index("Reuse verified checks for this repository"),
                        instructions.index("Automatically propose detected profiles"))
        self.assertIn("project docs/CI without confirmation", instructions)
        self.assertIn("checks_configured=true and applicable", instructions)
        self.assertIn("Pass each explicit check as --check COMMAND", instructions)
        self.assertNotIn("python3 -m pytest", instructions)

    def test_empty_index_allows_one_confirmed_gguf_without_requiring_all_four_examples(self):
        fixture = test_discovery.DiscoveryTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.providers.pop("unsloth")
        fixture.providers["ds4"]["models"] = {"mistral-5-nano-reasoner": {}}
        fixture.providers["omlx"]["models"] = {"Inkling-2-Mini-8bit": {}}
        fixture.update_config()
        weights = fixture.home / "DS4/gguf/NemoChonk-Nano-Preview.gguf"
        fixture.create_gguf(weights)
        _, _, data, _ = self.render(repo=fixture.repo, target=fixture.cfg)

        def discover(key, *bindings):
            argv = data[key]
            return json.loads(fixture.launch(*argv[argv.index("discover") + 1:], *bindings))

        with patch("filegnos_inventory.Filegnos._checkpoints", return_value={}), \
                patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
            inventory = discover("inventory_argv")
            self.assertEqual(inventory["filegnos"]["checkpoint_count"], 0)
            self.assertEqual(inventory["totals"]["models"], 0)
            self.assertEqual(inventory["totals"]["routes"], 2)
            for alias in ("U_MG15", "D_Q4"):
                self.assertIn("route_missing", inventory["profiles"][alias]["issues"])

            selection = ("--select", f"D_M5N={weights}")
            focused = discover("inventory_argv", *selection)
            self.assertIn("pair_unconfirmed", focused["profiles"]["D_M5N"]["issues"])
            # Only after confirmation, bind the route and omit the unindexed MLX proposal.
            template = {"profiles": {"D_M5N": {"engine": "dwarfstar"}}}
            Path(data["candidate_template"]).write_text(json.dumps(template))
            candidate = discover("discover_base_argv", *selection, "--route", "D_M5N=ds4/mistral-5-nano-reasoner")
            self.assertEqual(set(candidate["profiles"]), {"D_M5N"})
            self.assertEqual(candidate["history_mode"], "excluded")
            self.assertTrue(candidate["checks_configured"])
            result = setup_validation.validate(Path(data["candidate_config"]), Path(data["candidate_report"]),
                                               defer_auth=True)
            self.assertTrue(result["valid"], result)

    def test_history_is_optional_authorized_and_secrets_stay_in_references(self):
        with patch.dict(os.environ, {"UNSLOTH_API_KEY": "secret-must-not-leak"}):
            prompt, instructions, data, _ = self.render()
        self.assertNotIn("secret-must-not-leak", prompt)
        self.assertIn("--no-history", data["inventory_argv"])
        self.assertIn("--with-history", data["inventory_with_history_argv"])
        self.assertIn("--no-home-search", data["inventory_with_history_argv"])
        self.assertIn("--summary", data["inventory_with_history_argv"])
        self.assertIn("Do not read shell history without separate permission", instructions)
        self.assertIn("Only request it for a specific remaining blocker", instructions)
        self.assertIn("never copy literal secrets", instructions.lower())
        self.assertIn("Never execute historical commands", instructions)

    def test_three_fresh_attempts_preserve_resolved_work_and_stop_without_progress(self):
        _, instructions, data, _ = self.render()
        self.assertEqual(data["max_attempts"], 3)
        self.assertEqual([row["number"] for row in data["attempt_artifacts"]], [1, 2, 3])
        paths = []
        for row in data["attempt_artifacts"]:
            paths.extend([row["config"], row["template"], row["report"]])
            self.assertEqual(row["report"], str(Path(row["config"]).with_suffix(".discovery.json")))
        self.assertEqual(len(set(paths)), 9)
        self.assertNotIn(data["target_config"], paths)
        self.assertNotIn(data["target_report"], paths)
        self.assertIn("initial discovery plus 2 targeted corrections", instructions)
        self.assertIn("preserving resolved settings", instructions)
        self.assertIn("If no verified progress is possible, stop immediately", instructions)
        self.assertIn("never speculate or remove a selected engine", instructions.lower())

    def test_only_verified_candidates_are_used_and_hosting_service_stays_running(self):
        _, instructions, _, _ = self.render()
        self.assertIn("only verified installed engines, complete weights and exact existing local provider/model routes", instructions)
        self.assertIn("sequence={} and fallbacks={}", instructions)
        self.assertIn("Never invent passing no-op checks", instructions)
        self.assertIn("Keep the hosting assistant/model service running", instructions)
        self.assertIn("or run tests, inference or calibration", instructions)
        self.assertIn("safe POSIX quoting", instructions)
        self.assertIn("return ONLY serve_argv as one command", instructions)
        self.assertIn("No question list, authentication reminders or extra commands", instructions)
        self.assertIn("only repeats preparation and prompt generation, without arguments", instructions)


if __name__ == "__main__":
    unittest.main()
