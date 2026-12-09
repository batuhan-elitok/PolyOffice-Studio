"""Allow launching PolyOffice Studio directly via `python -m polyoffice`."""
from .web_server import main

if __name__ == "__main__":
    raise SystemExit(main())
