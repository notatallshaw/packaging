from dataclasses import fields
from typing import Any

import pytest

from packaging.markers import Marker, UndefinedComparison, UndefinedEnvironmentName
from packaging.pylock import (
    Package,
    PackageWheel,
    Pylock,
    PylockSelectError,
    PylockValidationError,
)
from packaging.requirements import Requirement
from packaging.tags import Tag
from packaging.utils import (
    InvalidWheelFilename,
    parse_wheel_filename,
    parse_wheel_filename_with_variant,
)
from packaging.wheel_variants import VariantMetadata

SCHEMA = "https://variants-schema.wheelnext.dev/peps/825/v0.1.1.json"
ORDINARY = "demo-1.0-py3-none-any.whl"
NULL = "demo-1.0-py3-none-any-null.whl"
FAST = "demo-1.0-py3-none-any-fast.whl"
FAST_BUILD = "demo-1.0-2-py3-none-any-fast.whl"
TAGS = [Tag("py3", "none", "any")]


def metadata() -> dict[str, Any]:
    return {
        "$schema": SCHEMA,
        "default-priorities": {"namespace": ["cpu"]},
        "variants": {
            "null": {},
            "fast": {"cpu": {"level": ["v2", "v3"]}},
            "extra": {"cpu": {"level": ["v2", "v3"], "simd": ["on"]}},
        },
    }


def pylock(*names: str) -> dict[str, Any]:
    return {
        "lock-version": "1.0",
        "created-by": "test",
        "packages": [
            {
                "name": "demo",
                "version": "1.0",
                "wheels": [
                    {"path": name, "hashes": {"sha256": "0" * 64}} for name in names
                ],
                "variants-json": metadata(),
            }
        ],
    }


@pytest.mark.parametrize(
    ("name", "ordinary", "label"),
    [
        (ORDINARY, ORDINARY, None),
        (FAST, ORDINARY, "fast"),
        (NULL, ORDINARY, "null"),
        (FAST_BUILD, "demo-1.0-2-py3-none-any.whl", "fast"),
        ("demo-1.0-2-py3-none-any.whl", "demo-1.0-2-py3-none-any.whl", None),
    ],
)
def test_filename(name: str, ordinary: str, label: str | None) -> None:
    assert parse_wheel_filename_with_variant(name) == (
        *parse_wheel_filename(ordinary),
        label,
    )
    if label is not None:
        with pytest.raises(InvalidWheelFilename):
            parse_wheel_filename(name)


@pytest.mark.parametrize(
    "name",
    [
        "demo-1.0-py3-none-any-.whl",
        "demo-1.0-py3-none-any-Fast.whl",
        "demo-1.0-2-3py-none-any-fast.whl",
        "demo-1.0-2-py3-none-any-fast+.whl",
    ],
)
def test_invalid_filename(name: str) -> None:
    with pytest.raises(InvalidWheelFilename):
        parse_wheel_filename_with_variant(name)


def test_match_projects_the_values_supported_by_the_target() -> None:
    variants = VariantMetadata(metadata())
    match = variants.match("fast", {"cpu": {"level": ["v3"]}})
    assert match is not None
    marker = Requirement(
        'demo; variant_label == "fast" and "cpu :: level:: v3" in variant_properties '
        'and "cpu::level::v2" not in variant_properties '
        'and "cpu" in variant_namespaces '
        'and "cpu :: level" in variant_features'
    ).marker
    assert marker is not None
    assert marker.evaluate_prepared(match.marker_environment)
    assert variants.match("fast", {"cpu": {"level": ["v4"]}}) is None
    both = variants.match("fast", {"cpu": {"level": ["v3", "v2"]}})
    assert both is not None
    assert not marker.evaluate_prepared(both.marker_environment)


def test_preference_includes_additional_features() -> None:
    variants = VariantMetadata(metadata())
    supported = {"cpu": {"level": ["v3", "v2"], "simd": ["on"]}}
    extra = variants.match("extra", supported)
    fast = variants.match("fast", supported)
    assert extra is not None
    assert fast is not None
    assert extra.sort_key < fast.sort_key


def test_variant_markers_require_explicit_context() -> None:
    marker = Marker('variant_label == "null"')
    with pytest.raises(UndefinedEnvironmentName):
        marker.evaluate()
    with pytest.raises(UndefinedComparison):
        Marker('variant_features == "cpu::level"').evaluate(
            {"variant_features": {"cpu::level"}}
        )
    with pytest.raises(UndefinedComparison):
        Marker('variant_label ~= "null"').evaluate({"variant_label": "null"})


@pytest.mark.parametrize(
    "expression",
    [
        '"fast" in variant_label',
        'variant_label in "gpu_fast gpu_slow"',
        '"slow" not in variant_label',
        'variant_label not in "cpu"',
    ],
)
def test_variant_label_uses_string_membership(expression: str) -> None:
    marker = Marker(expression)
    assert marker.evaluate({"variant_label": "gpu_fast"})


def test_pylock_preserves_metadata_and_selects_by_capabilities() -> None:
    wire = pylock(ORDINARY, NULL, FAST, FAST_BUILD)
    lock = Pylock.from_dict(wire)
    assert lock.to_dict() == wire
    cases = [
        (None, ORDINARY),
        ({}, NULL),
        ({"cpu": {"level": ["v2"]}}, FAST_BUILD),
    ]
    for capabilities, expected in cases:
        ((_, selected),) = lock.select(tags=TAGS, variant_capabilities=capabilities)
        assert isinstance(selected, PackageWheel)
        assert selected.filename == expected


def test_variant_only_lock_requires_a_compatible_target() -> None:
    lock = Pylock.from_dict(pylock(FAST))
    with pytest.raises(PylockSelectError):
        list(lock.select(tags=TAGS, variant_capabilities={}))


def test_pylock_rejects_unrecorded_wheel_label() -> None:
    with pytest.raises(PylockValidationError):
        Pylock.from_dict(pylock("demo-1.0-py3-none-any-unknown.whl"))


def test_pylock_disallows_wheel_dependent_package_conditions() -> None:
    condition = 'sys_platform == "linux" and (variant_label == "fast")'
    wire = pylock(FAST)
    wire["environments"] = [condition]
    with pytest.raises(PylockValidationError):
        Pylock.from_dict(wire)

    del wire["environments"]
    wire["packages"][0]["marker"] = condition
    with pytest.raises(PylockValidationError):
        Pylock.from_dict(wire)


def test_package_loads_state_from_before_variants() -> None:
    package = Pylock.from_dict(pylock(ORDINARY)).packages[0]
    state = [getattr(package, field.name) for field in fields(package)][:-1]
    old_package = Package.__new__(Package)
    # The dataclass compatibility decorator installs this method at runtime.
    old_package.__setstate__(state)  # type: ignore[attr-defined]
    assert old_package.variants_json is None
    assert old_package.wheels == package.wheels
