"""Cronologie strettamente sintetiche in directory temporanee."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from history_hints import collect


class HistoryHintsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = Path("/Users/Utente Prova")

    def hints(self, *contents):
        files = []
        for n, content in enumerate(contents):
            path = self.base / f"esempio-{n}"
            path.write_text(content, encoding="utf-8")
            files.append(path)
        return collect(files, self.home)

    def test_file_in_ordine_e_righe_spezzate(self):
        self.assertEqual(self.hints(
            ': 1800000001:0;unsloth studio -H 127.0.0.1 -p 8888\n'
            ': 1800000002:4;"$HOME/bin/omlx" serve --headless \\\n'
            '  --model-dir="$HOME/Modelli MLX" --port=8123\n',
            '#1700000000\nopencode run --model omlx/org/modello:4bit "testo privato"\n'
            'opencode --model=unsloth/qwen-4 # commento\n'
        ), [
            {"engine": "unsloth", "exe": "unsloth", "port": 8888},
            {"engine": "omlx", "exe": "/Users/Utente Prova/bin/omlx", "port": 8123,
             "model_dir": "/Users/Utente Prova/Modelli MLX"},
            {"engine": "opencode", "exe": "opencode", "model_id": "omlx/org/modello:4bit"},
            {"engine": "opencode", "exe": "opencode", "model_id": "unsloth/qwen-4"},
        ])

    def test_dwarfstar_cd_solo_sulla_stessa_riga(self):
        self.assertEqual(self.hints(
            'cd ~/Dwarf\\ Star && ./ds4-server -m "pesi/Modello Q4.gguf" --ctx=8192 --port 8100\n'
            './ds4-server --model=relativo.gguf --port=8899\n'
            'cd luogo/ignoto && ./ds4-server -m prova.gguf\n'
        ), [
            {"engine": "dwarfstar", "exe": "/Users/Utente Prova/Dwarf Star/ds4-server",
             "cwd": "/Users/Utente Prova/Dwarf Star", "port": 8100, "ctx": 8192,
             "model_path": "/Users/Utente Prova/Dwarf Star/pesi/Modello Q4.gguf"},
            {"engine": "dwarfstar", "exe": "ds4-server", "port": 8899},
        ])

    def test_unsloth_nomi_e_file(self):
        self.assertEqual(self.hints(
            '/usr/bin/unsloth start opencode --model=org/Model-Q4 --ctx 16384\n'
            'unsloth start opencode --model "$HOME/Modelli/Modello 4.gguf"\n'
        ), [
            {"engine": "unsloth", "exe": "/usr/bin/unsloth", "model_id": "org/Model-Q4",
             "ctx": 16384},
            {"engine": "unsloth", "exe": "unsloth",
             "model_path": "/Users/Utente Prova/Modelli/Modello 4.gguf"},
        ])

    def test_nessuna_esecuzione_o_riga_composta(self):
        with patch("os.system", side_effect=AssertionError), \
             patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(self.hints(
                'echo opencode --model foo/bar\nbash -c "omlx serve"\n'
                'opencode --model foo/bar | cat\nomlx serve && echo ciao\n'
                'unsloth studio; ls\nomlx serve --port=$(programma)\n'
                'omlx serve --port=\x60programma\x60\nomlx serve &\n'
                'cd ~/p && ./ds4-server -m a.gguf && echo ciao\n'
                'opencode --model foo/bar > log\nopencode --model "stringa aperta\n'
                'omlx serve \\\n  | cat\n'
            ), [])

    def test_script_prompt_e_pipeline_multiriga(self):
        self.assertEqual(self.hints(
            'echo "$(\nopencode --model privato/annidato\n)"\n'
            'opencode run "prompt\nomlx serve --port 8000\naltro testo"\n'
            "cat <<'EOF'\nunsloth studio -p 9999\nEOF\n"
            'cat input |\nopencode --model privato/pipeline\n'
            'omlx serve --port=8123\n'
        ), [{"engine": "omlx", "exe": "omlx", "port": 8123}])

    def test_solo_valori_ammessi(self):
        with patch.dict(os.environ, {"SEGRETO": "non-leggere"}):
            self.assertEqual(self.hints(
                'TOKEN=privato omlx serve --api-key privato --token=privato '
                '--model-dir "$SEGRETO" --port 8900\n'
                'unsloth studio --api-key "$SEGRETO" --port 8777\n'
                'opencode run --agent plan --model foo/bar --prompt "--model=privato" '
                '-- --model privato\n'
                'omlx serve --port=99999 --ctx=-5 --api-key=privato\n'
                'unsloth start opencode --model=sk-privato\n'
            ), [
                {"engine": "omlx", "exe": "omlx", "port": 8900},
                {"engine": "unsloth", "exe": "unsloth", "port": 8777},
                {"engine": "opencode", "exe": "opencode", "model_id": "foo/bar"},
                {"engine": "omlx", "exe": "omlx"},
                {"engine": "unsloth", "exe": "unsloth"},
            ])

    def test_ignora_non_regolari_link_e_file_mancanti(self):
        real = self.base / "fittizio"
        real.write_text("omlx serve --port 8000\n", encoding="utf-8")
        link = self.base / "link"
        link.symlink_to(real)
        fifo = self.base / "pipe"
        os.mkfifo(fifo)
        self.assertEqual(collect([self.base, fifo, link, self.base / "assente"], self.home), [])


if __name__ == "__main__":
    unittest.main()
