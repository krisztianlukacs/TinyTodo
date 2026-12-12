#!/bin/sh
# Test gate: the full test suite, warnings are errors.
# TinyTodo has no third-party dependencies (stdlib only), so there is no lock to
# install from and nothing for a dependency audit to scan; the import check is
# the compile + --version call below.
set -eu
cd "$(dirname "$0")/.."
python3 -W error -c 'import py_compile; py_compile.compile("tinytodo.py", doraise=True)'
python3 -W error tinytodo.py --version
python3 -W error -m unittest discover -s tests -v
