"""Strictly synthetic histories in temporary directories."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from history_hints import collect, is_dwarfstar_name


class HistoryHintsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = Path("/Users/Test User")

    def hints(self, *contents):
        files = []
        for n, content in enumerate(contents):
            path = self.base / f"example-{n}"
            path.write_text(content, encoding="utf-8")
            files.append(path)
        return collect(files, self.home)

    def test_ordered_files_and_continued_lines(self):
        self.assertEqual(self.hints(
            ': 1800000001:0;unsloth studio -H 127.0.0.1 -p 8888\n'
            ': 1800000002:4;"$HOME/bin/omlx" serve --headless \\\n'
            '  --model-dir="$HOME/MLX Models" --port=8123\n',
            '#1700000000\nopencode run --model omlx/org/model:4bit "private text"\n'
            'opencode --model=unsloth/qwen-4 # comment\n'
        ), [
            {"engine": "unsloth", "exe": "unsloth", "port": 8888},
            {"engine": "omlx", "exe": "/Users/Test User/bin/omlx", "port": 8123,
             "model_dir": "/Users/Test User/MLX Models"},
            {"engine": "opencode", "exe": "opencode", "model_id": "omlx/org/model:4bit"},
            {"engine": "opencode", "exe": "opencode", "model_id": "unsloth/qwen-4"},
        ])

    def test_dwarfstar_cd_only_on_same_line(self):
        self.assertEqual(self.hints(
            'cd ~/Dwarf\\ Star && ./ds4-server -m "weights/Model Q4.gguf" --ctx=8192 --port 8100\n'
            './ds4-server --model=relative.gguf --port=8899\n'
            'cd unknown/location && ./ds4-server -m test.gguf\n'
        ), [
            {"engine": "dwarfstar", "exe": "/Users/Test User/Dwarf Star/ds4-server",
             "cwd": "/Users/Test User/Dwarf Star", "port": 8100, "ctx": 8192,
             "model_path": "/Users/Test User/Dwarf Star/weights/Model Q4.gguf"},
            {"engine": "dwarfstar", "exe": "ds4-server", "port": 8899,
             "relative_exe": "./ds4-server", "relative_model_path": "relative.gguf"},
        ])

    def test_unsloth_names_and_files(self):
        self.assertEqual(self.hints(
            '/usr/bin/unsloth start opencode --model=org/Model-Q4 --ctx 16384\n'
            'unsloth start opencode --model "$HOME/Models/Model 4.gguf"\n'
        ), [
            {"engine": "unsloth", "exe": "/usr/bin/unsloth", "model_id": "org/Model-Q4",
             "ctx": 16384},
            {"engine": "unsloth", "exe": "unsloth",
             "model_path": "/Users/Test User/Models/Model 4.gguf"},
        ])

    def test_uv_launches_keep_service_options_and_project_context(self):
        with patch("os.system", side_effect=AssertionError), \
             patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(self.hints(
                'uv run --python 3.12 unsloth studio --port 8888\n'
                'cd ~/Studio && uv run --no-sync unsloth start opencode '
                '--model ./models/Model.gguf\n'
                '"$HOME/.local/bin/uv" --directory "$HOME/MLX" run '
                '--frozen omlx serve --model-dir ./models --port=8123\n'
                'uv run --project "$HOME/Other MLX" --python=3.13 '
                'omlx serve --model-dir "$HOME/Weights"\n'
            ), [
                {"engine": "unsloth", "exe": "unsloth", "runner": "uv-run", "port": 8888},
                {"engine": "unsloth", "exe": "unsloth", "runner": "uv-run",
                 "cwd": "/Users/Test User/Studio", "model_path": "/Users/Test User/Studio/models/Model.gguf"},
                {"engine": "omlx", "exe": "omlx", "runner": "uv-run", "port": 8123,
                 "cwd": "/Users/Test User/MLX", "model_dir": "/Users/Test User/MLX/models"},
                {"engine": "omlx", "exe": "omlx", "runner": "uv-run",
                 "project": "/Users/Test User/Other MLX", "model_dir": "/Users/Test User/Weights"},
            ])

    def test_uv_project_does_not_change_relative_model_paths(self):
        self.assertEqual(self.hints(
            'cd ~/Working && uv run --project ~/Project omlx serve --model-dir ./models\n'
            'uv run --project ~/Project omlx serve --model-dir ./unknown\n'
        ), [
            {"engine": "omlx", "exe": "omlx", "runner": "uv-run",
             "cwd": "/Users/Test User/Working", "project": "/Users/Test User/Project",
             "model_dir": "/Users/Test User/Working/models"},
            {"engine": "omlx", "exe": "omlx", "runner": "uv-run", "project": "/Users/Test User/Project",
             "relative_model_dir": "./unknown"},
        ])

    def test_ds4_relative_launch_and_plain_exec_wrapper(self):
        self.assertEqual(self.hints(
            './ds4 -m "gguf/Local Coder.gguf" --port 8118 --ctx 16384\n'
            'exec ./ds4 --model=weights/Other.gguf --port=8120\n'
            'cd ~/DwarfStar && exec ./ds4 -m weights/Other.gguf\n'
        ), [
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
             "relative_model_path": "gguf/Local Coder.gguf", "port": 8118, "ctx": 16384},
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
             "relative_model_path": "weights/Other.gguf", "port": 8120},
            {"engine": "dwarfstar", "exe": "/Users/Test User/DwarfStar/ds4",
             "cwd": "/Users/Test User/DwarfStar",
             "model_path": "/Users/Test User/DwarfStar/weights/Other.gguf"},
        ])

    def test_ds4_variants_need_launch_evidence_and_exclude_data_names(self):
        self.assertEqual(self.hints(
            './ds4-metal -m weights/model.gguf --port 8100\n'
            './ds4-helper --help\n'
            './ds4-source.cpp -m weights/model.gguf\n'
            './ds4-weights.gguf --port 8100\n'
            'echo ./ds4 --port 8100\n'
            'exec -a ds4 ./other --port 8100\n'
        ), [{"engine": "dwarfstar", "exe": "ds4-metal", "relative_exe": "./ds4-metal",
             "relative_model_path": "weights/model.gguf", "port": 8100}])
        for name in ("ds4", "ds4-server", "ds4-metal", "ds4_server"):
            self.assertTrue(is_dwarfstar_name(name))
        for name in ("ds40", "other-ds4", "ds4-x.gguf", "ds4-x.c", "ds4-x.log", "../ds4"):
            self.assertFalse(is_dwarfstar_name(name))

    def test_relative_hints_never_inherit_cd_from_other_records_or_sessions(self):
        self.assertEqual(self.hints(
            'cd ~/Unrelated\n./ds4 -m ../weights/model.gguf\n',
            './ds4 -m models/model.gguf\n'
        ), [
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
             "relative_model_path": "../weights/model.gguf"},
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
             "relative_model_path": "models/model.gguf"},
        ])

    def test_relative_hints_keep_only_safe_last_options(self):
        self.assertEqual(self.hints(
            './ds4 -m old.gguf --model ~/Models/new.gguf\n'
            './ds4 -m "$SECRET/model.gguf" --api-key private\n'
            'omlx serve --model-dir ./old --model-dir "$SECRET"\n'
        ), [
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
             "model_path": "/Users/Test User/Models/new.gguf"},
            {"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4"},
            {"engine": "omlx", "exe": "omlx"},
        ])

    def test_dwarfstar_launch_flags_are_whitelisted_and_stably_ordered(self):
        hints = self.hints(
            'ds4-server --mtp-timing --metal -m ~/Models/local.gguf --mtp '
            '--ssd-streaming --mtp --ssd-streaming-cache-experts=4000 --port 8118\n'
            'omlx serve --ssd-streaming --mtp --ssd-streaming-cache-experts=32GB --port 8120\n'
            'opencode --mtp --ssd-streaming --model local/model\n')
        self.assertEqual(hints[0]["launch_args"], [
            "--ssd-streaming", "--mtp", "--mtp-timing", "--ssd-streaming-cache-experts", "4000"])
        self.assertEqual(hints[0]["model_path"], "/Users/Test User/Models/local.gguf")
        self.assertEqual(hints[0]["port"], 8118)
        self.assertNotIn("launch_args_unresolved", hints[0])
        for hint in hints[1:]:
            self.assertNotIn("launch_args", hint)
            self.assertNotIn("launch_args_unresolved", hint)

    def test_dwarfstar_cache_accepts_counts_and_integer_gb_budgets(self):
        cases = {"00032gB": "32GB", "4000": "4000", "4294967295": "4294967295",
                 "17179869183GB": "17179869183GB"}
        for value, expected in cases.items():
            with self.subTest(value=value):
                hint, = self.hints(f'ds4-server --ssd-streaming-cache-experts {value}\n')
                self.assertEqual(hint["launch_args"], ["--ssd-streaming-cache-experts", expected])
                self.assertNotIn("launch_args_unresolved", hint)

    def test_dwarfstar_invalid_cache_is_private_and_does_not_hide_port(self):
        for value in ("$ESPERTI", "${ESPERTI}", "sk-private", "0", "0GB", "-3", "1.5GB",
                      "4294967296", "17179869184GB", "NaN", "32TB", "private words"):
            with self.subTest(value=value), patch.dict(os.environ, {"ESPERTI": "secret-contents"}), \
                 patch("os.system", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
                hint, = self.hints(
                    f'ds4-server --metal -m "$MODELLO" --ssd-streaming --mtp '
                    f'--ctx $CTX --ssd-streaming-cache-experts "{value}" --host 127.0.0.1 --port 8123\n')
                self.assertEqual(hint, {"engine": "dwarfstar", "exe": "ds4-server", "port": 8123,
                                       "launch_args": ["--ssd-streaming", "--mtp"],
                                       "launch_args_unresolved": True})

    def test_dwarfstar_cache_last_value_wins_or_cancels_previous(self):
        first, invalid, recovered, missing = self.hints(
            'ds4-server --ssd-streaming-cache-experts 4000 --ssd-streaming-cache-experts=32GB\n'
            'ds4-server --ssd-streaming-cache-experts 4000 --ssd-streaming-cache-experts "$ESPERTI"\n'
            'ds4-server --ssd-streaming-cache-experts "$ESPERTI" --ssd-streaming-cache-experts 2000\n'
            'ds4-server --ssd-streaming-cache-experts 4000 --ssd-streaming-cache-experts\n')
        self.assertEqual(first["launch_args"], ["--ssd-streaming-cache-experts", "32GB"])
        self.assertEqual(recovered["launch_args"], ["--ssd-streaming-cache-experts", "2000"])
        self.assertNotIn("launch_args_unresolved", recovered)
        for hint in (invalid, missing):
            self.assertNotIn("launch_args", hint)
            self.assertTrue(hint["launch_args_unresolved"])

    def test_dwarfstar_launch_options_in_secrets_prompts_or_after_separator_are_ignored(self):
        hints = self.hints(
            'ds4-server --api-key "--mtp" --prompt "--ssd-streaming" --port 8123 '
            '-- --mtp-timing --ssd-streaming-cache-experts 100\n'
            'ds4-server -- --ssd-streaming-cache-experts "$ESPERTI"\n'
            'ds4-server --mtp=false --ssd-streaming=yes\n')
        self.assertEqual(hints, [
            {"engine": "dwarfstar", "exe": "ds4-server", "port": 8123},
            {"engine": "dwarfstar", "exe": "ds4-server"},
            {"engine": "dwarfstar", "exe": "ds4-server"},
        ])

    def test_uv_tool_and_uvx(self):
        self.assertEqual(self.hints(
            'uv tool run --from unsloth unsloth studio --port 8888\n'
            'uvx --python=3.12 --from=omlx omlx serve --model-dir ~/Weights\n'
            'uv run --with unsloth -- unsloth studio --port 8889\n'
        ), [
            {"engine": "unsloth", "exe": "unsloth", "runner": "uv-tool", "port": 8888},
            {"engine": "omlx", "exe": "omlx", "runner": "uv-tool", "model_dir": "/Users/Test User/Weights"},
            {"engine": "unsloth", "exe": "unsloth", "runner": "uv-run", "port": 8889},
        ])

    def test_uv_unknown_options_and_non_launches_are_not_inferred(self):
        self.assertEqual(self.hints(
            'uv tool install unsloth\n'
            'uv add omlx\n'
            'uv run --unknown omlx serve --port 1234\n'
            'uv run --python unsloth studio --port 1234\n'
            'uv run --project "$SECRET" omlx serve --port 1234\n'
            'uv run --project ~/Models\n'
            'uv run python -c "unsloth studio"\n'
            'uv run bash -c "omlx serve"\n'
            'uv run omlx serve --port=$(program)\n'
            'uv run omlx serve | cat\n'
            'uv run --from\n'
        ), [])

    def test_no_execution_or_compound_lines(self):
        with patch("os.system", side_effect=AssertionError), \
             patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(self.hints(
                'echo opencode --model foo/bar\nbash -c "omlx serve"\n'
                'opencode --model foo/bar | cat\nomlx serve && echo hello\n'
                'unsloth studio; ls\nomlx serve --port=$(program)\n'
                'omlx serve --port=\x60program\x60\nomlx serve &\n'
                'cd ~/p && ./ds4-server -m a.gguf && echo hello\n'
                'opencode --model foo/bar > log\nopencode --model "open string\n'
                'omlx serve \\\n  | cat\n'
            ), [])

    def test_multiline_scripts_prompts_and_pipelines(self):
        self.assertEqual(self.hints(
            'echo "$(\nopencode --model private/nested\n)"\n'
            'opencode run "prompt\nomlx serve --port 8000\nmore text"\n'
            "cat <<'EOF'\nunsloth studio -p 9999\nEOF\n"
            'cat input |\nopencode --model private/pipeline\n'
            'omlx serve --port=8123\n'
        ), [{"engine": "omlx", "exe": "omlx", "port": 8123}])

    def test_allowed_values_only(self):
        with patch.dict(os.environ, {"SECRET": "do-not-read"}):
            self.assertEqual(self.hints(
                'TOKEN=private omlx serve --api-key private --token=private '
                '--model-dir "$SECRET" --port 8900\n'
                'unsloth studio --api-key "$SECRET" --port 8777\n'
                'opencode run --agent plan --model foo/bar --prompt "--model=private" '
                '-- --model private\n'
                'omlx serve --port=99999 --ctx=-5 --api-key=private\n'
                'unsloth start opencode --model=sk-private\n'
            ), [
                {"engine": "omlx", "exe": "omlx", "port": 8900},
                {"engine": "unsloth", "exe": "unsloth", "port": 8777},
                {"engine": "opencode", "exe": "opencode", "model_id": "foo/bar"},
                {"engine": "omlx", "exe": "omlx"},
                {"engine": "unsloth", "exe": "unsloth"},
            ])

    def test_ignores_nonregular_files_links_and_missing_files(self):
        real = self.base / "synthetic"
        real.write_text("omlx serve --port 8000\n", encoding="utf-8")
        link = self.base / "link"
        link.symlink_to(real)
        fifo = self.base / "pipe"
        os.mkfifo(fifo)
        self.assertEqual(collect([self.base, fifo, link, self.base / "missing"], self.home), [])


if __name__ == "__main__":
    unittest.main()
