"""Point d'entrée python3 -m task_manager."""

import sys
from .main import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
