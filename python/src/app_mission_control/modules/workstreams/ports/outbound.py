"""Driven ports: what this module needs from the outside world.

None of its own: it reads the latest snapshots through the ``snapshots`` module's inbound port
(``SnapshotsUseCases.latest``) and the time through ``common``'s ``Clock``.
"""
