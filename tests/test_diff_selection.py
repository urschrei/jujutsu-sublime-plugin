"""Tests for the diff selection model."""

import pytest

from core.diff_selection import SelectableHunk


class TestHunkSummary:
    """Tests for the description of a hunk in the picker."""

    @pytest.mark.parametrize(
        "header, summary",
        [
            ("@@ -9,7 +9,8 @@ def first(self):", "lines 9-16 – def first(self):"),
            ("@@ -9,7 +9,8 @@", "lines 9-16"),
            ("@@ -3 +4 @@ fn main() {", "line 4 – fn main() {"),
            ("not a header", ""),
        ],
    )
    def test_summary(self, header, summary):
        assert SelectableHunk("a.py", header).summary == summary
