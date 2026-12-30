"""Specialist agents.

Each one has a single responsibility, a Pydantic output schema, a versioned
prompt on disk, a model chosen by task role, and no tools unless explicitly
granted. The shared contract lives in :mod:`app.agents.base`; what it
requires and why is set out in ``docs/AGENT_DESIGN.md``.

Import contract **C2** forbids anything here from touching
``app.repositories`` or ``app.database``: an agent reads untrusted document
text, and the one thing it must not be able to do is write to the database
on the strength of what that text said.
"""
