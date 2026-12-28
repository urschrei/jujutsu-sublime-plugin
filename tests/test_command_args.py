"""Tests for CLI argument building."""

from core.diff_selection import is_complete_selection
from core.jj_cli import (
    JJCli,
    JJResult,
    is_cross_workspace_refusal,
    is_push_unconfirmed,
    pending_push_changes,
)


class TestSquashFlexible:
    """Tests for squash_flexible argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_single_source_builds_from_flag(self):
        """Single source revision uses --from flag."""
        self.cli.squash_flexible(
            sources=["abc123"],
            destination="def456",
            use_dest_message=False,
            callback=lambda *args: None,
        )
        assert self.captured_args == [
            "squash",
            "--from",
            "abc123",
            "--into",
            "def456",
        ]

    def test_multiple_sources_builds_multiple_from_flags(self):
        """Multiple source revisions each get their own --from flag."""
        self.cli.squash_flexible(
            sources=["abc123", "xyz789"],
            destination="def456",
            use_dest_message=False,
            callback=lambda *args: None,
        )
        assert self.captured_args == [
            "squash",
            "--from",
            "abc123",
            "--from",
            "xyz789",
            "--into",
            "def456",
        ]

    def test_destination_builds_into_flag(self):
        """Destination revision uses --into flag."""
        self.cli.squash_flexible(
            sources=["abc123"],
            destination="target",
            use_dest_message=False,
            callback=lambda *args: None,
        )
        assert "--into" in self.captured_args
        into_index = self.captured_args.index("--into")
        assert self.captured_args[into_index + 1] == "target"

    def test_use_dest_message_adds_flag(self):
        """use_dest_message=True adds --use-destination-message flag."""
        self.cli.squash_flexible(
            sources=["abc123"],
            destination="def456",
            use_dest_message=True,
            callback=lambda *args: None,
        )
        assert "--use-destination-message" in self.captured_args


class TestRebaseFlexible:
    """Tests for rebase_flexible argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_revision_mode_uses_r_flag(self):
        """Source mode 'revision' uses -r flag."""
        self.cli.rebase_flexible(
            source_mode="revision",
            source_rev="abc123",
            dest_mode="onto",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-r" in self.captured_args
        r_index = self.captured_args.index("-r")
        assert self.captured_args[r_index + 1] == "abc123"

    def test_source_mode_uses_s_flag(self):
        """Source mode 'source' uses -s flag."""
        self.cli.rebase_flexible(
            source_mode="source",
            source_rev="abc123",
            dest_mode="onto",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-s" in self.captured_args
        s_index = self.captured_args.index("-s")
        assert self.captured_args[s_index + 1] == "abc123"

    def test_branch_mode_uses_b_flag(self):
        """Source mode 'branch' uses -b flag."""
        self.cli.rebase_flexible(
            source_mode="branch",
            source_rev="abc123",
            dest_mode="onto",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-b" in self.captured_args
        b_index = self.captured_args.index("-b")
        assert self.captured_args[b_index + 1] == "abc123"

    def test_onto_uses_d_flag(self):
        """Destination mode 'onto' uses -d flag."""
        self.cli.rebase_flexible(
            source_mode="revision",
            source_rev="abc123",
            dest_mode="onto",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-d" in self.captured_args
        d_index = self.captured_args.index("-d")
        assert self.captured_args[d_index + 1] == "def456"

    def test_after_uses_A_flag(self):
        """Destination mode 'after' uses -A flag."""
        self.cli.rebase_flexible(
            source_mode="revision",
            source_rev="abc123",
            dest_mode="after",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-A" in self.captured_args
        A_index = self.captured_args.index("-A")
        assert self.captured_args[A_index + 1] == "def456"

    def test_before_uses_B_flag(self):
        """Destination mode 'before' uses -B flag."""
        self.cli.rebase_flexible(
            source_mode="revision",
            source_rev="abc123",
            dest_mode="before",
            dest_rev="def456",
            callback=lambda *args: None,
        )
        assert "-B" in self.captured_args
        B_index = self.captured_args.index("-B")
        assert self.captured_args[B_index + 1] == "def456"

    def test_full_rebase_command_structure(self):
        """Verify full rebase command structure."""
        self.cli.rebase_flexible(
            source_mode="source",
            source_rev="feature",
            dest_mode="onto",
            dest_rev="main",
            callback=lambda *args: None,
        )
        assert self.captured_args == ["rebase", "-s", "feature", "-d", "main"]


class TestResolveList:
    """Tests for resolve_list argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_default_revision(self):
        """Without a revision, no -r flag is passed."""
        self.cli.resolve_list(callback=lambda *args: None)
        assert self.captured_args == ["resolve", "--list"]

    def test_explicit_revision(self):
        """An explicit revision is passed via -r."""
        self.cli.resolve_list(callback=lambda *args: None, revision="abc123")
        assert self.captured_args == ["resolve", "--list", "-r", "abc123"]


class TestGetStatusInfo:
    """Tests for the combined status query."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_revset_includes_changes_needing_attention(self):
        """The query covers @ and conflicted mutable changes."""
        self.cli.get_status_info(callback=lambda *args: None)
        assert self.captured_args[0] == "log"
        revset = self.captured_args[self.captured_args.index("-r") + 1]
        assert revset == "@ | (mutable() & (conflicts() | divergent()))"


class TestOpLog:
    """Tests for op log and op restore argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_op_log_args(self):
        """op log is queried without graph and with a limit."""
        self.cli.op_log(callback=lambda *args: None, limit=25)
        assert self.captured_args[:5] == ["op", "log", "--no-graph", "-n", "25"]
        assert "-T" in self.captured_args

    def test_op_restore_args(self):
        """op restore is passed the operation id."""
        self.cli.op_restore("abc123def456", callback=lambda *args: None)
        assert self.captured_args == ["op", "restore", "abc123def456"]


class TestAbsorbInteractive:
    """Tests for absorb_interactive argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured = None

        def capture_editor(diff_content, jj_args, callback):
            self.captured = (diff_content, jj_args)

        self.cli._run_with_diff_editor = capture_editor

    def test_default_source(self):
        """Without a source revision, only absorb --interactive is passed."""
        self.cli.absorb_interactive("some diff", callback=lambda *args: None)
        assert self.captured == ("some diff", ["absorb", "--interactive"])

    def test_explicit_source(self):
        """An explicit source revision is passed via --from."""
        self.cli.absorb_interactive(
            "some diff", callback=lambda *args: None, from_rev="abc123"
        )
        assert self.captured == (
            "some diff",
            ["absorb", "--interactive", "--from", "abc123"],
        )


class TestRestore:
    """Tests for restore argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None
        self.captured_editor = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        def capture_editor(diff_content, jj_args, callback, reverse=False):
            self.captured_editor = (diff_content, jj_args, reverse)

        self.cli.run_async = capture_run_async
        self.cli._run_with_diff_editor = capture_editor

    def test_restore_paths(self):
        """Paths are passed after a -- separator."""
        self.cli.restore_paths(["a.txt", "src/b.py"], callback=lambda *args: None)
        assert self.captured_args == ["restore", "--", "a.txt", "src/b.py"]

    def test_restore_interactive_reverse_applies(self):
        """Interactive restore reverse-applies the selected diff."""
        self.cli.restore_interactive("some diff", callback=lambda *args: None)
        assert self.captured_editor == (
            "some diff",
            ["restore", "--interactive"],
            True,
        )


class TestNewAndAbandonRevisions:
    """Tests for revision arguments on new and abandon."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_new_without_revision(self):
        """Default new creates a child of the working copy."""
        self.cli.new(callback=lambda *args: None)
        assert self.captured_args == ["new"]

    def test_new_with_revision_and_message(self):
        """New with a revision creates a child of that revision."""
        self.cli.new(callback=lambda *args: None, message="msg", revision="abc123")
        assert self.captured_args == ["new", "abc123", "-m", "msg"]

    def test_abandon_without_revision(self):
        """Default abandon targets the working copy."""
        self.cli.abandon(callback=lambda *args: None)
        assert self.captured_args == ["abandon"]

    def test_abandon_with_revision(self):
        """Abandon with a revision targets that revision."""
        self.cli.abandon(callback=lambda *args: None, revision="abc123")
        assert self.captured_args == ["abandon", "abc123"]


class TestGetLogGraph:
    """Tests for log graph argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_default_revset_omits_r_flag(self):
        """Without a revset, jj's configured default is used."""
        self.cli.get_log_graph(callback=lambda *args: None)
        assert self.captured_args[0] == "log"
        assert "-r" not in self.captured_args
        assert "-n" in self.captured_args

    def test_explicit_revset(self):
        """An explicit revset is passed via -r."""
        self.cli.get_log_graph(callback=lambda *args: None, revset="mutable()")
        assert "-r" in self.captured_args
        r_index = self.captured_args.index("-r")
        assert self.captured_args[r_index + 1] == "mutable()"


class TestGetDiffRawPaths:
    """Tests for path restriction on raw diffs."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_without_paths(self):
        """Without paths, no separator is appended."""
        self.cli.get_diff_raw(callback=lambda *args: None, revision="abc123")
        assert "--" not in self.captured_args
        assert self.captured_args[:3] == ["diff", "-r", "abc123"]

    def test_with_paths(self):
        """Paths are appended after a -- separator."""
        self.cli.get_diff_raw(
            callback=lambda *args: None, revision="abc123", paths=["a.txt"]
        )
        assert self.captured_args[-2:] == ["--", "a.txt"]


class TestFileCommands:
    """Tests for file history, annotate, and evolog argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_get_log_with_paths(self):
        """Log paths are appended after a -- separator."""
        self.cli.get_log(callback=lambda *args: None, paths=["src/a.py"])
        assert self.captured_args[-2:] == ["--", "src/a.py"]

    def test_get_log_without_paths(self):
        """Without paths, no separator is appended."""
        self.cli.get_log(callback=lambda *args: None)
        assert "--" not in self.captured_args

    def test_evolog_args(self):
        """Evolog is queried for a revision without graph output."""
        self.cli.get_evolog(callback=lambda *args: None, revision="abc123")
        assert self.captured_args[:3] == ["evolog", "-r", "abc123"]
        assert "--no-graph" in self.captured_args

    def test_annotate_args(self):
        """Annotate is passed the file path."""
        self.cli.annotate_file("src/a.py", callback=lambda *args: None)
        assert self.captured_args[:3] == ["file", "annotate", "src/a.py"]
        assert "-T" in self.captured_args


class TestOneLiners:
    """Tests for git push, duplicate, and revert argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_git_push_args(self):
        """Plain push takes no extra arguments."""
        self.cli.git_push(callback=lambda *args: None)
        assert self.captured_args == ["git", "push"]

    def test_duplicate_default(self):
        """Default duplicate targets the current change."""
        self.cli.duplicate(callback=lambda *args: None)
        assert self.captured_args == ["duplicate"]

    def test_duplicate_with_revision(self):
        """Duplicate with a revision targets that revision."""
        self.cli.duplicate(callback=lambda *args: None, revision="abc123")
        assert self.captured_args == ["duplicate", "abc123"]

    def test_revert_args(self):
        """Revert applies the reverse of a revision on top of @."""
        self.cli.revert("abc123", callback=lambda *args: None)
        assert self.captured_args == ["revert", "-r", "abc123", "--onto", "@"]


class TestTags:
    """Tests for tag argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_tag_list_args(self):
        """Tag list uses the shared ref template."""
        self.cli.tag_list(callback=lambda *args: None)
        assert self.captured_args[:2] == ["tag", "list"]
        assert "-T" in self.captured_args

    def test_tag_set_args(self):
        """Tag set allows moving existing tags."""
        self.cli.tag_set("v1.0.0", "abc123", callback=lambda *args: None)
        assert self.captured_args == [
            "tag",
            "set",
            "v1.0.0",
            "-r",
            "abc123",
            "--allow-move",
        ]

    def test_tag_delete_args(self):
        """Tag delete passes all names."""
        self.cli.tag_delete(["v1", "v2"], callback=lambda *args: None)
        assert self.captured_args == ["tag", "delete", "v1", "v2"]


class TestFix:
    """Tests for fix argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_fix_default(self):
        """Default fix uses jj's configured default revset."""
        self.cli.fix(callback=lambda *args: None)
        assert self.captured_args == ["fix"]

    def test_fix_with_source(self):
        """An explicit source is passed via -s."""
        self.cli.fix(callback=lambda *args: None, source="abc123")
        assert self.captured_args == ["fix", "-s", "abc123"]


class TestGitPushAllowConflicts:
    """Tests for the allow-conflicts push flag."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_default_push_omits_flag(self):
        """Default push does not allow conflicts."""
        self.cli.git_push(callback=lambda *args: None)
        assert self.captured_args == ["git", "push"]

    def test_allow_conflicts_flag(self):
        """The flag is appended when requested."""
        self.cli.git_push(callback=lambda *args: None, allow_conflicts=True)
        assert self.captured_args == ["git", "push", "--allow-conflicts"]


class TestParallelize:
    """Tests for parallelize argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_parallelize_args(self):
        """All selected revisions are passed positionally."""
        self.cli.parallelize(["abc123", "def456"], callback=lambda *args: None)
        assert self.captured_args == ["parallelize", "abc123", "def456"]


class TestRunInRevision:
    """Tests for run_in_revision argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None
        self.captured_timeout = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args
            self.captured_timeout = kwargs.get("timeout")

        self.cli.run_async = capture_run_async

    def test_run_ignores_changes(self):
        """The command never rewrites commits."""
        self.cli.run_in_revision(
            ["sh", "-c", "pytest"], "abc123", callback=lambda *args: None
        )
        assert self.captured_args == [
            "run",
            "--ignore-changes",
            "-r",
            "abc123",
            "--",
            "sh",
            "-c",
            "pytest",
        ]

    def test_timeout_is_forwarded(self):
        """A custom timeout reaches run_async."""
        self.cli.run_in_revision(
            ["sh", "-c", "pytest"],
            "abc123",
            callback=lambda *args: None,
            timeout=120,
        )
        assert self.captured_timeout == 120


class TestWorkspaces:
    """Tests for workspace argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_workspace_list_args(self):
        """Workspace list uses the workspace template."""
        self.cli.workspace_list(callback=lambda *args: None)
        assert self.captured_args[:2] == ["workspace", "list"]
        assert "-T" in self.captured_args

    def test_workspace_add_default_name(self):
        """Without a name, jj derives it from the directory basename."""
        self.cli.workspace_add("/tmp/ws", callback=lambda *args: None)
        assert self.captured_args == ["workspace", "add", "/tmp/ws", "-r", "@-"]

    def test_workspace_add_explicit_name(self):
        """An explicit name is passed via --name."""
        self.cli.workspace_add("/tmp/ws", callback=lambda *args: None, name="review")
        assert self.captured_args == [
            "workspace",
            "add",
            "/tmp/ws",
            "-r",
            "@-",
            "--name",
            "review",
        ]

    def test_workspace_forget_args(self):
        """All selected workspace names are passed."""
        self.cli.workspace_forget(["a", "b"], callback=lambda *args: None)
        assert self.captured_args == ["workspace", "forget", "a", "b"]

    def test_workspace_rename_args(self):
        """Rename passes the new name."""
        self.cli.workspace_rename("newname", callback=lambda *args: None)
        assert self.captured_args == ["workspace", "rename", "newname"]

    def test_workspace_update_stale_args(self):
        """Update stale takes no arguments."""
        self.cli.workspace_update_stale(callback=lambda *args: None)
        assert self.captured_args == ["workspace", "update-stale"]


class TestRebaseInsert:
    """Tests for insert-before/after rebase argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_insert_before(self):
        """Insert-before places the revision before the target."""
        self.cli.rebase_insert_before("abc123", "def456", callback=lambda *a: None)
        assert self.captured_args == [
            "rebase",
            "-r",
            "abc123",
            "--insert-before",
            "def456",
        ]

    def test_insert_after(self):
        """Insert-after places the revision after the target."""
        self.cli.rebase_insert_after("abc123", "def456", callback=lambda *a: None)
        assert self.captured_args == [
            "rebase",
            "-r",
            "abc123",
            "--insert-after",
            "def456",
        ]


class TestHoverDataQueries:
    """Tests for diff stat and description argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_diff_stat_args(self):
        """Diff stat targets the given revision."""
        self.cli.get_diff_stat(callback=lambda *args: None, revision="abc123")
        assert self.captured_args == ["diff", "-r", "abc123", "--stat"]

    def test_description_args(self):
        """Description is fetched without graph decoration."""
        self.cli.get_description(callback=lambda *args: None, revision="abc123")
        assert self.captured_args == [
            "log",
            "-r",
            "abc123",
            "--no-graph",
            "-T",
            "description",
        ]


class TestUndo:
    """Tests for undo argument building and refusal detection."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None

        def capture_run_async(args, callback, **kwargs):
            self.captured_args = args

        self.cli.run_async = capture_run_async

    def test_default_undo(self):
        """Undo does not cross workspaces by default."""
        self.cli.undo(callback=lambda *args: None)
        assert self.captured_args == ["undo"]

    def test_allow_cross_workspace(self):
        """The flag is appended when requested."""
        self.cli.undo(callback=lambda *args: None, allow_cross_workspace=True)
        assert self.captured_args == ["undo", "--allow-cross-workspace"]

    def test_refusal_is_detected(self):
        """The jj 0.48 refusal message is recognised."""
        error = (
            "Error: Refusing to undo operation 067d4f666d46 because it was "
            "performed in workspace ws2\n"
            "Hint: Use `--allow-cross-workspace` to undo it anyway"
        )
        assert is_cross_workspace_refusal(error)

    def test_other_errors_are_not_refusals(self):
        """Unrelated undo failures are not offered a retry."""
        assert not is_cross_workspace_refusal("Error: Cannot undo root operation")


class TestPushConfirmation:
    """Tests for pushes stopped by git.confirm-before-push."""

    # jj 0.48 output when no terminal is available; the exit code is 0
    UNCONFIRMED = (
        "Changes to push to origin:\n"
        "  Move forward bookmark main from 4555b8532f9d to 9bfe15f0c1aa\n"
        "Continue? (yN): n\n"
        "Aborting; nothing was changed.\n"
    )

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None
        self.stderr = self.UNCONFIRMED

        def fake_run_async(args, callback, **kwargs):
            self.captured_args = args
            callback(JJResult(True, "", self.stderr, 0))

        self.cli.run_async = fake_run_async

    def test_unconfirmed_push_is_not_a_success(self):
        """A push that jj aborted is reported as unconfirmed."""
        results = []
        self.cli.git_push(lambda *args: results.append(args))
        success, message = results[0]
        assert not success
        assert is_push_unconfirmed(message)

    def test_unconfirmed_change_push_is_not_a_success(self):
        """The same applies when pushing a change by bookmark."""
        results = []
        self.cli.git_push_change("abc123", lambda *args: results.append(args))
        success, error, bookmark_name, pr_url = results[0]
        assert not success
        assert is_push_unconfirmed(error)
        assert bookmark_name is None
        assert pr_url is None

    def test_completed_push_is_a_success(self):
        """A push without the abort message still succeeds."""
        self.stderr = "Changes to push to origin:\n  Add bookmark main to 9bfe\n"
        results = []
        self.cli.git_push(lambda *args: results.append(args))
        assert results == [(True, "Changes to push to origin:")]

    def test_confirmed_overrides_the_setting(self):
        """A confirmed push disables jj's own prompt."""
        override = ["--config", "git.confirm-before-push=never"]
        self.cli.git_push(lambda *args: None, allow_conflicts=True, confirmed=True)
        assert self.captured_args == ["git", "push", "--allow-conflicts"] + override
        self.cli.git_push_change("abc123", lambda *args: None, confirmed=True)
        assert self.captured_args == ["git", "push", "-c", "abc123"] + override

    def test_pending_changes_exclude_the_prompt(self):
        """Only the description of the changes is shown to the user."""
        assert pending_push_changes("Fetching config\n" + self.UNCONFIRMED) == [
            "Changes to push to origin:",
            "Move forward bookmark main from 4555b8532f9d to 9bfe15f0c1aa",
        ]


class TestSplit:
    """Tests for split_with_diff argument building."""

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured = None

        def capture_editor(diff_content, jj_args, callback):
            self.captured = (diff_content, jj_args)

        self.cli._run_with_diff_editor = capture_editor

    def test_message_is_passed(self):
        """The message is one argument, so a leading dash is accepted."""
        self.cli.split_with_diff("some diff", "- a list", lambda *args: None)
        assert self.captured == ("some diff", ["split", "--message=- a list"])

    def test_empty_message_is_passed(self):
        """An empty message is still passed, so no text editor opens."""
        self.cli.split_with_diff("some diff", "", lambda *args: None)
        assert self.captured == ("some diff", ["split", "--message="])


class TestSquashDescriptions:
    """Tests for squashing without opening a text editor."""

    DIFF = (
        "diff --git a/f.txt b/f.txt\n"
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1,2 +1,3 @@\n"
        "-old\n"
        "+new\n"
        "+extra\n"
        " same\n"
    )

    def setup_method(self):
        """Set up test fixtures."""
        self.cli = JJCli("/tmp/fake-repo")
        self.captured_args = None
        self.result = JJResult(True, "", "", 0)

        def fake_run_async(args, callback, **kwargs):
            self.captured_args = args
            callback(self.result)

        self.cli.run_async = fake_run_async

        def capture_editor(diff_content, jj_args, callback):
            self.captured_args = jj_args

        self.cli._run_with_diff_editor = capture_editor

    def test_quick_squash_flags(self):
        """The parent's description is kept only on request."""
        self.cli.squash(lambda *args: None)
        assert self.captured_args == ["squash"]
        self.cli.squash(lambda *args: None, use_dest_message=True)
        assert self.captured_args == ["squash", "--use-destination-message"]

    def test_squash_message(self):
        """A combined message is one argument."""
        self.cli.squash_flexible(["a"], "b", False, lambda *args: None, message="- m")
        assert self.captured_args[-1] == "--message=- m"

    def test_interactive_squash_message(self):
        """An interactive squash passes a message only if there is one."""
        self.cli.squash_interactive("diff", "@", "b", lambda *args: None)
        assert self.captured_args[-2:] == ["--into", "b"]
        self.cli.squash_interactive("diff", "@", "b", lambda *args: None, message="m")
        assert self.captured_args[-1] == "--message=m"

    def test_descriptions_skip_empty_ones(self):
        """Multi-line descriptions are decoded and empty ones left out."""
        self.result = JJResult(True, '"one\\n\\nbody\\n"\n""\n"two\\n"\n', "", 0)
        results = []
        self.cli.get_descriptions(lambda *args: results.append(args), ["a", "b"])
        assert results == [(True, ["one\n\nbody", "two"])]
        assert self.captured_args[2] == "a | b"

    def test_descriptions_report_errors(self):
        """A failed query is reported."""
        self.result = JJResult(False, "", "Error: no such revision", 1)
        results = []
        self.cli.get_descriptions(lambda *args: results.append(args), ["a"])
        assert results == [(False, "Error: no such revision")]

    def test_complete_selection(self):
        """Only a selection of all changed lines empties the source."""
        partial = self.DIFF.replace("+extra\n", "")
        assert is_complete_selection(self.DIFF, self.DIFF)
        assert not is_complete_selection(self.DIFF, partial)
