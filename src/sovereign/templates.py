"""Jinja2-rendered Envoy resources.

Each template emits a single JSON object representing one Envoy resource
(Listener, Cluster, RouteConfiguration, or ClusterLoadAssignment). Built-in
templates ship with the package but a deployment can override the search
path via the `SOVEREIGN_TEMPLATE_DIR` env var, exactly how the real
Sovereign project lets operators swap configs without code changes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_DEFAULT_DIR = Path(__file__).parent / "envoy_templates"


class Templates:
    def __init__(self, search_paths: list[Path] | None = None) -> None:
        paths = search_paths or []
        env_path = os.environ.get("SOVEREIGN_TEMPLATE_DIR")
        if env_path:
            paths.append(Path(env_path))
        paths.append(_DEFAULT_DIR)
        self._env = Environment(
            loader=FileSystemLoader([str(p) for p in paths]),
            undefined=StrictUndefined,
            autoescape=False,
            keep_trailing_newline=False,
        )

    def render(self, name: str, ctx: dict) -> dict:
        rendered = self._env.get_template(name).render(**ctx)
        try:
            return json.loads(rendered)
        except json.JSONDecodeError as e:
            raise ValueError(f"template {name} produced invalid JSON: {e}\n{rendered}") from e
