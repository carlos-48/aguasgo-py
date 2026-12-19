"""Allow ``python -m aguasgo``."""

import sys

from .cli import main

sys.exit(main())
