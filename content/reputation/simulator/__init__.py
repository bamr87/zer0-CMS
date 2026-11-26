"""A stand-in for Google Business Profile, for demos and tests of the reputation
app — `server.py` says what it answers and why; `demo.json` is its fictional
business and reviews. `python -m reputation.simulator --port 8765`."""

from .server import State, serve

__all__ = ["State", "serve"]
