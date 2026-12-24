"""X-ray: read the running game's engine state, and control it from other programs.

* `process.py`: read-only access to the game's memory (Linux/Proton and Windows).
* `engine.py`: finds the engine's objects and turns them into a `Snapshot`.
* `session.py`: polls the engine, records events and drives the virtual pad.
* `server.py`: the same things over HTTP on this computer.

An agent using this sees far more than a player does, so nothing done through
it is a benchmark result. The benchmark backends do not use it.
"""
