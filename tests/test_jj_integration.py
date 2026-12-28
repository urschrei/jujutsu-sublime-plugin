"""Tests that run JJCli against the installed jj executable.

They catch jj releases that change a default, a template keyword, or an
output format. Skipped if jj is not installed.
"""

import json
import os
import shutil
import subprocess
import threading

import pytest

from core import jj_cli
from core.diff_selection import parse_diff
from core.formatting import build_log_line_map
from core.help import JJ_COMMANDS, parse_command_docs, parse_guides, summarise
from core.jj_cli import JJCli

pytestmark = [
    pytest.mark.skipif(shutil.which("jj") is None, reason="jj is not installed"),
    pytest.mark.skipif(os.name == "nt", reason="the diff editor script needs bash"),
]

# "false" makes any command that opens a text editor fail
CONFIG = """\
user.name = "Test User"
user.email = "test@example.com"
ui.editor = "false"
ui.paginate = "never"
"""


class Repo:
    """A temporary repository, with synchronous access to JJCli."""

    def __init__(self, root):
        self.root = root
        root.mkdir()
        self.jj("git", "init", "--colocate")
        self.cli = JJCli(str(root))

    def jj(self, *args, cwd=None):
        """Run jj directly, to arrange or inspect the repository."""
        process = subprocess.run(
            ["jj", *args],
            cwd=str(cwd or self.root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        assert process.returncode == 0, process.stderr
        return process.stdout

    def write(self, name, content):
        (self.root / name).write_text(content)

    def read(self, name):
        return (self.root / name).read_text()

    def commit(self, message, **files):
        """Commit files, given as name=content with .txt appended."""
        for name, content in files.items():
            self.write(f"{name}.txt", content)
        self.jj("commit", "-m", message)

    def show(self, revset, template="description"):
        """Render a template for a revset, oldest revision first."""
        return self.jj("log", "--no-graph", "--reversed", "-r", revset, "-T", template)

    def change_id(self, revset):
        return self.show(revset, "change_id.short(8)")

    def files(self, revset):
        return self.jj("diff", "--name-only", "-r", revset).split()

    def call(self, method, *args, **kwargs):
        """Call a JJCli method and return the arguments of its callback."""
        done = threading.Event()
        results = []

        def callback(*values):
            results.extend(values)
            done.set()

        method(*args, callback=callback, **kwargs)
        assert done.wait(30), "no callback"
        return results[0] if len(results) == 1 else tuple(results)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(CONFIG)
    monkeypatch.setenv("JJ_CONFIG", str(config))
    yield Repo(tmp_path / "repo")
    jj_cli.shutdown_executor()


@pytest.fixture
def stack(repo):
    """A repository with two commits and a described working copy."""
    repo.commit("base", a="one\ntwo\n")
    repo.commit("middle", b="b\n")
    repo.write("a.txt", "one\ntwo\nthree\n")
    repo.write("c.txt", "c\n")
    repo.jj("describe", "-m", "top\n\nbody")
    return repo


class TestQueries:
    """Templates and output formats that the plugin parses."""

    def test_current_change(self, stack):
        stack.jj("bookmark", "create", "feature", "-r", "@")
        change = stack.call(stack.cli.get_current_change)
        assert change.change_id == stack.change_id("@")
        assert change.description == "top"
        assert change.author == "test@example.com"
        assert change.bookmarks == ["feature"]
        assert change.is_working_copy
        assert not (change.is_empty or change.is_immutable or change.has_conflict)

    def test_log(self, stack):
        changes = stack.call(stack.cli.get_log, revset="::@")
        assert [c.description for c in changes] == [
            "top",
            "middle",
            "base",
            "(no description)",
        ]
        assert changes[-1].is_immutable
        assert all(c.age for c in changes)

    def test_log_restricted_to_a_path(self, stack):
        changes = stack.call(stack.cli.get_log, revset="::@", paths=["b.txt"])
        assert [c.description for c in changes] == ["middle"]

    def test_log_graph_lines_map_to_changes(self, stack):
        ok, text, changes = stack.call(stack.cli.get_log_graph)
        assert ok
        line_map = build_log_line_map(text, changes)
        for revset, summary in (("@", "top"), ("@-", "middle"), ("@--", "base")):
            row = next(i for i, ln in enumerate(text.split("\n")) if summary in ln)
            assert line_map[row] == stack.change_id(revset)

    def test_descriptions(self, stack):
        assert stack.call(stack.cli.get_description) == (True, "top\n\nbody\n")
        assert stack.call(stack.cli.get_descriptions, revisions=["@", "@-"]) == (
            True,
            ["middle", "top\n\nbody"],
        )

    def test_diff(self, stack):
        ok, diff = stack.call(stack.cli.get_diff_raw)
        assert ok
        assert "diff --git a/a.txt b/a.txt" in diff
        assert "+three" in diff
        ok, stat = stack.call(stack.cli.get_diff_stat)
        assert ok
        assert "2 files changed" in stat

    def test_evolog(self, stack):
        entries = stack.call(stack.cli.get_evolog)
        assert entries[0].description == "top"
        assert entries[0].commit_id == stack.show("@", "commit_id.short(8)")

    def test_annotate(self, stack):
        ok, text = stack.call(stack.cli.annotate_file, "a.txt")
        assert ok
        lines = text.splitlines()
        assert lines[0].startswith(stack.change_id("@--"))
        assert lines[2].startswith(stack.change_id("@"))
        assert lines[2].endswith("3: three")

    def test_file_search(self, stack):
        ok, matches = stack.call(stack.cli.file_search, "thr.e")
        assert ok
        assert [(m.path, m.line, m.text) for m in matches] == [("a.txt", 3, "three")]

    def test_bookmarks_and_tags(self, stack):
        assert stack.call(stack.cli.bookmark_set, "feature", "@-") == (True, "")
        assert stack.call(stack.cli.bookmark_move, "feature", "@--") == (True, "")
        assert stack.call(stack.cli.tag_set, "v1", "@-") == (True, "")
        bookmarks = stack.call(stack.cli.bookmark_list)
        assert [(b.name, b.change_id) for b in bookmarks] == [
            ("feature", stack.change_id("@--"))
        ]
        tags = stack.call(stack.cli.tag_list)
        assert [(t.name, t.change_id) for t in tags] == [("v1", stack.change_id("@-"))]


class TestHistoryEdits:
    """Commands that rewrite changes."""

    def test_split_describes_the_selection(self, stack):
        diff = stack.jj("diff", "--git", "c.txt")
        result = stack.call(stack.cli.split_with_diff, diff, "- selected")
        assert result == (True, "")
        assert (stack.show("@-"), stack.files("@-")) == ("- selected\n", ["c.txt"])
        assert (stack.show("@"), stack.files("@")) == ("top\n\nbody\n", ["a.txt"])

    def test_hunks_name_the_enclosing_function(self, repo):
        body = "".join(f"    x{i} = {i}\n" for i in range(9))
        source = repo.root / "a.py"
        source.write_text(f"def first():\n{body}\ndef second():\n{body}")
        repo.jj("commit", "-m", "base")
        source.write_text(source.read_text().replace("x8 = 8", "x8 = 9"))
        ok, diff = repo.call(repo.cli.get_diff_raw)
        assert ok
        assert [hunk.summary for hunk in parse_diff(diff).files[0].hunks] == [
            "lines 7-13 – def first():",
            "lines 18-21 – def second():",
        ]

    def test_quick_squash_keeps_the_parent_description(self, stack):
        result = stack.call(stack.cli.squash, use_dest_message=True)
        assert result == (True, "")
        assert stack.show("@-") == "middle\n"
        assert stack.files("@-") == ["a.txt", "b.txt", "c.txt"]

    def test_squash_into_an_undescribed_parent_opens_no_editor(self, stack):
        stack.jj("describe", "-m", "", "-r", "@-")
        assert stack.call(stack.cli.squash) == (True, "")
        assert stack.show("@-") == "top\n\nbody\n"

    def test_squash_with_a_combined_message(self, stack):
        result = stack.call(
            stack.cli.squash_flexible, ["@"], "@--", False, message="both"
        )
        assert result == (True, "")
        assert stack.files("root()+") == ["a.txt", "c.txt"]
        assert stack.show("root()+") == "both\n"

    def test_interactive_squash_of_one_file(self, stack):
        diff = stack.jj("diff", "--git", "c.txt")
        result = stack.call(stack.cli.squash_interactive, diff, "@", "@-")
        assert result == (True, "")
        assert stack.files("@-") == ["b.txt", "c.txt"]
        assert stack.files("@") == ["a.txt"]

    def test_interactive_absorb(self, stack):
        diff = stack.jj("diff", "--git", "a.txt")
        assert stack.call(stack.cli.absorb_interactive, diff) == (True, "")
        assert stack.jj("file", "show", "-r", "@--", "a.txt") == "one\ntwo\nthree\n"
        assert stack.files("@") == ["c.txt"]

    def test_interactive_discard(self, stack):
        diff = stack.jj("diff", "--git", "a.txt")
        assert stack.call(stack.cli.restore_interactive, diff) == (True, "")
        assert stack.read("a.txt") == "one\ntwo\n"
        assert stack.files("@") == ["c.txt"]

    def test_rebase_modes(self, stack):
        top, middle = stack.change_id("@"), stack.change_id("@-")
        result = stack.call(
            stack.cli.rebase_flexible, "revision", top, "before", middle
        )
        assert result == (True, "")
        assert stack.change_id(f"{middle}-") == top
        assert stack.call(stack.cli.rebase_insert_after, top, middle) == (True, "")
        assert stack.change_id(f"{top}-") == middle

    def test_duplicate_revert_and_parallelize(self, stack):
        assert stack.call(stack.cli.duplicate, revision="@-") == (True, "")
        assert stack.call(stack.cli.revert, "@-") == (True, "")
        assert "middle" in stack.show("@+")
        top, middle = stack.change_id("@"), stack.change_id("@-")
        assert stack.call(stack.cli.parallelize, [middle, top]) == (True, "")
        assert stack.show(f"{top}-") == stack.show(f"{middle}-") == "base\n"


def diverge(repo, revision):
    """Give a change two versions, described as "ours" and "theirs".

    The working copy stays on the "ours" side. Descendants of the change
    also become divergent.
    """
    operation = repo.jj("op", "log", "--no-graph", "-n1", "-T", "id.short(12)")
    repo.jj("describe", "-r", revision, "-m", "ours")
    repo.jj("--at-op", operation, "describe", "-r", revision, "-m", "theirs")
    repo.jj("status")


@pytest.fixture
def divergent(repo):
    """A repository whose working-copy change is divergent."""
    repo.commit("base", a="a\n")
    repo.write("b.txt", "b\n")
    repo.jj("describe", "-m", "feature")
    diverge(repo, "@")
    return repo


class TestDivergence:
    """Divergent changes, whose plain change id does not resolve."""

    def test_versions_have_distinct_ids(self, divergent):
        changes = divergent.call(divergent.cli.get_log, revset="divergent()")
        change_id = divergent.change_id("@")
        assert {c.change_id for c in changes} == {f"{change_id}/0", f"{change_id}/1"}
        for change in changes:
            assert change.is_divergent
            assert change.change_id_prefix + change.change_id_rest == change.change_id

    def test_ids_can_be_used_as_revisions(self, divergent):
        changes = divergent.call(divergent.cli.get_log, revset="divergent()")
        theirs = next(c for c in changes if c.description == "theirs")
        result = divergent.call(
            divergent.cli.describe, "edited", revision=theirs.change_id
        )
        assert result == (True, "")
        descriptions = divergent.show("divergent()").split()
        assert sorted(descriptions) == ["edited", "ours"]

    def test_status_lists_divergent_changes(self, divergent):
        current, conflicted, changes = divergent.call(divergent.cli.get_status_info)
        assert current.description == "ours"
        assert current.is_divergent
        assert conflicted == []
        assert len(changes) == 2

    def test_log_graph_lines_map_to_versions(self, divergent):
        ok, text, changes = divergent.call(divergent.cli.get_log_graph)
        assert ok
        assert text.count("(divergent)") == 2
        line_map = build_log_line_map(text, changes)
        for summary in ("ours", "theirs"):
            row = next(i for i, ln in enumerate(text.split("\n")) if summary in ln)
            assert changes[line_map[row]].description == summary

    def test_bookmark_and_workspace_targets(self, divergent):
        divergent.jj("bookmark", "create", "feature", "-r", "@")
        expected = divergent.call(divergent.cli.get_current_change).change_id
        assert "/" in expected
        assert divergent.call(divergent.cli.bookmark_list)[0].change_id == expected
        assert divergent.call(divergent.cli.workspace_list)[0].change_id == expected


class TestResolveDivergence:
    """Combining the versions of a divergent change, or keeping one."""

    @staticmethod
    def versions(repo, revset="divergent()"):
        """Return the versions of a divergent change by description."""
        changes = repo.call(repo.cli.get_log, revset=revset)
        return {change.description: change for change in changes}

    def test_converge_combines_compatible_versions(self, repo):
        """One side edits the description and the other the content."""
        repo.commit("base", a="a\n")
        repo.write("b.txt", "b\n")
        repo.jj("describe", "-m", "feature")
        change_id = repo.change_id("@")
        operation = repo.jj("op", "log", "--no-graph", "-n1", "-T", "id.short(12)")
        repo.write("b.txt", "b\nmore\n")
        repo.jj("status")
        repo.jj("--at-op", operation, "describe", "-r", change_id, "-m", "better")
        repo.jj("status")
        assert repo.show("divergent()", '"x"') == "xx"

        assert repo.call(repo.cli.converge, change_id) == (True, "")
        assert repo.show("divergent()") == ""
        assert repo.show(change_id) == "better\n"
        assert repo.jj("file", "show", "-r", change_id, "b.txt") == "b\nmore\n"

    def test_converge_explains_a_failure(self, divergent):
        ok, reason = divergent.call(divergent.cli.converge, divergent.change_id("@"))
        assert not ok
        assert reason == "Could not determine which description to use."

    def test_interdiff(self, divergent):
        versions = self.versions(divergent)
        divergent.write("b.txt", "changed\n")
        result = divergent.call(
            divergent.cli.interdiff, versions["theirs"].commit_id, "@"
        )
        assert result[0]
        assert "+changed" in result[1]

    def test_keep_the_working_copy_version(self, divergent):
        versions = self.versions(divergent)
        result = divergent.call(
            divergent.cli.keep_version, versions["ours"], [versions["theirs"]]
        )
        assert result == (True, "")
        assert divergent.show("divergent()") == ""
        assert divergent.show("@") == "ours\n"

    def test_keep_the_other_version(self, divergent):
        """The working copy and bookmarks go to the kept version."""
        divergent.jj("bookmark", "create", "feature", "-r", "@")
        versions = self.versions(divergent)
        result = divergent.call(
            divergent.cli.keep_version, versions["theirs"], [versions["ours"]]
        )
        assert result == (True, "")
        assert divergent.show("divergent()") == ""
        assert divergent.show("@") == "theirs\n"
        assert divergent.show("feature") == "theirs\n"

    def test_children_go_to_the_kept_version(self, stack):
        """Children are rebased, and merges keep their other parents."""
        middle = stack.change_id("@-")
        diverge(stack, middle)
        versions = self.versions(stack, f"change_id({middle})")
        ours, theirs = versions["ours"], versions["theirs"]
        stack.jj("new", ours.commit_id, "-m", "child")
        stack.jj("new", "root()", "-m", "side")
        stack.jj("new", ours.commit_id, "description('side*')", "-m", "merge")
        stack.jj("new", ours.commit_id, "description('child*')", "-m", "nested")

        result = stack.call(stack.cli.keep_version, theirs, [ours])
        assert result == (True, "")
        assert stack.show(f"change_id({middle})") == "theirs\n"
        for child, parents in (
            ("child", ["theirs"]),
            ("merge", ["side", "theirs"]),
            ("nested", ["child", "theirs"]),
        ):
            shown = stack.show(f"description('{child}*')-").split()
            assert sorted(shown) == parents

    def test_keep_an_immutable_version(self, divergent):
        """An immutable version cannot be edited, so a new change is created."""
        theirs = self.versions(divergent)["theirs"]
        alias = 'revset-aliases."immutable_heads()"'
        # Quoted, because jj reads an id that has only digits as a number
        divergent.jj("config", "set", "--repo", alias, f'"{theirs.commit_id}"')
        versions = self.versions(divergent)
        assert versions["theirs"].is_immutable
        result = divergent.call(
            divergent.cli.keep_version, versions["theirs"], [versions["ours"]]
        )
        assert result == (True, "")
        assert divergent.show("divergent()") == ""
        assert divergent.show("@-") == "theirs\n"


class TestEditFileInRevision:
    """Reading and writing files in revisions other than @."""

    @pytest.fixture
    def write(self, stack, tmp_path):
        """Write content to a file in the "base" change."""
        change_id = stack.change_id("@--")

        def write(content, base, path="a.txt"):
            source = tmp_path / "new"
            source.write_bytes(content)
            return stack.call(stack.cli.write_file, change_id, path, str(source), base)

        return write

    def test_supported_commands(self, repo):
        assert repo.call(repo.cli.supports_command, ["file", "edit"])
        assert not repo.call(repo.cli.supports_command, ["file", "missing"])

    def test_list_files(self, stack):
        result = stack.call(stack.cli.list_files, "@-")
        assert result == (True, ["a.txt", "b.txt"], ["b.txt"])

    def test_write_rebases_descendants(self, stack, write):
        result = write(b"zero\none\ntwo\n", b"one\ntwo\n")
        assert (result.status, result.message) == ("saved", "")
        assert result.content == b"zero\none\ntwo\n"
        assert stack.read("a.txt") == "zero\none\ntwo\nthree\n"
        assert stack.show("@") == "top\n\nbody\n"

    def test_one_undo_reverts_a_write(self, stack, write):
        write(b"changed\none\ntwo\n", b"one\ntwo\n")
        assert stack.call(stack.cli.undo) == (True, "")
        assert stack.read("a.txt") == "one\ntwo\nthree\n"

    def test_concurrent_change_is_not_overwritten(self, stack, write):
        result = write(b"mine\n", b"an older version\n")
        assert (result.status, result.content) == ("changed", b"one\ntwo\n")
        assert stack.jj("file", "show", "-r", "@--", "a.txt") == "one\ntwo\n"
        assert write(b"mine\n", None).status == "saved"

    def test_new_conflicts_are_reported(self, write):
        result = write(b"one\nTWO\n", b"one\ntwo\n")
        assert result.message == "new conflicts in 1 change(s)"

    def test_conflicted_file_can_be_saved_twice(self, stack, write, tmp_path):
        """The markers change on each save, which is not a concurrent change."""
        write(b"one\nTWO\n", b"one\ntwo\n")
        stack.jj("new")
        change_id = stack.change_id("@-")
        source = tmp_path / "new"
        ok, content = stack.call(stack.cli.read_file, change_id, "a.txt")
        assert ok
        assert b"<<<<<<<" in content
        for line in (b"more\n", b"even more\n"):
            source.write_bytes(content + line)
            result = stack.call(
                stack.cli.write_file, change_id, "a.txt", str(source), content
            )
            assert result.status == "saved"
            content = result.content
        source.write_bytes(b"one\nTWO\nthree\n")
        stack.call(stack.cli.write_file, change_id, "a.txt", str(source), content)
        assert stack.show("conflicts()") == ""

    def test_bytes_and_special_names_are_kept(self, stack, write):
        name = 'x [y] "z" é.txt'
        (stack.root / name).write_bytes(b"caf\xe9\r\n")
        stack.jj(
            "squash",
            "--into",
            "@--",
            "-u",
            f"root-file:{json.dumps(name, ensure_ascii=False)}",
        )
        result = write(b"th\xe9\r\n", b"caf\xe9\r\n", path=name)
        assert (result.status, result.content) == ("saved", b"th\xe9\r\n")

    def test_symlinks_are_refused(self, stack):
        (stack.root / "link").symlink_to("a.txt")
        ok, error = stack.call(stack.cli.read_file, "@", "link")
        assert not ok
        assert "not a file" in error


class TestHelp:
    """The documentation that jj prints."""

    def test_documented_commands_exist(self, repo):
        """This fails if jj renames or removes a command that we refer to."""
        ok, markdown = repo.call(repo.cli.get_command_docs)
        assert ok, markdown
        docs = parse_command_docs(markdown)
        names = {name for names in JJ_COMMANDS.values() for name in names}
        assert names - set(docs) == set()
        assert all(summarise(docs[name]) for name in names)

    def test_guides(self, repo):
        _, markdown = repo.call(repo.cli.get_command_docs)
        guides = parse_guides(parse_command_docs(markdown))
        assert {"revsets", "filesets", "templates"} <= set(guides)
        for name in guides:
            ok, text = repo.call(repo.cli.get_guide, name)
            assert ok, text
            assert text.startswith("# ")

    def test_docs_do_not_need_a_repository(self, repo, tmp_path):
        outside = JJCli(str(tmp_path))
        assert repo.call(outside.get_command_docs)[0]
        assert repo.call(outside.get_guide, "glossary")[0]


class TestConflicts:
    """Conflict queries."""

    def test_conflicted_change_is_listed(self, repo):
        repo.commit("base", a="base\n")
        repo.commit("left", a="left\n")
        repo.jj("new", "root()+")
        repo.write("a.txt", "right\n")
        repo.jj("describe", "-m", "right")
        repo.jj("rebase", "-r", "@", "-d", "description('left*')")

        current, conflicted, divergent = repo.call(repo.cli.get_status_info)
        assert divergent == []
        assert current.has_conflict
        assert [c.change_id for c in conflicted] == [current.change_id]
        ok, files = repo.call(repo.cli.resolve_list)
        assert ok
        assert [f.path for f in files] == ["a.txt"]
        assert "2-sided conflict" in files[0].description

    def test_no_conflicts(self, stack):
        assert stack.call(stack.cli.resolve_list) == (True, [])


class TestOperations:
    """Operation log, undo and workspaces."""

    def test_restore_an_operation(self, stack):
        before = stack.call(stack.cli.op_log)[0]
        assert before.is_current
        stack.jj("describe", "-m", "changed")
        assert stack.call(stack.cli.op_restore, before.op_id) == (True, "")
        assert stack.show("@") == "top\n\nbody\n"

    def test_new_workspace_shares_the_parents(self, stack, tmp_path):
        assert stack.call(stack.cli.workspace_add, str(tmp_path / "ws2")) == (True, "")
        assert stack.change_id("ws2@-") == stack.change_id("@-")
        workspaces = stack.call(stack.cli.workspace_list)
        assert [(w.name, w.is_current) for w in workspaces] == [
            ("default", True),
            ("ws2", False),
        ]
        assert os.path.samefile(workspaces[1].path, tmp_path / "ws2")
        assert stack.call(stack.cli.workspace_forget, ["ws2"]) == (True, "")

    def test_remove_workspace(self, stack, tmp_path):
        """Unsaved files are kept in a commit; the directory is deleted."""
        other, moved = tmp_path / "ws2", tmp_path / "moved"
        stack.jj("workspace", "add", str(other))
        stack.jj("workspace", "add", str(moved))
        moved.rename(tmp_path / "elsewhere")
        (other / "unsaved.txt").write_text("unsaved\n")

        workspaces = stack.call(stack.cli.workspace_list)
        assert [w.name for w in workspaces if w.is_removable] == ["ws2"]
        assert stack.call(stack.cli.workspace_remove, "ws2") == (True, "")
        assert not other.exists()
        assert stack.show("files('unsaved.txt')", '"found"') == "found"

        from_other = JJCli(str(tmp_path / "elsewhere"))
        workspaces = stack.call(from_other.workspace_list)
        assert not any(w.is_removable for w in workspaces)

    def test_undo_of_another_workspace_needs_permission(self, stack, tmp_path):
        other = tmp_path / "ws2"
        stack.jj("workspace", "add", str(other))
        stack.jj("describe", "-m", "elsewhere", cwd=other)
        ok, error = stack.call(stack.cli.undo)
        assert not ok
        assert jj_cli.is_cross_workspace_refusal(error)
        result = stack.call(stack.cli.undo, allow_cross_workspace=True)
        assert result == (True, "")

    def test_run_leaves_the_change_alone(self, stack):
        before = stack.show("@", "commit_id")
        command = ["sh", "-c", "test -f c.txt && echo x > new.txt"]
        assert stack.call(stack.cli.run_in_revision, command, "@").success
        assert not stack.call(stack.cli.run_in_revision, command, "@-").success
        assert stack.show("@", "commit_id") == before


class TestPush:
    """Pushes to a local bare repository."""

    @pytest.fixture
    def remote(self, stack, tmp_path):
        path = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
        stack.jj("git", "remote", "add", "origin", str(path))
        stack.jj("bookmark", "create", "main", "-r", "@--")
        stack.jj("git", "push", "--bookmark", "main")
        stack.jj("bookmark", "move", "main", "--to", "@-")
        return path

    @staticmethod
    def pushed(remote):
        """Return the subject of the remote's main branch."""
        return subprocess.check_output(
            ["git", "-C", str(remote), "log", "-1", "--format=%s", "main"],
            universal_newlines=True,
        ).strip()

    def test_push(self, stack, remote):
        ok, message = stack.call(stack.cli.git_push)
        assert ok
        assert message == "Changes to push to origin:"
        assert self.pushed(remote) == "middle"

    def test_confirmation(self, stack, remote):
        stack.jj("config", "set", "--repo", "git.confirm-before-push", "always")
        ok, message = stack.call(stack.cli.git_push)
        assert not ok
        assert jj_cli.is_push_unconfirmed(message)
        assert len(jj_cli.pending_push_changes(message)) == 2
        assert self.pushed(remote) == "base"

        ok, _ = stack.call(stack.cli.git_push, confirmed=True)
        assert ok
        assert self.pushed(remote) == "middle"

    def test_refs_that_differ_from_the_remote_are_listed_once(self, stack, remote):
        bookmarks = stack.call(stack.cli.bookmark_list)
        assert [(b.name, b.change_id) for b in bookmarks] == [
            ("main", stack.change_id("@-"))
        ]
        stack.call(stack.cli.bookmark_delete, ["main"])
        bookmarks = stack.call(stack.cli.bookmark_list)
        assert [(b.name, b.change_id) for b in bookmarks] == [("main", "(deleted)")]

    @pytest.mark.parametrize("name", ["v1", "v1+é", '"a|b"'])
    def test_push_tag(self, stack, remote, name):
        def remote_target():
            return subprocess.check_output(
                ["git", "-C", str(remote), "for-each-ref", "--format=%(objectname)"]
                + ["refs/tags/" + name.strip('"')],
                universal_newlines=True,
            ).strip()

        def preview():
            ok, changes = stack.call(stack.cli.preview_tag_push, name)
            assert ok, changes
            return changes[-1] if changes else ""

        stack.call(stack.cli.tag_set, name, "@-")
        assert [tag.name for tag in stack.call(stack.cli.tag_list)] == [name]
        assert "[add to " in preview()
        assert remote_target() == ""
        assert stack.call(stack.cli.git_push_tag, name) == (True, "")
        assert remote_target() == stack.show("@-", "commit_id")
        assert preview() == ""

        stack.call(stack.cli.tag_set, name, "@--")
        assert "[move " in preview()
        assert stack.call(stack.cli.git_push_tag, name) == (True, "")
        assert remote_target() == stack.show("@--", "commit_id")

        stack.call(stack.cli.tag_delete, [name])
        assert "[delete from " in preview()
        assert stack.call(stack.cli.git_push_tag, name) == (True, "")
        assert remote_target() == ""

    def test_push_tag_confirmation(self, stack, remote):
        stack.jj("config", "set", "--repo", "git.confirm-before-push", "always")
        stack.call(stack.cli.tag_set, "v1", "@-")
        ok, error = stack.call(stack.cli.git_push_tag, "v1")
        assert not ok
        assert jj_cli.is_push_unconfirmed(error)
        result = stack.call(stack.cli.git_push_tag, "v1", confirmed=True)
        assert result == (True, "")

    def test_push_change_reports_the_bookmark(self, stack, remote):
        ok, error, bookmark, _ = stack.call(stack.cli.git_push_change, "@")
        assert ok, error
        assert bookmark == stack.show("@", '"push-" ++ change_id.short()')
