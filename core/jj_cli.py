"""CLI wrapper for jj with async execution and output parsing."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import sublime

from .diff_selection import HUNK_HEADER_RE


def _get_startupinfo():
    """Return a STARTUPINFO that hides the console window on Windows."""
    if hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return si
    return None


@dataclass
class JJResult:
    """Result of a jj command execution."""

    success: bool
    stdout: Any  # str, or bytes if requested with binary
    stderr: str
    returncode: int


@dataclass
class ChangeInfo:
    """Information about a jj change."""

    # Ends in an offset such as "/0" if the change is divergent
    change_id: str
    commit_id: str
    description: str
    author: str
    timestamp: str
    is_empty: bool
    is_immutable: bool
    is_working_copy: bool
    bookmarks: list = field(default_factory=list)
    # Unique prefix highlighting
    change_id_prefix: str = ""  # The unique prefix part
    change_id_rest: str = ""  # The rest after the prefix
    has_conflict: bool = False
    age: str = ""  # Relative age, e.g. "3 days ago"

    @property
    def is_divergent(self):
        """Whether other visible commits have the same change id."""
        return "/" in self.change_id


@dataclass
class DiffHunk:
    """Represents a diff hunk for gutter markers."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    hunk_type: str  # 'added', 'modified', 'deleted'
    lines: list = field(default_factory=list)


@dataclass
class OperationInfo:
    """Information about a jj operation (from jj op log)."""

    op_id: str
    description: str
    timestamp: str
    user: str
    is_snapshot: bool
    is_current: bool


@dataclass
class EvologEntry:
    """One entry in a change's evolution log (a past commit version)."""

    commit_id: str
    description: str
    timestamp: str


@dataclass
class WorkspaceInfo:
    """Information about a jj workspace."""

    name: str
    change_id: str
    description: str
    path: str = ""  # Recorded directory; it may have been moved or deleted
    is_current: bool = False

    @property
    def is_removable(self):
        """Whether jj can remove the workspace from outside it.

        The main workspace contains the repository; the others have a file
        that refers to it.
        """
        return not self.is_current and os.path.isfile(
            os.path.join(self.path, ".jj", "repo")
        )


@dataclass
class FileMatch:
    """A search match from jj file search."""

    path: str
    line: int
    text: str


@dataclass
class FileWriteResult:
    """Result of writing a file to a revision."""

    status: str  # "saved", "changed" (by another process) or "failed"
    content: bytes = b""  # The file in the revision, unless failed
    message: str = ""  # The error, or a note about new conflicts


@dataclass
class ConflictedFile:
    """A conflicted file as reported by jj resolve --list."""

    path: str
    description: str


@dataclass
class BookmarkInfo:
    """Information about a jj bookmark."""

    name: str
    change_id: str
    description: str


_executor: ThreadPoolExecutor | None = None
_generation: int = 0


def _make_success_callback(callback):
    """Create a standard callback handler for success/error results.

    Returns a function that calls callback(success, error) where error is
    empty string on success, or stderr on failure.
    """

    def on_result(result):
        callback(result.success, result.stderr if not result.success else "")

    return on_result


def is_cross_workspace_refusal(error):
    """Check whether jj undo refused an operation from another workspace."""
    return "Refusing to undo" in error and "performed in workspace" in error


# Overrides git.confirm-before-push once the user has confirmed the push
PUSH_CONFIRMED_ARGS = ["--config", "git.confirm-before-push=never"]


def is_push_unconfirmed(output):
    """Check whether jj git push stopped because it needs confirmation.

    With git.confirm-before-push set (jj 0.48) and no terminal, jj answers
    its own prompt with "no" and exits successfully without pushing.
    """
    return "Aborting; nothing was changed." in output


def pending_push_changes(output):
    """Return the lines describing the changes that a push would make.

    The output is from a push that awaits confirmation, or from a dry run.
    """
    lines = []
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(("Continue?", "Dry-run requested")):
            break
        if lines or line.startswith("Changes to push to "):
            lines.append(line)
    return [line for line in lines if line]


def _get_executor() -> ThreadPoolExecutor:
    """Get or create the thread pool executor."""
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="sublime-jujutsu-worker"
        )
    return _executor


def init_executor():
    """Initialise the executor. Called from plugin_loaded()."""
    global _generation
    _generation += 1
    _get_executor()


