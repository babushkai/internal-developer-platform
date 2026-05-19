"""Sovereign — Envoy xDS control plane.

Reads provisioned `edge-lb` and `edge-cdn` instances from the OSB store
and renders them into Envoy v3 LDS/CDS/RDS/EDS resources via Jinja2
templates. Envoy data planes poll via REST xDS.

Inspired by the "Sovereign" control plane Vasilios Syrakis built at
Atlassian (https://www.youtube.com/watch?v=55pTFVoclvE) — the "dynamic
templating to abstract complex Envoy configuration" pattern.
"""

__version__ = "0.1.0"
