"""Pure-Python core rules and transforms shared by desktop and remote scan agent.

Modules in ``lan_streamer.core`` must not import ``PySide6``, ``FastAPI``, or
SQLAlchemy ORM models so they can run safely in both the desktop GUI and
headless agent containers.
"""
