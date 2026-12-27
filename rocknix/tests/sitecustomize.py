# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The rocknix suite runs with this directory on PYTHONPATH (PYTHONPATH=../src:.:tests): no test reaches
the network. The guard is the src suite's (tests/netguard.py), loaded by path."""
import importlib.util
from pathlib import Path
import sys

_spec = importlib.util.spec_from_file_location('netguard', Path(__file__).resolve().parents[2] / 'tests' / 'netguard.py')
netguard = sys.modules['netguard'] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(netguard)
netguard.install()
