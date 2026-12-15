"""`python -m freefall ...`: the same as the ctrl-alt-speak command.

On Windows with Smart App Control on, pip's ctrl-alt-speak.exe launcher is
unsigned and gets blocked, so this is the way to start the app there."""
import sys

from .cli import main

sys.exit(main())
