# This file is dual licensed under the terms of the Apache License, Version
# 2.0, and the BSD License. See the LICENSE file in the root of this repository
# for complete details.
"""Compare selected Core Metadata headers with the standard email parser."""

from __future__ import annotations

import email.parser
import email.policy

import pytest
from hypothesis import given
from hypothesis import strategies as st

from packaging.metadata import parse_email_headers

from .strategies import SETTINGS

pytestmark = pytest.mark.property

endings = st.sampled_from(["\n", "\r", "\r\n"])
names = st.sampled_from(["Name", "nAmE", "Requires-Dist", "X-Note"])
values = st.sampled_from(["demo", "café", "a:b", "two  words", "x\u2028y"])
folds = st.lists(st.tuples(endings, st.sampled_from([" ", "\t"]), values), max_size=2)
fields = st.tuples(names, values, folds, endings)


@SETTINGS
@given(
    rows=st.lists(fields, max_size=10),
    selected=st.sets(names),
    binary=st.booleans(),
)
def test_selected_fields_match_email_parser(
    rows: list[tuple[str, str, list[tuple[str, str, str]], str]],
    selected: set[str],
    binary: bool,
) -> None:
    lines = []
    for name, value, continuations, ending in rows:
        folded = "".join(eol + indent + text for eol, indent, text in continuations)
        lines.append(f"{name}: {value}{folded}{ending}")

    # Repeating the last terminator makes a blank line even when it is bare CR.
    separator = rows[-1][3] if rows else "\n"
    message = "".join(lines) + separator + "Name: body"
    parsed = email.parser.HeaderParser(policy=email.policy.compat32).parsestr(message)
    wanted = {name.lower() for name in selected}
    expected: dict[str, list[str]] = {}
    for key, raw in parsed.raw_items():
        if key.lower() in wanted:
            expected.setdefault(key.lower(), []).append(raw)

    assert (
        parse_email_headers(message.encode() if binary else message, selected)
        == expected
    )
