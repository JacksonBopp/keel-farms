"""S-N1.4 Local Access Only: an install with real data accepts connections
only from the computer it runs on (TC-N1.4.1).

The API (uvicorn) and the dashboard (Vite) listen on localhost unless told
otherwise, so what can break this is a published container port or a run
command that binds every interface. The hosted demonstration
(docs/deploy-demo.md) holds synthetic data only and is exempt.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _published_ports() -> list[str]:
    ports, in_ports = [], False
    for line in (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped == "ports:":
            in_ports = True
        elif in_ports and stripped.startswith("- "):
            ports.append(stripped[2:].strip().strip("\"'"))
        elif stripped:
            in_ports = False
    return ports


def test_every_published_container_port_is_bound_to_localhost():
    ports = _published_ports()

    assert ports, "expected docker-compose.yml to publish the database port"
    assert [p for p in ports if not p.startswith("127.0.0.1:")] == []


def test_the_documented_local_run_commands_do_not_bind_every_interface():
    for doc in ("README.md", "docs/operations.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        assert not re.search(r"--host\s+0\.0\.0\.0", text), doc


def test_the_dashboard_dev_server_is_not_opened_to_the_network():
    config = next((ROOT / "frontend").glob("vite.config.*")).read_text(encoding="utf-8")

    assert not re.search(r"\bhost\s*:\s*(true|['\"]0\.0\.0\.0['\"])", config)
