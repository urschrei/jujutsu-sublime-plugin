"""Tests for the help topics, and for the documentation they rely on."""

import json
import re
from pathlib import Path

import pytest

from core.help import (
    JJ_COMMANDS,
    build_palette_help,
    parse_command_docs,
    parse_descriptions,
    parse_guides,
    summarise,
)

ROOT = Path(__file__).parent.parent

MARKDOWN = """# Command-Line Help for `jj`

* [`jj`](#jj)

## `jj`

Jujutsu (An experimental VCS)

## `jj file edit`

Edit a file

### Example

More text

## `jj help`

Print help

* `-k`, `--keyword <KEYWORD>` — Show help for keywords instead of commands

  Possible values:
  - `bookmarks`:
    Named pointers to revisions (similar to Git's branches)
  - `revsets`:
    A functional language

"""


@pytest.fixture
def palette():
    """Our entries in the command palette, as a dict of command to caption."""
    entries = json.loads((ROOT / "Default.sublime-commands").read_text("utf-8"))
    return {
        entry["command"]: entry["caption"]
        for entry in entries
        if entry["command"].startswith("jj_")
    }


@pytest.fixture
def readme():
    return (ROOT / "README.md").read_text("utf-8")


class TestPackageFiles:
    """The palette, the README and the help topics must agree."""

    def test_all_commands_have_a_topic(self, palette):
        assert set(JJ_COMMANDS) == set(palette)

    def test_all_commands_have_a_description(self, palette, readme):
        assert set(parse_descriptions(readme)) == set(palette.values())

    def test_all_commands_are_in_the_list_of_names(self, palette, readme):
        assert set(palette) <= set(re.findall(r"^- `(jj_\w+)`$", readme, re.MULTILINE))


class TestParsing:
    """Tests for parsing jj's documentation."""

    def test_command_docs(self):
        docs = parse_command_docs(MARKDOWN)
        assert list(docs) == ["", "file edit", "help"]
        assert docs["file edit"].startswith("## `jj file edit`\n")
        assert docs["file edit"].endswith("More text")
        assert summarise(docs["file edit"]) == "Edit a file"

    def test_guides(self):
        assert parse_guides(parse_command_docs(MARKDOWN)) == {
            "bookmarks": "Named pointers to revisions (similar to Git's branches)",
            "revsets": "A functional language",
        }

    def test_unexpected_output_has_no_topics(self):
        assert parse_command_docs("") == {}
        assert parse_guides({}) == {}
        assert summarise("## `jj new`") == ""


class TestPaletteHelp:
    """Tests for the help on commands in the palette."""

    def test_description_precedes_the_jj_docs(self):
        text = build_palette_help(
            "jj_edit_file_in_revision", "JJ: Edit", "Ours", parse_command_docs(MARKDOWN)
        )
        assert text.startswith("# JJ: Edit\n\nOurs\n\n## `jj file edit`\n\nEdit a file")

    def test_command_missing_from_an_older_jj(self):
        text = build_palette_help("jj_converge", "JJ: Converge", "Ours", {})
        assert "`jj converge`\n\nThe installed version of jj has no such" in text
