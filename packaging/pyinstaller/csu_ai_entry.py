"""PyInstaller entry point for the frozen `csu-ai` sidecar."""

import sys

from csu_ai.cli import main

if __name__ == "__main__":
    sys.exit(main())
