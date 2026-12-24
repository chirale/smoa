"""Agentic setup prompts carry paths as data and require verified publication."""
import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess
import unittest
from unittest.mock import patch

import setup_prompt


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
            *prefix, "discover", "--no-history", "--repo", str(args["repo"]),
            "--config", str(template), "--out", str(candidate)])
        self.assertEqual(data["inventory_argv"], [*prefix, "discover", "--inventory-only", "--no-history",
                                                   "--repo", str(args["repo"])])
        self.assertEqual(data["validate_argv"], [*prefix, "validate-setup", str(candidate),
                                                  "--report", data["candidate_report"], "--json"])
        self.assertEqual(data["publish_argv"], [*prefix, "publish-setup", str(candidate),
                                                 "--report", data["candidate_report"], "--out", str(target),
                                                 "--replace-scaffold"])
        self.assertEqual(data["resume_argv_if_launcher_exists"][-1], str(target))

    def test_custom_target_names_do_not_publish_to_default_mac_json(self):
        target = Path('/Users/Test User/config/special.profile.json')
        _, _, data, _ = self.render(target=target)
        self.assertEqual(data["target_config"], str(target))
        self.assertEqual(data["candidate_config"], str(target.with_name("special.profile.assistant-candidate-1.json")))
        self.assertEqual(data["target_report"], str(target.with_name("special.profile.discovery.json")))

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
        self.assertIn("Pass command arrays directly without a shell", instructions)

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
        self.assertIn("If you lack filesystem/command tools", prompt)
        self.assertIn("launcher_candidate", data)

    def test_setup_requires_real_candidates_and_explicit_missing_information(self):
        _, instructions, _, _ = self.render()
        for required in ("only verified installed engines/models", "sequence={} and fallbacks={}",
                         "do not assume the catalog/example models", "Ask only for missing information",
                         "ambiguous model/route pairings", "do not invent facts or passing no-op checks",
                         "~/.opencode/bin/opencode", "HTTP server ds4-server",
                         "--select PROFILE=WEIGHTS", "--route PROFILE=PROVIDER/MODEL",
                         "--bin SERVICE=EXECUTABLE", "--check COMMAND"):
            self.assertIn(required, instructions)

    def test_setup_preserves_credentials_and_requires_separate_history_authorization(self):
        with patch.dict(os.environ, {"UNSLOTH_API_KEY": "secret-must-not-leak", "OMLX_API_KEY": "other-secret"}):
            prompt, instructions, _, _ = self.render()
        self.assertNotIn("secret-must-not-leak", prompt)
        self.assertNotIn("other-secret", prompt)
        for required in ("existing OpenCode environment/file/provider references", "Never copy literal API keys",
                         "Do not read shell history unless the user separately authorizes it",
                         "Do not install/download", "execute historical commands",
                         "only when verified for those exact weights and executable"):
            self.assertIn(required, instructions)

    def test_publication_uses_fresh_validation_and_protects_existing_configs(self):
        _, instructions, data, _ = self.render()
        self.assertEqual(data["expected_scaffold_marker"],
                         {"state": "awaiting_agent", "schema": "smoa-scaffold-v1"})
        for required in ("configured=true", "validate-setup CANDIDATE --report REPORT --json", "valid=true",
                         "exit 0", "publish-setup CANDIDATE --report REPORT --out TARGET --replace-scaffold",
                         "revalidates fresh", "permissions 0600", "Do not publish by manual copy/move",
                         "New destinations use exclusive creation", "protects and backs up that scaffold",
                         "not permission to replace a completed configuration", "including a symlink",
                         "ask for a new target name", "do not overwrite, delete or replace",
                         "report the partial result", "Do not launch SMoA automatically",
                         "target_config explicitly", "do not claim you wrote any file"):
            self.assertIn(required, instructions)

    def test_interview_uses_the_host_harness_and_remembers_real_user_answers(self):
        _, instructions, _, _ = self.render()
        for required in ("Speak in the user's language", "Begin with a short interview",
                         "inside this assistant's chat/harness", "not a new SMoA terminal menu",
                         "question tool with selectable answers if available", "otherwise ask concise questions in chat",
                         "Wait for the user's answer", "never infer or submit it on their behalf",
                         "remembering answers", "OpenCode, Unsloth Studio, oMLX and DwarfStar",
                         "yes / no / not sure", "selected for SMoA",
                         "CLI/system PATH, pip/venv/uv, source checkout, .app or DMG",
                         "OpenCode is required", "Exclude unselected engines", "do not reinstall automatically"):
            self.assertIn(required, instructions)

    def test_app_and_dmg_paths_are_evidence_not_guessed_server_commands(self):
        _, instructions, _, _ = self.render()
        for required in ("whether the image is mounted", "copied persistently", "how the user starts it",
                         "do not mount, copy or install it yourself", "never invent bundle paths",
                         "a .dmg or GUI launcher as a serve executable", "without a manageable server CLI",
                         "supported CLI or explicit exclusion", "attaching to an already-running external service"):
            self.assertIn(required, instructions)

    def test_five_fresh_numbered_attempts_and_bounded_correction_loop(self):
        _, instructions, data, _ = self.render()
        self.assertEqual(data["max_attempts"], 5)
        attempts = data["attempt_artifacts"]
        self.assertEqual([row["number"] for row in attempts], [1, 2, 3, 4, 5])
        all_paths = []
        for number, row in enumerate(attempts, 1):
            self.assertEqual(Path(row["config"]).name, f"mac.assistant-candidate-{number}.json")
            self.assertEqual(Path(row["template"]).name, f"mac.assistant-template-{number}.json")
            self.assertEqual(row["report"], str(Path(row["config"]).with_suffix(".discovery.json")))
            all_paths.extend([row["config"], row["template"], row["report"]])
        self.assertEqual(len(set(all_paths)), 15)
        self.assertNotIn(data["target_config"], all_paths)
        self.assertNotIn(data["target_report"], all_paths)
        for required in ("correct only verified values", "regenerate discovery and rerun validation",
                         "including launch flags", "never alter a candidate after validating it",
                         "Do not silence checks or remove a selected engine", "recur twice without verified progress",
                         "ask one compact block of questions and suspend", "After 5 attempts, stop",
                         "No tests, inference or calibration run automatically"):
            self.assertIn(required, instructions)

    def test_hosting_model_remains_active_until_manual_terminal_handoff(self):
        _, instructions, _, _ = self.render()
        for required in ("has already bootstrapped SMoA/Python/uv", "do not reinstall that runtime",
                         "may differ from the engines/models selected for SMoA",
                         "Keep the hosting assistant and its inference service running",
                         "Do not require the hosting model to become an SMoA runtime candidate",
                         "graphical assistant with filesystem and terminal tools",
                         "do not change harness permissions automatically", "At this final handoff",
                         "only when ready to start SMoA calibration", "do not stop it yourself",
                         "exact next command for the user to run manually", "safe POSIX quoting"):
            self.assertIn(required, instructions)


if __name__ == "__main__":
    unittest.main()
