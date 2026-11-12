"""Northwind worker: the API's background work, in a process of its own.

- relay.py publishes the transactional outbox (API database) to Redis Streams, and
  republishes what Redis lost.
- consumer.py reads the streams with consumer groups and runs each event's handler
  at least once; handlers act exactly once (processed_events).
- notifications.py, the customer notification handler.
- jobs.py, periodic cleanup and sweeps (milestone D, checkpoint 8).

It shares the API's models and services (northwind_api) rather than copying them: the
worker is the API's code run outside a request.
"""

__version__ = "0.1.0"
