"""Match wheel variants against explicit, ordered target capabilities."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

__all__ = ["VariantCapabilities", "VariantMatch", "VariantMetadata"]

VariantCapabilities = Mapping[str, Mapping[str, "Sequence[str]"]]
"""Ordered values for each feature, with features in preference order."""

_WIRE_SCHEMAS = {
    "https://variants-schema.wheelnext.dev/peps/825/v0.1.1.json",
    "https://variants-schema.wheelnext.dev/peps/850/v0.2.0.json",
}
_IDENTIFIER = re.compile(r"[0-9a-z_]+")
_VALUE = re.compile(r"[0-9a-z_.]+")


def _is_identifier(value: object, pattern: re.Pattern[str] = _IDENTIFIER) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


class VariantMatch:
    """A compatible variant and its target-effective dependency marker values."""

    def __init__(
        self,
        label: str | None,
        triples: list[tuple[str, str, str]],
        ranks: list[tuple[int, int, int]],
    ) -> None:
        # The sentinel sorts after every real namespace, so a group with more
        # matching properties wins when the other keys are a common prefix.
        self.sort_key = (
            2 if label is None else 1 if label == "null" else 0,
            (*sorted(ranks), (float("inf"), 0, 0)),
            label or "",
        )
        self.marker_environment: dict[str, str | frozenset[str]] = {
            "variant_label": label or "",
            "variant_namespaces": frozenset(ns for ns, _, _ in triples),
            "variant_features": frozenset(f"{ns}::{key}" for ns, key, _ in triples),
            "variant_properties": frozenset(
                f"{ns}::{key}::{value}" for ns, key, value in triples
            ),
        }


class VariantMetadata:
    """Read the fields needed to match a set of wheels for one release.

    Provider definitions stay with the wire metadata. The caller supplies the
    ordered capabilities, including any choices made by a provider.
    """

    def __init__(self, data: Mapping[str, Any]) -> None:
        schema = data.get("$schema")
        if not isinstance(schema, str) or schema not in _WIRE_SCHEMAS:
            raise ValueError(f"Unsupported variant metadata schema {schema!r}")

        priorities = data.get("default-priorities")
        namespaces = (
            priorities.get("namespace") if isinstance(priorities, Mapping) else None
        )
        if (
            not isinstance(namespaces, list)
            or not namespaces
            or not all(_is_identifier(namespace) for namespace in namespaces)
            or len(namespaces) != len(set(namespaces))
        ):
            raise ValueError("Namespace priorities must be non-empty and unique")

        variants = data.get("variants")
        if not isinstance(variants, Mapping) or not variants:
            raise ValueError("Variant metadata requires a non-empty variants table")

        self._namespace_ranks = {name: rank for rank, name in enumerate(namespaces)}
        self._variants: dict[str, dict[str, dict[str, tuple[str, ...]]]] = {}
        for label, properties in variants.items():
            if (
                not _is_identifier(label, _VALUE)
                or not isinstance(properties, Mapping)
                or bool(properties) == (label == "null")
            ):
                raise ValueError(f"Invalid properties for variant {label!r}")

            self._variants[label] = self._read_properties(properties)

    def _read_properties(
        self, properties: Mapping[str, Any]
    ) -> dict[str, dict[str, tuple[str, ...]]]:
        result: dict[str, dict[str, tuple[str, ...]]] = {}
        for namespace, features in properties.items():
            if (
                namespace not in self._namespace_ranks
                or not isinstance(features, Mapping)
                or not features
            ):
                raise ValueError(f"Invalid variant namespace {namespace!r}")

            result[namespace] = {}
            for feature, values in features.items():
                if (
                    not _is_identifier(feature)
                    or not isinstance(values, list)
                    or not values
                    or not all(_is_identifier(value, _VALUE) for value in values)
                    or len(values) != len(set(values))
                ):
                    raise ValueError(f"Invalid variant feature {namespace}::{feature}")

                result[namespace][feature] = tuple(values)
        return result

    def __contains__(self, label: str) -> bool:
        return label in self._variants

    def match(
        self, label: str | None, capabilities: VariantCapabilities
    ) -> VariantMatch | None:
        """Match a label and compute its preference and dependency marker values."""
        if label is None:
            return VariantMatch(None, [], [])

        properties = self._variants.get(label)
        if properties is None:
            return None

        triples: list[tuple[str, str, str]] = []
        ranks: list[tuple[int, int, int]] = []
        for namespace, features in properties.items():
            offered = capabilities.get(namespace, {})
            feature_ranks = {feature: rank for rank, feature in enumerate(offered)}
            for feature, values in features.items():
                matches = [
                    (rank, value)
                    for rank, value in enumerate(offered.get(feature, ()))
                    if value in values
                ]
                if not matches:
                    return None

                ranks.append(
                    (
                        self._namespace_ranks[namespace],
                        feature_ranks[feature],
                        matches[0][0],
                    )
                )
                triples.extend((namespace, feature, value) for _, value in matches)
        return VariantMatch(label, triples, ranks)
