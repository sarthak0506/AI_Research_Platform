"""The Grafana dashboard and the Prometheus alerts only use metrics this app exports."""

import json
import re
from pathlib import Path

import yaml
from app.observability import metrics

ROOT = Path(__file__).resolve().parents[3]
SUFFIXES = ("_bucket", "_count", "_sum")
BUILTIN = {"up"}


def _exported() -> set[str]:
    """Series names as Prometheus sees them (a labelled metric has no samples until first use,
    so the names come from the family's type)."""
    names: set[str] = set()
    for family in metrics.REGISTRY.collect():
        if family.type == "counter":
            names.add(f"{family.name}_total")
        elif family.type == "histogram":
            names.update(family.name + s for s in SUFFIXES)
        else:
            names.add(family.name)
    return names


def _metric_names(expr: str) -> set[str]:
    without_labels = re.sub(r"\{[^}]*\}", "", expr)
    without_strings = re.sub(r'"[^"]*"', "", without_labels)
    words = set(re.findall(r"\b[a-z_][a-z0-9_]*\b", without_strings))
    return {w for w in words if "_" in w and not w.startswith("histogram_") and w not in KEYWORDS}


KEYWORDS = {"clamp_min", "label_replace", "group_left", "group_right"}


def _dashboard_exprs() -> list[str]:
    data = json.loads((ROOT / "infrastructure/grafana/dashboards/researchos.json").read_text())
    return [t["expr"] for p in data["panels"] for t in p.get("targets", [])]


def _alert_exprs() -> list[str]:
    data = yaml.safe_load((ROOT / "infrastructure/prometheus/alerts.yml").read_text())
    return [r["expr"] for g in data["groups"] for r in g["rules"]]


def test_dashboards_reference_existing_metrics() -> None:
    exported = _exported()
    exprs = _dashboard_exprs()
    assert exprs
    used = set().union(*(_metric_names(e) for e in exprs))
    assert used
    assert used - exported - BUILTIN == set()


def test_alerts_reference_existing_metrics() -> None:
    exported = _exported()
    used = set().union(*(_metric_names(e) for e in _alert_exprs()))
    assert {"guardrail_events_total", "llm_breaker_state", "job_queue_dlq_length"} <= used
    assert used - exported - BUILTIN == set()


def test_dashboard_datasource_is_the_provisioned_one() -> None:
    source = yaml.safe_load(
        (ROOT / "infrastructure/grafana/provisioning/datasources/prometheus.yml").read_text()
    )
    uid = source["datasources"][0]["uid"]
    data = json.loads((ROOT / "infrastructure/grafana/dashboards/researchos.json").read_text())
    assert {p["datasource"]["uid"] for p in data["panels"] if "datasource" in p} == {uid}


def test_dashboard_has_no_high_cardinality_grouping() -> None:
    joined = " ".join(_dashboard_exprs() + _alert_exprs())
    for label in ("run_id", "user_id", "topic", "url", "email"):
        assert label not in joined
