"""`python -m toolkit.trailer` opens the Cutline window (the commands live in cli.py, so the built app has them)."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
