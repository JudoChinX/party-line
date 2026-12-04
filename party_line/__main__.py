"""Run the command line with `python3 -m party_line`."""

from __future__ import annotations

import sys

from party_line import cli

if __name__ == '__main__':
    sys.exit(cli.main())
