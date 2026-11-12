"""Northwind observability: telemetry setup, JSON logs and redaction for every service.

Shared by the API, the backoffice and the worker, so each process reports traces,
metrics and logs the same way. Code that only records telemetry (agent_core) uses
the OpenTelemetry API directly and does nothing until a service configures it here.
"""

__version__ = "0.1.0"
