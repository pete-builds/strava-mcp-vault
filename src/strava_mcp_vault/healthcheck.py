#!/usr/bin/env python3
"""Docker HEALTHCHECK probe.

Probes ``/health``, never ``/mcp``. A bare GET on ``/mcp`` opens a transport
session, and with mcp 2.1.1 those were never closed, so a 30s probe there
leaked memory for as long as the container ran. ``/health`` needs no token and
answers 200; any other answer is unhealthy.
"""

import os
import sys
import urllib.error
import urllib.request


def check() -> int:
    port = os.environ.get("STRAVA_MCP_PORT", "18201")
    url = f"http://localhost:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 - localhost only
            return 0 if resp.status == 200 else 1
    except (urllib.error.URLError, OSError):
        return 1


def main() -> None:
    """Console-script entry point. Exits 0 when healthy, 1 otherwise."""
    sys.exit(check())


if __name__ == "__main__":
    main()
