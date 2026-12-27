"""Reviewed primary sources and bounded reference implementations for local trials."""

import inspect

from .precedents import freeze_sources


_ACCESSED = "2026-12-27"
TRIAL_PATH = "emrg/fork/local_diagnostics.py"


def _precedent(identifier, work, group, url, section, kind, *, task, baseline, metric, result, limitations,
               refutations, author=None, version="as accessed", published=None):
    return dict(id=identifier, work=work, authors=[author or group], groups=[group], url=url, section=section,
                version=f"{version}; accessed {_ACCESSED}", date=published or _ACCESSED,
                kind=kind, primary=True, verified=True, task=task, baseline=baseline, metric=metric,
                result=f"{result} No measured improvement reported.", limitations=limitations,
                refutations=refutations, sample="No controlled sample reported", budget="No compute reported")


# The coordinator independently checked all five public sources on 2026-12-27.
# The synthetic trials below measure a proposed transfer separately.
_PRECEDENTS = {
    "freshness": (
        _precedent("pep-552", "PEP 552 — Deterministic pycs", "Python project",
                   "https://peps.python.org/pep-0552/", "Specification", "mechanism",
                   author="Benjamin Peterson", version="Python 3.7", published="2017-09-04",
                   task="Validate cached Python bytecode against source", baseline="Timestamp-based pyc",
                   metric="Whether invalidation checks source content",
                   result="Checked pycs require source hashing; unchecked pycs rely on external authority.",
                   limitations="Python import cache semantics. No external authority is available in this diagnostic.",
                   refutations="Change source while preserving size and timestamp; an old cached answer falsifies freshness."),
        _precedent("racy-git", "Racy Git", "Git project", "https://git-scm.com/docs/racy-git",
                   "Racy Git and avoiding false negatives", "boundary",
                   task="Detect a rewrite that looks clean to stat", baseline="Cached stat comparison",
                   metric="False clean classification after a rapid rewrite",
                   result="A fast rewrite can compare equal by stat; Git checks contents for suspect timestamps.",
                   limitations="Git index-specific mitigation. Size plus mtime alone cannot authorize reuse.",
                   refutations="Repeat with changed bytes, unchanged size and unchanged mtime."),
    ),
    "dependency": (
        _precedent("cargo-metadata", "Cargo metadata", "Rust Cargo team",
                   "https://doc.rust-lang.org/cargo/commands/cargo-metadata.html", "Output format: resolve.nodes",
                   "mechanism", version="output format v1",
                   task="Describe a resolved package graph", baseline="Package display names",
                   metric="Edges resolved by IDs within one Cargo graph",
                   result="Resolve nodes identify packages and their dependencies using package IDs.",
                   limitations="Graph coverage depends on selected features and command options; IDs are opaque.",
                   refutations="Equal names with distinct IDs must not create an edge."),
        _precedent("cyclonedx-1.6", "CycloneDX JSON specification", "CycloneDX project",
                   "https://cyclonedx.org/docs/1.6/json/", "dependencies: ref, dependsOn", "boundary", version="v1.6",
                   task="Express dependency relationships in a BOM", baseline="Name matching or missing node",
                   metric="References to BOM identities and treatment of unknown nodes",
                   result="Dependency refs address bom-ref identities in the BOM; an absent node can mean unknown.",
                   limitations="Identity is BOM-scoped and does not establish cross-BOM identity or a new EMRG API.",
                   refutations="Do not equate unrelated IDs from separate namespaces or treat absence as proof."),
        _precedent("spdx-2.3", "SPDX relationships between elements", "SPDX Workgroup",
                   "https://raw.githubusercontent.com/spdx/spdx-spec/v2.3/chapters/relationships-between-SPDX-elements.md",
                   "Relationship types", "boundary", version="v2.3", task="Distinguish SPDX relationship types",
                   baseline="Treat a manifest association as a dependency",
                   metric="Preservation of relationship type",
                   result="DEPENDS_ON is distinct from DEPENDENCY_MANIFEST_OF.",
                   limitations="Relationship vocabulary. It does not infer a dependency between unrelated IDs.",
                   refutations="A manifest link without a declared dependency must not create an edge."),
    ),
}


def research_packet(topic, goal):
    return freeze_sources(goal, list(_PRECEDENTS.get(topic, ())))


def fresh_text(path):
    """Read and validate a small UTF-8 file in one open, with no reuse across calls."""
    with path.open("rb") as stream:
        value = stream.read(4097)
    if len(value) > 4096 or b"\x00" in value:
        raise ValueError("File is outside the bounded text diagnostic")
    return value.decode("utf-8", errors="strict")


def declared_dependencies(producer, consumer):
    """Join explicit IDs within one already-established namespace. Ignore labels."""
    if producer["namespace"] != consumer["namespace"]:
        return []
    return sorted(producer["produces"].keys() & consumer["consumes"].keys())


def reference_source(topic):
    reference = {"freshness": fresh_text, "dependency": declared_dependencies}[topic]
    return inspect.getsource(reference)
