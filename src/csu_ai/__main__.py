"""Allow `python -m csu_ai ...` as a fallback when the console script is not on PATH."""

import sys

from csu_ai.cli import main

sys.exit(main())
