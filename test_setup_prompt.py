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
        candidate = target.with_name("mac.assistant-candidate.json")
        template = target.with_name("mac.assistant-template.json")
        prefix = [args["interpreter"], "-B", str(args["source"])]
        self.assertEqual(data["schema"], "smoa-agentic-setup-v1")
        self.assertEqual(data["candidate_config"], str(candidate))
        self.assertEqual(data["candidate_report"], str(candidate.with_suffix(".discovery.json")))
        self.assertEqual(data["target_report"], str(target.with_suffix(".discovery.json")))
        self.assertEqual(data["discover_base_argv"], [
            *prefix, "discover", "--no-history", "--repo", str(args["repo"]),
            "--config", str(template), "--out", str(candidate)])
        self.assertEqual(data["validate_argv"], [*prefix, "diagnose", "--strict", str(candidate)])
        self.assertEqual(data["resume_argv_if_launcher_exists"][-1], str(target))

    def test_custom_target_names_do_not_publish_to_default_mac_json(self):
        target = Path('/Users/Test User/config/special.profile.json')
        _, _, data, _ = self.render(target=target)
        self.assertEqual(data["target_config"], str(target))
        self.assertEqual(data["candidate_config"], str(target.with_name("special.profile.assistant-candidate.json")))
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
                         "do not assume the catalog/example models", "Ask for missing information",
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

    def test_publication_requires_validation_private_permissions_and_no_replace(self):
        _, instructions, _, _ = self.render()
        for required in ("configured=true", "diagnose --strict CANDIDATE", "exit 0",
                         "do not publish or claim success", "permissions 0600", "O_CREAT|O_EXCL",
                         "including dangling symlinks", "Publish the report before the configuration",
                         "ask for a new target name", "do not overwrite, delete or replace",
                         "report the partial result", "Do not launch SMoA automatically",
                         "target_config explicitly", "do not claim you wrote any file"):
            self.assertIn(required, instructions)


if __name__ == "__main__":
    unittest.main()
