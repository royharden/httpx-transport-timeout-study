"""Timeout extensions on the pinned httpx MockTransport.

The handler runs in-process. No socket, no page cursor, no live host.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

import httpcore
import httpx


PINNED_VERSION = "0.28.1"
PROBE_URL = "https://timeout.example.invalid/probe"
DEFAULT_TIMEOUT = {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 5.0}
FINE_TIMEOUT = {"connect": 60.0, "read": 10.0, "write": 10.0, "pool": 10.0}
DISABLED_TIMEOUT = {"connect": None, "read": None, "write": None, "pool": None}
PRESET_TIMEOUT = {"connect": 0.25, "read": 0.5, "write": 0.75, "pool": None}
PHASE_TIMEOUT = {"connect": 2.0, "read": 3.0, "write": 4.0, "pool": 5.0}
PHASES = {
    "connect": httpx.ConnectTimeout,
    "read": httpx.ReadTimeout,
    "write": httpx.WriteTimeout,
    "pool": httpx.PoolTimeout,
}
PIN_FILES = (
    "_transports/mock.py",
    "_config.py",
    "_exceptions.py",
    "_client.py",
    "__version__.py",
)


class ProbeFailure(Exception):
    """The pinned library identity could not be shown."""


def _digest(path: Path) -> str:
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def prove_pin(upstream: Path) -> dict[str, str]:
    if httpx.__version__ != PINNED_VERSION:
        raise ProbeFailure(f"httpx {httpx.__version__} != {PINNED_VERSION}")
    package = Path(httpx.__file__).resolve().parent
    hashes: dict[str, str] = {}
    for rel in PIN_FILES:
        installed = package / rel
        pinned = upstream / "httpx" / rel
        if not installed.is_file() or not pinned.is_file():
            raise ProbeFailure(f"missing {rel}")
        installed_hash = _digest(installed)
        if installed_hash != _digest(pinned):
            raise ProbeFailure(f"byte mismatch {rel}")
        hashes[rel] = installed_hash
    if Path(httpcore.__file__).resolve().name != "__init__.py":
        raise ProbeFailure("httpcore import is not the installed package")
    return {"version": httpx.__version__, **hashes}


def _client(handler, **kwargs) -> httpx.Client:
    kwargs.setdefault("transport", httpx.MockTransport(handler))
    kwargs.setdefault("trust_env", False)
    return httpx.Client(**kwargs)


def _record(name: str, observed: object, expected: object) -> dict[str, object]:
    return {
        "name": name,
        "ok": observed == expected,
        "observed": observed,
        "expected": expected,
    }


def _seen_timeout(handler_box: dict[str, object]):
    def handler(request: httpx.Request) -> httpx.Response:
        handler_box["timeout"] = dict(request.extensions["timeout"])
        return httpx.Response(204)

    return handler


def case_client_default(drop_extension: bool) -> dict[str, object]:
    seen: dict[str, object] = {}
    with _client(_seen_timeout(seen)) as client:
        response = client.get(PROBE_URL)
        open_during = not client.is_closed
    observed = {
        "status": response.status_code,
        "timeout": seen.get("timeout"),
        "open_during": open_during,
        "closed_after": client.is_closed,
    }
    expected_timeout: object = "absent" if drop_extension else DEFAULT_TIMEOUT
    expected = {
        "status": 204,
        "timeout": expected_timeout,
        "open_during": True,
        "closed_after": True,
    }
    return _record("client_default", observed, expected)


def case_fine_tune() -> dict[str, object]:
    seen: dict[str, object] = {}
    timeout = httpx.Timeout(10.0, connect=60.0)
    with _client(_seen_timeout(seen), timeout=httpx.Timeout(5.0)) as client:
        response = client.get(PROBE_URL, timeout=timeout)
    observed = {"status": response.status_code, "timeout": seen.get("timeout")}
    return _record("request_fine_tune", observed, {"status": 204, "timeout": FINE_TIMEOUT})


def case_disabled() -> dict[str, object]:
    seen: dict[str, object] = {}
    with _client(_seen_timeout(seen), timeout=httpx.Timeout(5.0)) as client:
        response = client.get(PROBE_URL, timeout=None)
    observed = {"status": response.status_code, "timeout": seen.get("timeout")}
    return _record(
        "request_disabled",
        observed,
        {"status": 204, "timeout": DISABLED_TIMEOUT},
    )


def case_extension_kept() -> dict[str, object]:
    seen: dict[str, object] = {}
    preset = dict(PRESET_TIMEOUT)
    with _client(_seen_timeout(seen), timeout=httpx.Timeout(5.0)) as client:
        response = client.get(
            PROBE_URL,
            timeout=httpx.Timeout(9.0),
            extensions={"timeout": preset},
        )
    observed = {"status": response.status_code, "timeout": seen.get("timeout")}
    return _record(
        "extension_kept",
        observed,
        {"status": 204, "timeout": PRESET_TIMEOUT},
    )


def case_bare_send() -> dict[str, object]:
    seen: dict[str, object] = {}
    request = httpx.Request("GET", PROBE_URL)
    with _client(_seen_timeout(seen), timeout=httpx.Timeout(5.0)) as client:
        response = client.send(request)
    observed = {"status": response.status_code, "timeout": seen.get("timeout")}
    return _record("bare_request_send", observed, {"status": 204, "timeout": DEFAULT_TIMEOUT})


def case_wall_clock() -> dict[str, object]:
    seen: dict[str, object] = {}
    with _client(_seen_timeout(seen), timeout=httpx.Timeout(5.0)) as client:
        response = client.get(PROBE_URL, timeout=httpx.Timeout(1e-6))
    observed = {"status": response.status_code, "timeout": seen.get("timeout")}
    expected = {
        "status": 204,
        "timeout": {"connect": 1e-6, "read": 1e-6, "write": 1e-6, "pool": 1e-6},
    }
    return _record("mock_ignores_wall_clock", observed, expected)


def case_mount() -> dict[str, object]:
    route: list[str] = []

    def mounted(request: httpx.Request) -> httpx.Response:
        route.append("mounted")
        return httpx.Response(204)

    def default(request: httpx.Request) -> httpx.Response:
        route.append("default")
        return httpx.Response(599)

    with httpx.Client(
        transport=httpx.MockTransport(default),
        mounts={"https://timeout.example.invalid": httpx.MockTransport(mounted)},
        timeout=httpx.Timeout(5.0),
        trust_env=False,
    ) as client:
        response = client.get(PROBE_URL)
    observed = {"status": response.status_code, "route": list(route)}
    return _record("mounted_mock", observed, {"status": 204, "route": ["mounted"]})


def case_phases(swap_read: bool) -> list[dict[str, object]]:
    timeout = httpx.Timeout(1.0, connect=2.0, read=3.0, write=4.0, pool=5.0)

    def handler(request: httpx.Request) -> httpx.Response:
        phase = request.headers["x-osi-phase"]
        raise PHASES[phase](phase)

    cases: list[dict[str, object]] = []
    with _client(handler, timeout=httpx.Timeout(5.0)) as client:
        for phase, error_type in PHASES.items():
            try:
                client.get(
                    PROBE_URL,
                    headers={"x-osi-phase": phase},
                    timeout=timeout,
                )
                observed: dict[str, object] = {"raised": None, "timeout": None}
            except httpx.TimeoutException as exc:
                observed = {
                    "raised": type(exc).__name__,
                    "timeout": dict(exc.request.extensions["timeout"]),
                }
            expected_name = error_type.__name__
            if swap_read and phase == "read":
                expected_name = "ConnectTimeout"
            expected = {"raised": expected_name, "timeout": PHASE_TIMEOUT}
            cases.append(_record(f"phase_{phase}", observed, expected))
    return cases


def case_httpcore_unmapped() -> dict[str, object]:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpcore.ReadTimeout()

    observed: dict[str, object]
    with _client(handler, timeout=httpx.Timeout(5.0)) as client:
        try:
            client.get(PROBE_URL)
            observed = {"raised": None}
        except httpx.ReadTimeout:
            observed = {"raised": "httpx.ReadTimeout"}
        except httpcore.ReadTimeout:
            observed = {"raised": "httpcore.ReadTimeout"}
    return _record(
        "core_read_not_mapped",
        observed,
        {"raised": "httpcore.ReadTimeout"},
    )


def case_timeout_constructor() -> dict[str, object]:
    try:
        httpx.Timeout(connect=1.0)
        observed = "accepted"
    except ValueError:
        observed = "rejected"
    return _record("partial_timeout_rejected", observed, "rejected")


def case_async_default() -> dict[str, object]:
    async def once() -> dict[str, object]:
        seen: dict[str, object] = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            seen["timeout"] = dict(request.extensions["timeout"])
            return httpx.Response(204)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            trust_env=False,
        ) as client:
            response = await client.get(PROBE_URL)
            open_during = not client.is_closed
        return {
            "status": response.status_code,
            "timeout": seen.get("timeout"),
            "open_during": open_during,
            "closed_after": client.is_closed,
        }

    observed = asyncio.run(once())
    expected = {
        "status": 204,
        "timeout": DEFAULT_TIMEOUT,
        "open_during": True,
        "closed_after": True,
    }
    return _record("async_client_default", observed, expected)


def case_async_read() -> dict[str, object]:
    async def once() -> dict[str, object]:
        async def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("read")

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            trust_env=False,
            timeout=httpx.Timeout(1.0, connect=2.0, read=3.0, write=4.0, pool=5.0),
        ) as client:
            try:
                await client.get(PROBE_URL)
            except httpx.TimeoutException as exc:
                return {
                    "raised": type(exc).__name__,
                    "timeout": dict(exc.request.extensions["timeout"]),
                }
        return {"raised": None, "timeout": None}

    return _record(
        "async_phase_read",
        asyncio.run(once()),
        {"raised": "ReadTimeout", "timeout": PHASE_TIMEOUT},
    )


def run(upstream: Path, swap_read: bool, drop_extension: bool) -> dict[str, object]:
    pin = prove_pin(upstream)
    cases = [
        case_client_default(drop_extension),
        case_fine_tune(),
        case_disabled(),
        case_extension_kept(),
        case_bare_send(),
        case_wall_clock(),
        case_mount(),
        *case_phases(swap_read),
        case_httpcore_unmapped(),
        case_timeout_constructor(),
        case_async_default(),
        case_async_read(),
    ]
    return {
        "ok": all(bool(case["ok"]) for case in cases),
        "pin": pin,
        "cases": cases,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Probe MockTransport timeout behavior")
    parser.add_argument("--swap-read", action="store_true")
    parser.add_argument("--drop-extension", action="store_true")
    args = parser.parse_args(argv)
    if args.swap_read and args.drop_extension:
        print("one negative control at a time", file=sys.stderr)
        return 2
    raw = os.environ.get("OSI_UPSTREAM_ROOT")
    upstream = Path(raw) if raw else Path(__file__).resolve().parent / "upstream"
    try:
        report = run(upstream, args.swap_read, args.drop_extension)
    except ProbeFailure as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
