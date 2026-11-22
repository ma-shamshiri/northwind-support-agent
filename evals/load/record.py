"""Samples the cluster during a load test (evals/load/criteria.md), every 5 seconds.

    uv run python evals/load/record.py --out results/load/<run>/cluster.jsonl [--seconds N]

One JSON line per sample: the API autoscaler (replicas, CPU against its target), each
pod's CPU and memory (metrics-server), Postgres connections, Redis clients, memory
and operations per second, open event streams (Prometheus, through Grafana's
loopback ingress), the k3d node's memory and the laptop's free memory and load. Reads
only; stops after --seconds or on Ctrl-C. No model calls, no cost.
"""

import argparse
import json
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

NAMESPACE = "northwind"
PROMETHEUS = "http://grafana.northwind.localhost:8080/api/datasources/proxy/uid/prometheus"
INTERVAL_SECONDS = 5.0


def _run(*command: str) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)  # noqa: S603
    return result.stdout if result.returncode == 0 else ""


def _kubectl(*args: str) -> str:
    return _run("kubectl", "--namespace", NAMESPACE, *args)


def _hpa() -> dict[str, Any]:
    raw = _kubectl("get", "hpa", "api", "-o", "json")
    if not raw:
        return {}
    status = json.loads(raw).get("status", {})
    cpu = None
    for metric in status.get("currentMetrics") or []:
        cpu = metric.get("resource", {}).get("current", {}).get("averageUtilization")
    return {
        "replicas": status.get("currentReplicas"),
        "desired": status.get("desiredReplicas"),
        "cpu_percent": cpu,
    }


def _pods() -> dict[str, dict[str, int]]:
    pods: dict[str, dict[str, int]] = {}
    for line in _kubectl("top", "pods", "--no-headers").splitlines():
        name, cpu, memory = line.split()[:3]
        pods[name] = {"cpu_m": int(cpu.rstrip("m")), "memory_mi": int(memory.rstrip("Mi"))}
    return pods


def _postgres_connections() -> int | None:
    out = _kubectl(
        "exec",
        "postgres-0",
        "--",
        "sh",
        "-c",
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc '
        "\"select count(*) from pg_stat_activity where backend_type = 'client backend'\"",
    ).strip()
    return int(out) if out.isdigit() else None


def _redis() -> dict[str, float]:
    wanted = {"connected_clients", "used_memory", "instantaneous_ops_per_sec"}
    values: dict[str, float] = {}
    for line in _kubectl("exec", "redis-0", "--", "redis-cli", "INFO").splitlines():
        key, _, value = line.strip().partition(":")
        if key in wanted:
            values[key] = float(value)
    return values


def _open_streams() -> float | None:
    query = urllib.parse.urlencode({"query": "sum(api_streams_open)"})
    try:
        with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/query?{query}", timeout=5) as response:  # noqa: S310
            result = json.load(response)["data"]["result"]
    except (OSError, ValueError, KeyError):
        return None
    return float(result[0]["value"][1]) if result else 0.0


def _node_memory_mi() -> float | None:
    out = _run(
        "docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", "k3d-northwind-server-0"
    )
    used = out.split("/")[0].strip()
    for unit, factor in (("GiB", 1024.0), ("MiB", 1.0)):
        if used.endswith(unit):
            return round(float(used.removesuffix(unit)) * factor, 1)
    return None


def _laptop() -> dict[str, float]:
    meminfo = Path("/proc/meminfo").read_text().splitlines()
    available = next(int(line.split()[1]) for line in meminfo if line.startswith("MemAvailable"))
    load = Path("/proc/loadavg").read_text().split()
    return {"available_mi": round(available / 1024), "load_1m": float(load[0])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=float("inf"))
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + args.seconds
    with args.out.open("a", encoding="utf-8") as out:
        try:
            while time.monotonic() < end:
                tick = time.monotonic()
                sample = {
                    "at": round(time.time(), 3),
                    "hpa": _hpa(),
                    "pods": _pods(),
                    "postgres_connections": _postgres_connections(),
                    "redis": _redis(),
                    "open_streams": _open_streams(),
                    "node_memory_mi": _node_memory_mi(),
                    "laptop": _laptop(),
                }
                out.write(json.dumps(sample) + "\n")
                out.flush()
                time.sleep(max(0.0, INTERVAL_SECONDS - (time.monotonic() - tick)))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
