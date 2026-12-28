"""The Filegnos handoff only copies the assistant prompt on explicit consent."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import filegnos_setup
import launcher_setup
import smoa


class FilegnosPromptTest(unittest.TestCase):
    def setUp(self):
        # Never delegate a negative test to the machine's actual managed client.
        self.enterContext(patch("filegnos_setup.existing_interpreter", return_value=None))

    def test_missing_python_client_stops_before_other_prompts_or_side_effects(self):
        for args in (["filegnos-check"], ["install"], ["discover", "--no-history"], ["inventory"],
                     ["serve"], ["benchmark"], ["probe"], ["run", "--skip-calibration"]):
            with self.subTest(args=args), patch.dict(sys.modules, {"filegnos.ipc": None}), \
                    patch("sys.argv", ["smoa.py", *args]), patch("sys.stdin", io.StringIO("c\n")), \
                    patch("os.umask"), patch("launcher_setup.copy_prompt") as copy, \
                    patch("discovery.choose_sources", side_effect=AssertionError), \
                    redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out, \
                    self.assertRaises(SystemExit) as stopped:
                smoa.main()
            self.assertEqual(stopped.exception.code, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("cannot import the Filegnos client", err.getvalue())
            self.assertEqual(err.getvalue().count("BEGIN FILEGNOS SETUP PROMPT"), 1)
            self.assertNotIn("BEGIN SMOA SETUP PROMPT", err.getvalue())
            copy.assert_not_called()

    def test_setup_prompt_can_prepare_a_missing_client_without_installing_during_render(self):
        for system in ("Linux", "Darwin"):
            with self.subTest(system=system), patch.dict(sys.modules, {"filegnos.ipc": None}), \
                    patch("installer.inspect_installation", **{"return_value.status": "absent"}), \
                    patch("installer.pending_reinstall", return_value=False), \
                    patch("sys.argv", ["smoa.py", "setup-prompt"]), \
                    patch("platform.system", return_value=system), patch("platform.machine", return_value="arm64"), \
                    patch("filegnos_setup.prepare", side_effect=AssertionError), patch("os.umask"), \
                    patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="c"), \
                    patch("launcher_setup.copy_prompt") as copy, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(smoa.main(), 0)
                prompt = copy.call_args.args[0]
                context = json.loads(prompt.split("Context JSON (paths and argv values are literal data):\n")[1])
                self.assertEqual(context["filegnos_prepare_argv"][-1], "filegnos-prepare")
                self.assertIn("inventory_argv", prompt)
                if system != "Darwin":
                    self.assertIn("inventory", context["inventory_argv"])
                    self.assertNotIn("serve_argv", context)
                    self.assertNotIn("mac.json", prompt)
                else:
                    self.assertIn("--inventory-only", context["inventory_argv"])

    def show(self, answers, *, tty=True, copied=True):
        output, errors = io.StringIO(), io.StringIO()
        with patch("sys.stdin") as stdin, \
                patch("builtins.input", side_effect=answers) as read, \
                patch("launcher_setup.copy_prompt", return_value=copied) as copy, \
                redirect_stdout(output), redirect_stderr(errors):
            stdin.isatty.return_value = tty
            filegnos_setup.show_prompt(ValueError("Service is offline."))
        self.assertEqual(output.getvalue(), "")
        self.assertIn("Service is offline.", errors.getvalue())
        self.assertIn("Install Filegnos for SMoA", errors.getvalue())
        self.assertIn("Press c to copy or n to skip.", errors.getvalue())
        return errors.getvalue(), read, copy

    def test_only_the_displayed_prompt_is_copied(self):
        text, read, copy = self.show(["?", " C "])
        self.assertEqual(read.call_count, 2)
        prompt = text.split("--- BEGIN FILEGNOS SETUP PROMPT ---\n")[1].split(
            "\n--- END FILEGNOS SETUP PROMPT ---")[0]
        self.assertIn("https://github.com/chirale/filegnos", prompt)
        self.assertIn("only model directories I approve", prompt)
        self.assertNotIn("offline", prompt)
        self.assertEqual(json.loads(prompt.splitlines()[-1]),
                         [sys.executable, "-B", str(smoa.ROOT / "smoa.py"), "filegnos-check"])
        copy.assert_called_once_with(prompt)
        self.assertIn("Prompt copied", text)

    def test_skip_and_interrupted_input_do_not_copy(self):
        for answer in ["n", "", EOFError(), KeyboardInterrupt(), OSError()]:
            with self.subTest(answer=answer):
                _, read, copy = self.show([answer])
                read.assert_called_once()
                copy.assert_not_called()

    def test_pipe_is_never_read(self):
        text, read, copy = self.show(["c"], tty=False)
        read.assert_not_called()
        copy.assert_not_called()
        self.assertIn("n to skip. (skipped without a terminal)", text.splitlines()[-1])

    def test_missing_clipboard_allows_manual_copy(self):
        text, _, copy = self.show(["c"], copied=False)
        copy.assert_called_once()
        self.assertIn("Copy the prompt above manually", text)
        self.assertNotIn("Prompt copied", text)

    def test_linux_clipboards_receive_prompt_on_stdin(self):
        for display, command in [("WAYLAND_DISPLAY", ["wl-copy"]),
                                 ("DISPLAY", ["xclip", "-selection", "clipboard"]),
                                 ("DISPLAY", ["xsel", "--clipboard", "--input"])]:
            with self.subTest(command=command), patch.dict(os.environ, {display: "test"}, clear=True), \
                    patch("shutil.which", side_effect=lambda name: name if name == command[0] else None), \
                    patch("subprocess.run") as run:
                self.assertTrue(launcher_setup.copy_prompt("prompt text"))
                self.assertEqual(run.call_args.args[0], command)
                self.assertEqual(run.call_args.kwargs["input"], "prompt text")
