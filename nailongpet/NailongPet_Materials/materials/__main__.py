"""Allow ``python -m materials`` to open the standalone panel."""
from .panel import main

if __name__ == "__main__":
    raise SystemExit(main())
