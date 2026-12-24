#!/usr/bin/env python3
"""The whole engine, run from this folder. Standard library only: nothing to install."""
import os
import sys

if sys.version_info < (3, 9):
    sys.exit("habits needs Python 3.9 or newer; this is " + sys.version.split()[0])
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from agent_habits.cli import main  # noqa: E402

if __name__ == "__main__":  # worker processes import this file again
    main()
