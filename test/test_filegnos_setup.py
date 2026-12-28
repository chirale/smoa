"""Unavailable clients fail before any changes and give a direct recovery command."""
from contextlib import redirect_stderr, redirect_stdout
import io
import sys
import unittest
from unittest.mock import patch

import smoa


class MissingClientTest(unittest.TestCase):
    def setUp(self):
        # Never delegate a negative test to the machine's actual managed client.
        self.enterContext(patch("filegnos_setup.existing_interpreter", return_value=None))

    def test_missing_python_client_stops_before_discovery_or_writes(self):
        for args in (["filegnos-check"], ["install"], ["discover", "--no-history"], ["inventory"],
                     ["serve"], ["benchmark"], ["probe"], ["run", "--skip-calibration"]):
            with self.subTest(args=args), patch.dict(sys.modules, {"filegnos.ipc": None}), \
                    patch("sys.argv", ["smoa.py", *args]), patch("sys.stdin", io.StringIO("c\n")), \
                    patch("os.umask"), patch("filegnos_setup.prepare", side_effect=AssertionError), \
                    patch("discovery.choose_sources", side_effect=AssertionError), \
                    redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out, \
                    self.assertRaises(SystemExit) as stopped:
                smoa.main()
            self.assertEqual(stopped.exception.code, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("cannot import the Filegnos client", err.getvalue())
            self.assertIn("filegnos-prepare", err.getvalue())
            self.assertEqual(err.getvalue().count("SMoA requires Filegnos"), 1)
