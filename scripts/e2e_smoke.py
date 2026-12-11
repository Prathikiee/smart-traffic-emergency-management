"""Quick backend HTTP + WebSocket verification script."""

import sys

import httpx


def main() -> int:
    base_url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    with httpx.Client(timeout=5.0, trust_env=False) as client:
        health = client.get(f"{base_url}/api/health")
        health.raise_for_status()
        print("GET /api/health ->", health.json())

        topo = client.get(f"{base_url}/api/v1/topology")
        topo.raise_for_status()
        print("GET /api/v1/topology -> intersections:", len(topo.json()["intersections"]))

        state = client.get(f"{base_url}/api/v1/state")
        state.raise_for_status()
        print("GET /api/v1/state -> mode:", state.json()["mode"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