class JJCli:
    """Wrapper for jj CLI commands."""

    # Templates for machine-readable output
    # Use ||| as separator to avoid tab/space conversion issues
    FIELD_SEP = "|||"

    # A plain change id does not resolve if the change is divergent. The
    # offset selects one of its commits (jj 0.37 or later).
    CHANGE_OFFSET = 'if(divergent, "/" ++ change_offset)'

    STATUS_TEMPLATE = (
        "change_id.short(8) ++ " + CHANGE_OFFSET + ' ++ "|||" ++ '
        'commit_id.short(8) ++ "|||" ++ '
        'if(description, description.first_line(), "(no description)") ++ "|||" ++ '
        'author.email() ++ "|||" ++ '
        'committer.timestamp().format("%Y-%m-%d %H:%M") ++ "|||" ++ '
        'if(empty, "true", "false") ++ "|||" ++ '
        'if(immutable, "true", "false") ++ "|||" ++ '
        'if(self.contained_in("@"), "true", "false") ++ "|||" ++ '
        'bookmarks.join(",") ++ "|||" ++ '
        'change_id.shortest(8).prefix() ++ "|||" ++ '
        "change_id.shortest(8).rest() ++ " + CHANGE_OFFSET + ' ++ "|||" ++ '
        'if(conflict, "true", "false")'
    )

    LOG_TEMPLATE = (
        "change_id.short(8) ++ " + CHANGE_OFFSET + ' ++ "|||" ++ '
        'commit_id.short(8) ++ "|||" ++ '
        'if(description, description.first_line(), "(no description)") ++ "|||" ++ '
        'author.email() ++ "|||" ++ '
        'committer.timestamp().format("%Y-%m-%d %H:%M") ++ "|||" ++ '
        'if(empty, "true", "false") ++ "|||" ++ '
        'if(immutable, "true", "false") ++ "|||" ++ '
        'if(self.contained_in("@"), "true", "false") ++ "|||" ++ '
        'bookmarks.join(",") ++ "|||" ++ '
        'change_id.shortest(8).prefix() ++ "|||" ++ '
        "change_id.shortest(8).rest() ++ " + CHANGE_OFFSET + ' ++ "|||" ++ '
        'if(conflict, "true", "false") ++ "|||" ++ '
        'committer.timestamp().ago() ++ "\\n"'
    )

    def __init__(self, repo_root):
        self.repo_root = repo_root

    @property
    def jj_path(self):
        """The jj executable; read on each use, so that changes take effect."""
        settings = sublime.load_settings("Jujutsu.sublime-settings")
        return os.path.expanduser(settings.get("jj_path") or "jj")

    # Default timeout for jj commands, in seconds
    DEFAULT_TIMEOUT = 30

    def _run_sync(self, args, cwd=None, input_text=None, timeout=None, binary=False):
        """Run a jj command synchronously.

        With binary, stdout is returned as bytes.
        """
        cmd = [self.jj_path] + args
        working_dir = cwd or self.repo_root
        timeout = timeout or self.DEFAULT_TIMEOUT

        try:
            env = os.environ.copy()
            # Ensure consistent output format
            env["NO_COLOR"] = "1"

            process = subprocess.Popen(
                cmd,
                cwd=working_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.PIPE if input_text else None,
                env=env,
                startupinfo=_get_startupinfo(),
            )
            stdout, stderr = process.communicate(
                input=input_text.encode() if input_text else None, timeout=timeout
            )
            return JJResult(
                success=process.returncode == 0,
                stdout=stdout if binary else stdout.decode("utf-8", errors="replace"),
                stderr=stderr.decode("utf-8", errors="replace"),
                returncode=process.returncode,
            )
        except subprocess.TimeoutExpired:
            process.kill()
            return JJResult(
                success=False,
                stdout="",
                stderr="Command timed out",
                returncode=-1,
            )
        except OSError:
            return JJResult(
                success=False,
                stdout="",
                stderr=f"jj executable not found: {self.jj_path}",
                returncode=-1,
            )
        except Exception as e:
            return JJResult(
                success=False,
                stdout="",
                stderr=str(e),
                returncode=-1,
            )

    def run_async(
        self, args, callback, cwd=None, input_text=None, timeout=None, binary=False
    ):
        """Run a jj command asynchronously and call callback on main thread."""
        task_generation = _generation

        def execute():
            result = self._run_sync(args, cwd, input_text, timeout, binary)
            if task_generation == _generation:
                sublime.set_timeout(lambda: callback(result), 0)

        _get_executor().submit(execute)

    def run(self, args, cwd=None, input_text=None):
        """Run a jj command synchronously (use sparingly)."""
        return self._run_sync(args, cwd, input_text)

    def get_current_change(self, callback):
        """Get information about the current working copy change."""

        def on_result(result):
            if not result.success:
                callback(None)
                return

            info = self._parse_change_info(result.stdout.strip())
            callback(info)

        self.run_async(
            ["log", "-r", "@", "-T", self.STATUS_TEMPLATE, "--no-graph"], on_result
        )

    # Evolog entries expose the commit via the `commit` keyword rather
    # than top-level commit keywords
    EVOLOG_TEMPLATE = (
        'commit.commit_id().short(8) ++ "|||" ++ '
        "if(commit.description(), commit.description().first_line(), "
        '"(no description)") ++ "|||" ++ '
        'commit.committer().timestamp().format("%Y-%m-%d %H:%M") ++ "\\n"'
    )

    def get_evolog(self, callback, revision="@", limit=50):
        """Get the evolution log of a change (its past commit versions).

        Callback receives a list of EvologEntry, newest first.
        """

        def on_result(result):
            if not result.success:
                callback([])
                return

            entries = []
            for line in result.stdout.strip().split("\n"):
                if not line:
                    continue
                parts = line.split(self.FIELD_SEP)
                if len(parts) < 3:
                    continue
                entries.append(
                    EvologEntry(
                        commit_id=parts[0],
                        description=parts[1],
                        timestamp=parts[2],
                    )
                )
            callback(entries)

        args = [
            "evolog",
            "-r",
            revision,
            "--no-graph",
            "-n",
            str(limit),
            "-T",
            self.EVOLOG_TEMPLATE,
        ]
        self.run_async(args, on_result)

    # Per-line annotate template. Passed explicitly rather than relying on
    # templates.file_annotate so that broken or outdated user template
    # aliases cannot break the command.
    ANNOTATE_TEMPLATE = (
        'commit.change_id().shortest(8) ++ "  " ++ '
        'pad_end(20, truncate_end(20, commit.author().email())) ++ "  " ++ '
        'commit.committer().timestamp().format("%Y-%m-%d") ++ "  " ++ '
        'pad_start(4, line_number) ++ ": " ++ content'
    )

    # Matches jj file search -n output: path:line:content
    FILE_SEARCH_RE = re.compile(r"^(?P<path>.+?):(?P<line>\d+):(?P<text>.*)$")

    def file_search(self, pattern, callback):
        """Search file contents in the working copy (jj file search).

        The pattern is a regular expression. Callback receives
        (success, matches_or_error) where matches is a list of FileMatch.
        Requires jj 0.44 or later for line numbers.
        """

        def on_result(result):
            if not result.success:
                callback(False, result.stderr)
                return

            matches = []
            for line in result.stdout.splitlines():
                match = self.FILE_SEARCH_RE.match(line)
                if match:
                    matches.append(
                        FileMatch(
                            path=match.group("path"),
                            line=int(match.group("line")),
                            text=match.group("text").strip(),
                        )
                    )
            callback(True, matches)

        self.run_async(
            ["file", "search", "--pattern", pattern, "--line-number"], on_result
        )

    def supports_command(self, command, callback):
        """Check whether the installed jj has a command, e.g. ["file", "edit"]."""
        self.run_async([*command, "--help"], lambda result: callback(result.success))

    def get_command_docs(self, callback):
        """Get the documentation of all jj commands, in Markdown.

        Callback receives (success, markdown_or_error).
        """
        self._get_docs(["util", "markdown-help"], callback)

    def get_guide(self, name, callback):
        """Get one of the longer documents, such as "revsets", in Markdown.

        Callback receives (success, markdown_or_error).
        """
        self._get_docs(["help", "--keyword", name], callback)

    def _get_docs(self, args, callback):
        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        # The working copy is irrelevant, and may be stale
        self.run_async([*args, "--ignore-working-copy", "--no-pager"], on_result)

    def list_files(self, revision, callback):
        """List the files in a revision.

        Callback receives (success, paths_or_error, changed_paths), where
        changed_paths includes files that the revision deletes.
        """

        def on_files(files):
            if not files.success:
                callback(False, files.stderr, [])
                return

            def on_changed(changed):
                callback(True, files.stdout.splitlines(), changed.stdout.splitlines())

            self.run_async(["diff", "-r", revision, "--name-only"], on_changed)

        self.run_async(["file", "list", "-r", revision], on_files)

    def read_file(self, revision, path, callback):
        """Read a file in a revision.

        Callback receives (success, bytes_or_error).
        """

        def on_result(result):
            if not result.success or "is not a file" in result.stderr:
                callback(False, result.stderr)
            else:
                callback(True, result.stdout)

        # Quoted, because special characters have a meaning in filesets
        fileset = f"root-file:{json.dumps(path, ensure_ascii=False)}"
        self.run_async(
            ["file", "show", "-r", revision, fileset], on_result, binary=True
        )

    NEW_CONFLICTS_RE = re.compile(r"New conflicts appeared in (\d+) commits")

    def write_file(self, change_id, path, source, base, callback):
        """Replace a file in a change with the content of another file.

        Descendants are rebased. Requires jj 0.46 or later.

        Args:
            change_id: Change to modify
            path: File in the change, relative to the repository root
            source: Absolute path of the file with the new content
            base: Expected current content; nothing is written if it
                differs. None writes unconditionally.
            callback: Called with a FileWriteResult
        """

        def fail(error):
            callback(FileWriteResult("failed", message=error.strip()))

        def on_commit(result):
            if not result.success:
                fail(result.stderr)
                return
            # If another process rewrites the change after the check, the
            # use of a commit id makes it divergent. No edits are lost.
            commit_id = result.stdout

            def on_current(success, content_or_error):
                if not success:
                    fail(content_or_error)
                elif base is not None and content_or_error != base:
                    callback(FileWriteResult("changed", content_or_error))
                else:
                    write(commit_id)

            self.read_file(commit_id, path, on_current)

        def write(commit_id):
            # jj appends the path of a temporary copy to the editor command
            copy = ["cmd", "/c", "copy", "/y"] if os.name == "nt" else ["cp"]
            editor = json.dumps([*copy, source], ensure_ascii=False)
            args = ["file", "edit", "-r", commit_id, "--config", f"ui.editor={editor}"]
            self.run_async([*args, "--", path], on_written)

        def on_written(result):
            if not result.success:
                fail(result.stderr)
                return
            match = self.NEW_CONFLICTS_RE.search(result.stderr)
            message = f"new conflicts in {match.group(1)} change(s)" if match else ""

            def on_content(success, content_or_error):
                if success:
                    callback(FileWriteResult("saved", content_or_error, message))
                else:
                    fail(content_or_error)

            # Conflict markers include commit ids, so the stored content can
            # differ from the source
            self.read_file(change_id, path, on_content)

        self.run_async(
            ["log", "--no-graph", "-r", change_id, "-T", "commit_id"], on_commit
        )

    def annotate_file(self, path, callback):
        """Annotate a file with the change that last modified each line.

        Callback receives (success, text_or_error).
        """

        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        self.run_async(
            ["file", "annotate", path, "-T", self.ANNOTATE_TEMPLATE], on_result
        )

    OP_LOG_TEMPLATE = (
        'id.short(12) ++ "|||" ++ '
        'description.first_line() ++ "|||" ++ '
        'time.start().format("%Y-%m-%d %H:%M:%S") ++ "|||" ++ '
        'user ++ "|||" ++ '
        'if(snapshot, "true", "false") ++ "|||" ++ '
        'if(current_operation, "true", "false") ++ "\\n"'
    )

    def op_log(self, callback, limit=100):
        """Get the operation log.

        Callback receives a list of OperationInfo, newest first.
        """

        def on_result(result):
            if not result.success:
                callback([])
                return

            operations = []
            for line in result.stdout.strip().split("\n"):
                if not line:
                    continue
                info = self._parse_operation_info(line)
                if info:
                    operations.append(info)
            callback(operations)

        args = [
            "op",
            "log",
            "--no-graph",
            "-n",
            str(limit),
            "-T",
            self.OP_LOG_TEMPLATE,
        ]
        self.run_async(args, on_result)

    def _parse_operation_info(self, line):
        """Parse a line of op log template output into OperationInfo."""
        parts = line.split(self.FIELD_SEP)
        if len(parts) < 6:
            return None

        return OperationInfo(
            op_id=parts[0],
            description=parts[1] or "(no description)",
            timestamp=parts[2],
            user=parts[3],
            is_snapshot=parts[4] == "true",
            is_current=parts[5] == "true",
        )

    def op_restore(self, op_id, callback):
        """Restore the repository to the state at the given operation."""
        self.run_async(["op", "restore", op_id], _make_success_callback(callback))

    def get_status_info(self, callback):
        """Get working copy change info plus mutable changes needing attention.

        Callback receives (current_change, conflicted, divergent) where
        current_change is a ChangeInfo (or None on error). The others are
        lists of ChangeInfo for mutable changes that contain conflicted
        files or are divergent (possibly including the working copy).
        """

        def on_result(result):
            if not result.success:
                callback(None, [], [])
                return

            current = None
            conflicted = []
            divergent = []
            for line in result.stdout.strip().split("\n"):
                if not line:
                    continue
                info = self._parse_change_info(line)
                if info is None:
                    continue
                if info.is_working_copy:
                    current = info
                if info.has_conflict:
                    conflicted.append(info)
                if info.is_divergent and not info.is_immutable:
                    divergent.append(info)
            callback(current, conflicted, divergent)

        self.run_async(
            [
                "log",
                "-r",
                "@ | (mutable() & (conflicts() | divergent()))",
                "-T",
                self.LOG_TEMPLATE,
                "--no-graph",
            ],
            on_result,
        )

    def converge(self, change_id, callback):
        """Combine the mutable versions of a divergent change.

        Callback receives (success, reason), where reason explains in one
        line why jj could not combine them.
        """

        def on_result(result):
            if result.success:
                callback(True, "")
            elif "unrecognized subcommand" in result.stderr:
                callback(False, "Combining versions requires jj 0.45 or later")
            else:
                lines = [ln for ln in result.stderr.splitlines() if ln.strip()]
                reasons = [ln for ln in lines if ln.startswith("Could not")]
                callback(False, (reasons or lines or ["Could not combine them"])[0])

        revset = f"change_id({change_id}) & mutable()"
        self.run_async(["converge", "--no-interactive", "-r", revset], on_result)

    def interdiff(self, from_rev, to_rev, callback):
        """Get the difference between the changes made by two revisions.

        Callback receives (success, text_or_error).
        """

        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        self.run_async(
            ["interdiff", "--git", "--from", from_rev, "--to", to_rev], on_result
        )

    def keep_version(self, kept, discarded, callback):
        """Keep one version of a divergent change and abandon the others.

        The working copy, bookmarks and children of the discarded versions
        go to the kept version first, because jj abandon deletes bookmarks
        and rebases children onto the parents.

        Args:
            kept: ChangeInfo of the version to keep
            discarded: List of ChangeInfo of the other versions
            callback: Called with (success, error_message)
        """
        ids = [version.commit_id for version in discarded]
        revset = " | ".join(ids)

        def on_children(result):
            if not result.success:
                callback(False, result.stderr)
                return

            commands = []
            if any(version.is_working_copy for version in discarded):
                verb = "new" if kept.is_immutable else "edit"
                commands.append([verb, kept.commit_id])
            commands.append(
                ["bookmark", "move", "--from", revset, "--to", kept.commit_id, "-B"]
            )
            for child in result.stdout.split():
                parents = f"({child}- ~ ({revset})) | {kept.commit_id}"
                commands.append(["rebase", "-s", child, "-d", parents])
            commands.append(["abandon", *ids])
            self._run_in_sequence(commands, callback)

        # Descendants come first, so rebasing a child does not rewrite
        # the children that follow it
        children = f"children({revset}) ~ ({revset}) ~ ::{kept.commit_id}"
        self.run_async(
            ["log", "--no-graph", "-r", children, "-T", 'commit_id ++ "\n"'],
            on_children,
        )

    def _run_in_sequence(self, commands, callback):
        """Run jj commands in order, stopping at the first failure."""

        def run_next(index):
            def on_result(result):
                if not result.success:
                    callback(False, result.stderr)
                elif index + 1 < len(commands):
                    run_next(index + 1)
                else:
                    callback(True, "")

            self.run_async(commands[index], on_result)

        run_next(0)

    def resolve_list(self, callback, revision=None):
        """List conflicted files for a revision (default: @).

        Callback receives (success, files_or_error): a list of
        ConflictedFile on success, or an error message string on failure.
        A revision without conflicts yields (True, []).
        """

        def on_result(result):
            if not result.success:
                if "No conflicts found" in result.stderr:
                    callback(True, [])
                else:
                    callback(False, result.stderr)
                return
            callback(True, self._parse_resolve_list(result.stdout))

        args = ["resolve", "--list"]
        if revision:
            args.extend(["-r", revision])
        self.run_async(args, on_result)

    # Columns are separated by runs of whitespace, e.g.
    # "path/to/file.txt    2-sided conflict"
    RESOLVE_LIST_RE = re.compile(r"^(?P<path>.+?)(?:\t+|\s{2,})(?P<desc>\S.*)$")

    def _parse_resolve_list(self, output):
        """Parse jj resolve --list output into ConflictedFile objects."""
        files = []
        for line in output.splitlines():
            if not line.strip():
                continue
            match = self.RESOLVE_LIST_RE.match(line)
            if match:
                files.append(
                    ConflictedFile(
                        path=match.group("path"),
                        description=match.group("desc").strip(),
                    )
                )
            else:
                files.append(ConflictedFile(path=line.strip(), description=""))
        return files

    # Two-line-per-entry template for the graph log view
    GRAPH_LOG_TEMPLATE = (
        "change_id.shortest(8) ++ " + CHANGE_OFFSET + ' ++ "  " ++ '
        'if(description, description.first_line(), "(no description set)") ++ '
        'if(empty, " (empty)", "") ++ '
        'if(conflict, " (conflict)", "") ++ '
        'if(divergent, " (divergent)", "") ++ '
        'if(bookmarks, "  [" ++ bookmarks.join(", ") ++ "]", "") ++ "\\n" ++ '
        'author.email() ++ "  " ++ '
        'committer.timestamp().format("%Y-%m-%d %H:%M") ++ "\\n"'
    )

    def get_log_graph(self, callback, revset=None, limit=200):
        """Get the log rendered as a graph, plus per-change metadata.

        Callback receives (success, text_or_error, changes_by_id) where
        changes_by_id maps each change id present in the graph to its
        ChangeInfo. Without a revset, jj's configured default revset is
        used.
        """

        graph_args = ["log", "-T", self.GRAPH_LOG_TEMPLATE, "-n", str(limit)]
        info_args = [
            "log",
            "--no-graph",
            "-T",
            self.LOG_TEMPLATE,
            "-n",
            str(limit),
        ]
        if revset:
            graph_args.extend(["-r", revset])
            info_args.extend(["-r", revset])

        def on_graph(result):
            if not result.success:
                callback(False, result.stderr, {})
                return
            graph_text = result.stdout

            def on_info(info_result):
                if not info_result.success:
                    callback(False, info_result.stderr, {})
                    return
                changes_by_id = {}
                for line in info_result.stdout.strip().split("\n"):
                    if not line:
                        continue
                    info = self._parse_change_info(line)
                    if info:
                        changes_by_id[info.change_id] = info
                callback(True, graph_text, changes_by_id)

            self.run_async(info_args, on_info)

        self.run_async(graph_args, on_graph)

    def get_diff_stat(self, callback, revision="@"):
        """Get diff statistics for a revision.

        Callback receives (success, text_or_error).
        """

        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        self.run_async(["diff", "-r", revision, "--stat"], on_result)

    def get_description(self, callback, revision="@"):
        """Get the full multi-line description of a revision.

        Callback receives (success, text_or_error).
        """

        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        self.run_async(
            ["log", "-r", revision, "--no-graph", "-T", "description"], on_result
        )

    def get_descriptions(self, callback, revisions):
        """Get the non-empty descriptions of the given revisions.

        Callback receives (success, descriptions_or_error), with ancestors
        before descendants.
        """

        def on_result(result):
            if not result.success:
                callback(False, result.stderr)
                return
            descriptions = [
                json.loads(line).strip() for line in result.stdout.splitlines() if line
            ]
            callback(True, [text for text in descriptions if text])

        self.run_async(
            [
                "log",
                "-r",
                " | ".join(revisions),
                "--reversed",
                "--no-graph",
                "-T",
                'description.escape_json() ++ "\\n"',
            ],
            on_result,
        )

    def get_log(self, callback, revset="::", limit=50, paths=None):
        """Get commit log, optionally restricted to the given paths."""

        def on_result(result):
            if not result.success:
                callback([])
                return

            changes = []
            for line in result.stdout.strip().split("\n"):
                if line:
                    info = self._parse_change_info(line)
                    if info:
                        changes.append(info)
            callback(changes)

        args = [
            "log",
            "-r",
            revset,
            "-T",
            self.LOG_TEMPLATE,
            "--no-graph",
            "-n",
            str(limit),
        ]
        if paths:
            args.extend(["--"] + list(paths))
        self.run_async(args, on_result)

    def get_diff(self, callback, file_path=None):
        """Get diff for the working copy, optionally for a specific file."""

        def on_result(result):
            if not result.success:
                callback([])
                return

            hunks = self._parse_git_diff(result.stdout, file_path)
            callback(hunks)

        args = ["diff", "--git"]
        if file_path:
            args.extend(["--", file_path])
        self.run_async(args, on_result)

    def get_file_diff(self, file_path, callback):
        """Get diff for a specific file."""
        self.get_diff(callback, file_path)

    def new(self, callback, message=None, revision=None):
        """Create a new change, optionally on top of a specific revision."""
        args = ["new"]
        if revision:
            args.append(revision)
        if message:
            args.extend(["-m", message])
        self.run_async(args, _make_success_callback(callback))

    def describe(self, message, callback, revision=None):
        """Set description for a change.

        If revision is None, describes the current change (@).
        """
        args = ["describe", "-m", message]
        if revision:
            args.extend(["-r", revision])
        self.run_async(args, _make_success_callback(callback))

    def commit(self, message, callback):
        """Commit current change (describe + new)."""
        self.run_async(["commit", "-m", message], _make_success_callback(callback))

    def squash(self, callback, use_dest_message=False):
        """Squash current change into parent.

        Without use_dest_message, jj opens a text editor if both changes
        have a description.
        """
        args = ["squash"]
        if use_dest_message:
            args.append("--use-destination-message")
        self.run_async(args, _make_success_callback(callback))

    def absorb(self, callback, from_rev=None):
        """Absorb changes into ancestor commits.

        Moves changes from the source revision into the stack of mutable
        revisions where the corresponding lines were last modified.
        """
        args = ["absorb"]
        if from_rev:
            args.extend(["--from", from_rev])
        self.run_async(args, _make_success_callback(callback))

    def squash_flexible(
        self, sources, destination, use_dest_message, callback, message=None
    ):
        """Flexible squash with multiple sources and destination.

        sources: list of revision IDs to squash from
        destination: revision ID to squash into
        use_dest_message: if True, discard source messages and use destination's
        message: description of the result. Without it or use_dest_message, jj
            opens a text editor if several of the changes have a description
        """
        args = ["squash"]

        # Add source revisions
        for source in sources:
            args.extend(["--from", source])

        # Add destination
        args.extend(["--into", destination])

        # Optionally discard source messages
        if use_dest_message:
            args.append("--use-destination-message")
        elif message is not None:
            args.append(f"--message={message}")

        self.run_async(args, _make_success_callback(callback))

    def abandon(self, callback, revision=None):
        """Abandon a change (default: the current change)."""
        args = ["abandon"]
        if revision:
            args.append(revision)
        self.run_async(args, _make_success_callback(callback))

    def undo(self, callback, allow_cross_workspace=False):
        """Undo last operation.

        From jj 0.46, an operation performed in another workspace is only
        undone with allow_cross_workspace.
        """
        args = ["undo"]
        if allow_cross_workspace:
            args.append("--allow-cross-workspace")
        self.run_async(args, _make_success_callback(callback))

    def edit(self, revision, callback):
        """Edit (checkout) a specific revision."""
        self.run_async(["edit", revision], _make_success_callback(callback))

    def rebase(self, revision, destination, callback):
        """Rebase a revision onto a destination."""
        self.run_async(
            ["rebase", "-r", revision, "-d", destination],
            _make_success_callback(callback),
        )

    def rebase_source(self, source, destination, callback):
        """Rebase a revision and its descendants onto a destination."""
        self.run_async(
            ["rebase", "-s", source, "-d", destination],
            _make_success_callback(callback),
        )

    def rebase_insert_before(self, revision, target, callback):
        """Insert revision before target (make revision a parent of target)."""
        self.run_async(
            ["rebase", "-r", revision, "--insert-before", target],
            _make_success_callback(callback),
        )

    def rebase_insert_after(self, revision, target, callback):
        """Insert revision after target (make revision a child of target)."""
        self.run_async(
            ["rebase", "-r", revision, "--insert-after", target],
            _make_success_callback(callback),
        )

    def rebase_flexible(self, source_mode, source_rev, dest_mode, dest_rev, callback):
        """Flexible rebase with full mode control.

        source_mode: 'revision' (-r), 'source' (-s), or 'branch' (-b)
        dest_mode: 'onto' (-d), 'after' (-A), or 'before' (-B)
        """
        args = ["rebase"]

        # Source mode
        if source_mode == "revision":
            args.extend(["-r", source_rev])
        elif source_mode == "source":
            args.extend(["-s", source_rev])
        elif source_mode == "branch":
            args.extend(["-b", source_rev])

        # Destination mode
        if dest_mode == "onto":
            args.extend(["-d", dest_rev])
        elif dest_mode == "after":
            args.extend(["-A", dest_rev])
        elif dest_mode == "before":
            args.extend(["-B", dest_rev])

        self.run_async(args, _make_success_callback(callback))

    def get_diff_raw(self, callback, revision="@", context=3, paths=None):
        """Get raw diff output for a revision.

        Args:
            callback: Called with (success, diff_text_or_error)
            revision: Revision to diff (default: @)
            context: Number of context lines around changes (default: 3)
            paths: Optional list of paths to restrict the diff to
        """

        def on_result(result):
            callback(result.success, result.stdout if result.success else result.stderr)

        args = ["diff", "-r", revision, "--git", "--context", str(context)]
        if paths:
            args.extend(["--"] + list(paths))
        self.run_async(args, on_result)

    # Bookmark template for machine-readable output. If a remote's position
    # differs from the local one, jj lists it as a separate entry.
    BOOKMARK_TEMPLATE = (
        'if(remote, "", name ++ "|||" ++ '
        "if(normal_target, normal_target.change_id().short(8) ++ "
        'if(normal_target.divergent(), "/" ++ normal_target.change_offset()), '
        '"(deleted)") ++ "|||" ++ '
        'if(normal_target, normal_target.description().first_line(), "") ++ "\\n")'
    )

    def _parse_ref_list(self, output):
        """Parse bookmark/tag list template output into BookmarkInfo objects."""
        refs = []
        for line in output.strip().split("\n"):
            if line:
                parts = line.split(self.FIELD_SEP)
                if len(parts) >= 3:
                    refs.append(
                        BookmarkInfo(
                            name=parts[0],
                            change_id=parts[1],
                            description=parts[2] or "(no description)",
                        )
                    )
        return refs

    def bookmark_list(self, callback):
        """Get list of bookmarks with their targets."""

        def on_result(result):
            callback(self._parse_ref_list(result.stdout) if result.success else [])

        self.run_async(["bookmark", "list", "-T", self.BOOKMARK_TEMPLATE], on_result)

    def tag_list(self, callback):
        """Get list of tags with their targets.

        Tags share the bookmark template keywords, so entries are returned
        as BookmarkInfo objects.
        """

        def on_result(result):
            callback(self._parse_ref_list(result.stdout) if result.success else [])

        self.run_async(["tag", "list", "-T", self.BOOKMARK_TEMPLATE], on_result)

    def tag_set(self, name, revision, callback):
        """Create or update a tag (with --allow-move)."""
        args = ["tag", "set", name, "-r", revision, "--allow-move"]
        self.run_async(args, _make_success_callback(callback))

    def tag_delete(self, names, callback):
        """Delete one or more tags."""
        args = ["tag", "delete"] + list(names)
        self.run_async(args, _make_success_callback(callback))

    def bookmark_set(self, name, revision, callback):
        """Create or update a bookmark (with --allow-backwards)."""
        args = ["bookmark", "set", name, "-r", revision, "-B"]
        self.run_async(args, _make_success_callback(callback))

    def bookmark_move(self, name, revision, callback):
        """Move an existing bookmark to a new revision."""
        args = ["bookmark", "move", name, "--to", revision, "-B"]
        self.run_async(args, _make_success_callback(callback))

    def bookmark_delete(self, names, callback):
        """Delete one or more bookmarks."""
        args = ["bookmark", "delete"] + list(names)
        self.run_async(args, _make_success_callback(callback))

    def bookmark_rename(self, old_name, new_name, callback):
        """Rename a bookmark."""
        args = ["bookmark", "rename", old_name, new_name]
        self.run_async(args, _make_success_callback(callback))

    def git_push_change(self, revision, callback, confirmed=False):
        """Push a change by creating a bookmark (jj git push -c).

        Callback receives (success, error, bookmark_name, pr_url). A push
        that needs confirmation fails with an error for which
        is_push_unconfirmed() is true; retry it with confirmed.
        """

        def on_result(result):
            bookmark_name = None
            pr_url = None

            # Parse output for bookmark name
            # Format: "Creating bookmark X for revision Y"
            output = result.stdout + result.stderr
            if is_push_unconfirmed(output):
                callback(False, output, None, None)
                return

            for line in output.split("\n"):
                if "Creating bookmark" in line or "bookmark" in line.lower():
                    # Try to extract bookmark name
                    match = re.search(r"Creating bookmark (\S+)", line)
                    if match:
                        bookmark_name = match.group(1)

                # Look for GitHub PR URL
                if "github.com" in line and "/pull/new/" in line:
                    # Extract URL from line
                    match = re.search(r"(https://github\.com/\S+/pull/new/\S+)", line)
                    if match:
                        pr_url = match.group(1)

            callback(
                result.success,
                result.stderr if not result.success else "",
                bookmark_name,
                pr_url,
            )

        args = ["git", "push", "-c", revision]
        if confirmed:
            args.extend(PUSH_CONFIRMED_ARGS)
        self.run_async(args, on_result)

    def fix(self, callback, source=None):
        """Run configured formatters over revisions (jj fix).

        Without a source, jj's default applies: the revsets.fix setting,
        or reachable(@, mutable()). Callback receives (success, message)
        where message is jj's summary line on success or stderr on failure.
        """

        def on_result(result):
            if not result.success:
                callback(False, result.stderr)
                return
            output = (result.stderr or result.stdout).strip()
            summary = output.split("\n")[0] if output else "Fix complete"
            callback(True, summary)

        args = ["fix"]
        if source:
            args.extend(["-s", source])
        self.run_async(args, on_result)

    def git_fetch(self, callback):
        """Fetch from git remote."""
        self.run_async(["git", "fetch"], _make_success_callback(callback))

    def git_push(self, callback, allow_conflicts=False, confirmed=False):
        """Push all tracked bookmarks pointing to ancestors of @.

        Callback receives (success, message) where message is jj's summary
        line on success (e.g. which bookmarks moved) or stderr on failure.
        With allow_conflicts, commits with unresolved conflicts may be
        pushed (jj 0.44 or later). A push that needs confirmation fails
        with a message for which is_push_unconfirmed() is true; retry it
        with confirmed.
        """

        def on_result(result):
            if not result.success:
                callback(False, result.stderr)
                return
            output = (result.stderr or result.stdout).strip()
            if is_push_unconfirmed(output):
                callback(False, output)
                return
            summary = output.split("\n")[0] if output else "Push complete"
            callback(True, summary)

        args = ["git", "push"]
        if allow_conflicts:
            args.append("--allow-conflicts")
        if confirmed:
            args.extend(PUSH_CONFIRMED_ARGS)
        self.run_async(args, on_result)

    @staticmethod
    def _push_tag_args(name):
        # Quoted, because the name would otherwise be parsed as a pattern. jj
        # already quotes names that contain operators when it lists them.
        if not name.startswith('"'):
            name = json.dumps(name, ensure_ascii=False)
        return ["git", "push", "--tag", f"exact:{name}"]

    def preview_tag_push(self, name, callback):
        """Get the changes that pushing a tag would make to the remote.

        Callback receives (success, changes_or_error), where changes is a
        list of lines, empty if the remote is up to date.
        """

        def on_result(result):
            if result.success:
                callback(True, pending_push_changes(result.stderr))
            else:
                callback(False, result.stderr)

        self.run_async([*self._push_tag_args(name), "--dry-run"], on_result)

    def git_push_tag(self, name, callback, confirmed=False):
        """Push a tag, or its deletion, to the default remote (jj 0.44).

        Callback receives (success, error). A push that needs confirmation
        fails with an error for which is_push_unconfirmed() is true; retry
        it with confirmed.
        """

        def on_result(result):
            if not result.success or is_push_unconfirmed(result.stderr):
                callback(False, result.stderr)
            else:
                callback(True, "")

        args = self._push_tag_args(name)
        if confirmed:
            args.extend(PUSH_CONFIRMED_ARGS)
        self.run_async(args, on_result)

    def duplicate(self, callback, revision=None):
        """Duplicate a change in place (default: the current change)."""
        args = ["duplicate"]
        if revision:
            args.append(revision)
        self.run_async(args, _make_success_callback(callback))

    def revert(self, revision, callback):
        """Create a new change on top of @ undoing the given revision."""
        args = ["revert", "-r", revision, "--onto", "@"]
        self.run_async(args, _make_success_callback(callback))

    def parallelize(self, revisions, callback):
        """Make the given revisions siblings instead of a linear chain."""
        args = ["parallelize"] + list(revisions)
        self.run_async(args, _make_success_callback(callback))

    WORKSPACE_TEMPLATE = (
        'name ++ "|||" ++ '
        "target.change_id().short(8) ++ "
        'if(target.divergent(), "/" ++ target.change_offset()) ++ "|||" ++ '
        'if(root, root) ++ "|||" ++ '
        "if(target.description(), target.description().first_line(), "
        '"(no description)") ++ "\\n"'
    )

    def workspace_list(self, callback):
        """Get the list of workspaces with their targets and directories.

        Requires jj 0.40 or later.
        """
        current_path = os.path.realpath(self.repo_root)

        def on_result(result):
            if not result.success:
                callback([])
                return

            workspaces = []
            for line in result.stdout.strip().split("\n"):
                if not line:
                    continue
                parts = line.split(self.FIELD_SEP, 3)
                if len(parts) == 4:
                    name, change_id, path, description = parts
                    workspaces.append(
                        WorkspaceInfo(
                            name=name,
                            change_id=change_id,
                            description=description,
                            path=path,
                            is_current=os.path.realpath(path) == current_path,
                        )
                    )
            callback(workspaces)

        self.run_async(["workspace", "list", "-T", self.WORKSPACE_TEMPLATE], on_result)

    def workspace_add(self, path, callback, name=None):
        """Add a workspace at the given path.

        The new workspace's working-copy commit shares the current
        working-copy commit's parents. The revision is explicit because the
        default changed to the closest immutable ancestor in jj 0.48.
        """
        args = ["workspace", "add", path, "-r", "@-"]
        if name:
            args.extend(["--name", name])
        self.run_async(args, _make_success_callback(callback))

    def workspace_forget(self, names, callback):
        """Stop tracking one or more workspaces' working-copy commits."""
        args = ["workspace", "forget"] + list(names)
        self.run_async(args, _make_success_callback(callback))

    # Large build directories can take minutes to delete, and jj must not be
    # stopped halfway
    WORKSPACE_REMOVE_TIMEOUT = 1800

    def workspace_remove(self, name, callback):
        """Remove a workspace and delete its directory (jj 0.46 or later).

        jj first saves the working copy in a commit, without ignored files.
        """

        def on_result(result):
            if "unrecognized subcommand" in result.stderr:
                callback(False, "This requires jj 0.46 or later")
            else:
                callback(result.success, "" if result.success else result.stderr)

        self.run_async(
            ["workspace", "remove", name],
            on_result,
            timeout=self.WORKSPACE_REMOVE_TIMEOUT,
        )

    def workspace_rename(self, new_name, callback):
        """Rename the current workspace."""
        self.run_async(
            ["workspace", "rename", new_name], _make_success_callback(callback)
        )

    def workspace_update_stale(self, callback):
        """Update a stale working copy to the repo's current state."""
        self.run_async(["workspace", "update-stale"], _make_success_callback(callback))

    def run_in_revision(self, command, revision, callback, timeout=None):
        """Run a command in a private working copy of a revision.

        Uses jj run --ignore-changes so no commits are rewritten and the
        real working copy is untouched. The command is a list of
        arguments. Callback receives the raw JJResult, whose returncode
        reflects the command's outcome for the revision.
        """
        args = ["run", "--ignore-changes", "-r", revision, "--"] + list(command)
        self.run_async(args, callback, timeout=timeout)

    def rebase_stack_to_trunk(self, callback):
        """Rebase current stack onto trunk.

        Runs: jj rebase -d trunk() -s roots(trunk()..stack(@))
        Requires trunk() and stack() revset aliases to be configured.
        """
        args = ["rebase", "-d", "trunk()", "-s", "roots(trunk()..stack(@))"]
        self.run_async(args, _make_success_callback(callback))

    def _run_with_diff_editor(self, diff_content, jj_args, callback, reverse=False):
        """Run a jj command with a diff editor script.

        Creates a shell script that applies the given diff and uses it as the
        diff editor for jj commands like split and squash --interactive.

        jj's diff editor receives two directories: left (original) and right (changed).
        The script:
        1. Copies left to right (baseline - deselects all changes)
        2. Applies the selected diff using patch

        With reverse=True the selected diff is reverse-applied instead. This
        is used for restore --interactive, where jj presents left=current and
        right=restored: resetting right to left and reverse-applying the
        selection discards exactly the selected hunks.

        Args:
            diff_content: The diff to apply
            jj_args: Additional jj command arguments (e.g., ["split"] or
                     ["squash", "--interactive", "--from", "@", "--into", "@-"])
            callback: Called with (success, error_message)
            reverse: Reverse-apply the diff (patch -R)
        """
        task_generation = _generation

        # Create temp file for the diff
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".diff", delete=False
        ) as diff_file:
            diff_file.write(diff_content)
            diff_path = diff_file.name

        # Create a shell script that acts as the diff editor
        # jj calls: script <left_dir> <right_dir>
        script_content = f"""#!/bin/bash
LEFT="$1"
RIGHT="$2"
# Copy left to right (baseline - deselects all changes)
rm -rf "$RIGHT"/*
cp -r "$LEFT"/* "$RIGHT"/ 2>/dev/null || true
# Apply selected diff to right directory
# Use -p1 to strip the a/ b/ prefix from git diffs
patch {"-R " if reverse else ""}-d "$RIGHT" -p1 --no-backup-if-mismatch < {shlex.quote(diff_path)} 2>/dev/null
exit 0
"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".sh", delete=False
        ) as script_file:
            script_file.write(script_content)
            script_path = script_file.name

        os.chmod(script_path, 0o755)

        def cleanup_temp_files():
            for path in (diff_path, script_path):
                try:
                    os.unlink(path)
                except OSError:
                    pass

        def run_and_cleanup(result):
            cleanup_temp_files()
            callback(result.success, result.stderr if not result.success else "")

        def execute():
            try:
                cmd = [self.jj_path] + jj_args + ["--tool", script_path]
                process = subprocess.Popen(
                    cmd,
                    cwd=self.repo_root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    env={**os.environ, "NO_COLOR": "1"},
                    startupinfo=_get_startupinfo(),
                )
                stdout, stderr = process.communicate(timeout=30)
                result = JJResult(
                    success=process.returncode == 0,
                    stdout=stdout.decode("utf-8", errors="replace"),
                    stderr=stderr.decode("utf-8", errors="replace"),
                    returncode=process.returncode,
                )
                if task_generation == _generation:
                    sublime.set_timeout(lambda: run_and_cleanup(result), 0)
                else:
                    cleanup_temp_files()
            except subprocess.TimeoutExpired:
                process.kill()
                result = JJResult(
                    success=False,
                    stdout="",
                    stderr="Command timed out",
                    returncode=-1,
                )
                if task_generation == _generation:
                    sublime.set_timeout(lambda: run_and_cleanup(result), 0)
                else:
                    cleanup_temp_files()
            except Exception as e:
                result = JJResult(
                    success=False, stdout="", stderr=str(e), returncode=-1
                )
                if task_generation == _generation:
                    sublime.set_timeout(lambda: run_and_cleanup(result), 0)
                else:
                    cleanup_temp_files()

        _get_executor().submit(execute)

    def split_with_diff(self, diff_content, message, callback):
        """Split current change using diff content to select first part.

        The message describes the selected changes; the remaining changes
        keep the original description. It is always passed, because jj
        opens a text editor without it.
        """
        self._run_with_diff_editor(
            diff_content, ["split", f"--message={message}"], callback
        )

    def absorb_interactive(self, diff_content, callback, from_rev=None):
        """Absorb selected changes into ancestor commits.

        Only the hunks present in diff_content are considered for
        absorption. Requires jj 0.44 or later.
        """
        args = ["absorb", "--interactive"]
        if from_rev:
            args.extend(["--from", from_rev])
        self._run_with_diff_editor(diff_content, args, callback)

    def restore_paths(self, paths, callback):
        """Restore the given paths in the working copy from its parent(s).

        Discards working copy changes to those paths.
        """
        args = ["restore", "--"] + list(paths)
        self.run_async(args, _make_success_callback(callback))

    def restore_interactive(self, diff_content, callback):
        """Discard the changes in diff_content from the working copy.

        Uses jj restore --interactive; the hunks present in diff_content
        are restored to their parent state, everything else is kept.
        """
        self._run_with_diff_editor(
            diff_content, ["restore", "--interactive"], callback, reverse=True
        )

    def squash_interactive(
        self, diff_content, source, destination, callback, message=None
    ):
        """Squash selected changes from source into destination.

        Args:
            diff_content: The diff representing selected changes
            source: Source revision to squash from
            destination: Destination revision to squash into
            callback: Called with (success, error_message)
            message: Description of the destination. Without it, jj opens a
                text editor if the source becomes empty and both changes
                have a description
        """
        args = ["squash", "--interactive", "--from", source, "--into", destination]
        if message is not None:
            args.append(f"--message={message}")
        self._run_with_diff_editor(diff_content, args, callback)

    def _parse_change_info(self, line):
        """Parse a line of template output into ChangeInfo."""
        parts = line.split(self.FIELD_SEP)
        if len(parts) < 9:
            return None

        # Extract prefix/rest if available (fields 9 and 10)
        change_id_prefix = parts[9] if len(parts) > 9 else parts[0]
        change_id_rest = parts[10] if len(parts) > 10 else ""

        return ChangeInfo(
            change_id=parts[0],
            commit_id=parts[1],
            description=parts[2] or "(no description)",
            author=parts[3],
            timestamp=parts[4],
            is_empty=parts[5] == "true",
            is_immutable=parts[6] == "true",
            is_working_copy=parts[7] == "true",
            bookmarks=[b for b in parts[8].split(",") if b],
            change_id_prefix=change_id_prefix,
            change_id_rest=change_id_rest,
            has_conflict=len(parts) > 11 and parts[11] == "true",
            age=parts[12] if len(parts) > 12 else "",
        )

    def _parse_git_diff(self, diff_output, target_file=None):
        """Parse git-format diff output into hunks."""
        hunks = []
        current_file = None
        in_hunk = False
        current_hunk_lines = []
        hunk_header = None

        for line in diff_output.split("\n"):
            # New file in diff
            if line.startswith("diff --git"):
                # Save any previous hunk
                if hunk_header and (target_file is None or current_file == target_file):
                    hunk = self._create_hunk(hunk_header, current_hunk_lines)
                    if hunk:
                        hunks.append(hunk)
                current_hunk_lines = []
                hunk_header = None
                in_hunk = False

                # Extract file path (format: diff --git a/path b/path)
                parts = line.split(" ")
                if len(parts) >= 4:
                    current_file = parts[2][2:]  # Remove 'a/' prefix

            # Hunk header
            elif line.startswith("@@"):
                # Save any previous hunk
                if hunk_header and (target_file is None or current_file == target_file):
                    hunk = self._create_hunk(hunk_header, current_hunk_lines)
                    if hunk:
                        hunks.append(hunk)
                current_hunk_lines = []

                # Parse hunk header: @@ -old_start,old_count +new_start,new_count @@
                header_match = self._parse_hunk_header(line)
                if header_match:
                    hunk_header = header_match
                    in_hunk = True
                else:
                    hunk_header = None
                    in_hunk = False

            # Hunk content
            elif in_hunk and (
                line.startswith("+") or line.startswith("-") or line.startswith(" ")
            ):
                current_hunk_lines.append(line)

        # Don't forget the last hunk
        if hunk_header and (target_file is None or current_file == target_file):
            hunk = self._create_hunk(hunk_header, current_hunk_lines)
            if hunk:
                hunks.append(hunk)

        return hunks

    def _parse_hunk_header(self, line):
        """Parse @@ -old_start,old_count +new_start,new_count @@ format."""
        match = HUNK_HEADER_RE.match(line)
        if not match:
            return None

        old_start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) else 1
        new_start = int(match.group(3))
        new_count = int(match.group(4)) if match.group(4) else 1

        return (old_start, old_count, new_start, new_count)

    def _create_hunk(self, header, lines):
        """Create a DiffHunk from parsed header and lines."""
        old_start, old_count, new_start, new_count = header

        # Determine hunk type
        has_additions = any(line.startswith("+") for line in lines)
        has_deletions = any(line.startswith("-") for line in lines)

        if has_additions and has_deletions:
            hunk_type = "modified"
        elif has_additions:
            hunk_type = "added"
        elif has_deletions:
            hunk_type = "deleted"
        else:
            return None

        return DiffHunk(
            old_start=old_start,
            old_count=old_count,
            new_start=new_start,
            new_count=new_count,
            hunk_type=hunk_type,
            lines=lines,
        )


def shutdown_executor():
    """Shutdown the thread pool executor."""
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=False)
        _executor = None
