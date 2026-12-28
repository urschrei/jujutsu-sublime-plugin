"""Jujutsu - Jujutsu (jj) integration for Sublime Text.

This is the main entry point for the plugin, providing:
- Status bar with current change ID and description
- Quick commands via command palette
"""

import sublime

from .commands.conflict_commands import (  # noqa: F401
    JjConflictedFilesCommand,
    JjConflictsCommand,
)
from .commands.divergence_commands import JjConvergeCommand  # noqa: F401
from .commands.file_commands import (  # noqa: F401
    JjAnnotateFileCommand,
    JjEvologCommand,
    JjFileHistoryCommand,
    JjFileSearchCommand,
)
from .commands.help_commands import JjHelpCommand  # noqa: F401
from .commands.log_view_commands import (  # noqa: F401
    JjLogViewAbandonCommand,
    JjLogViewBookmarkCommand,
    JjLogViewCommand,
    JjLogViewDescribeCommand,
    JjLogViewEditCommand,
    JjLogViewHelpCommand,
    JjLogViewMoveDownCommand,
    JjLogViewMoveUpCommand,
    JjLogViewNewCommand,
    JjLogViewRefreshCommand,
    JjLogViewReplaceCommand,
    JjLogViewShowDiffCommand,
    JjLogViewSquashCommand,
)
from .commands.oplog_commands import JjOpLogCommand  # noqa: F401
from .commands.quick_commands import (  # noqa: F401
    JjAbandonCommand,
    JjAbsorbCommand,
    JjAbsorbInteractiveCommand,
    JjBookmarkDeleteCommand,
    JjBookmarkListCommand,
    JjBookmarkMoveCommand,
    JjBookmarkRenameCommand,
    JjBookmarkSetCommand,
    JjCommitCommand,
    JjDescribeCommand,
    JjDuplicateCommand,
    JjEditCommand,
    JjFixCommand,
    JjGitFetchCommand,
    JjGitPushChangeCommand,
    JjGitPushCommand,
    JjLogCommand,
    JjNewCommand,
    JjParallelizeCommand,
    JjPullRetrunkCommand,
    JjQuickSquashCommand,
    JjRebaseCommand,
    JjRefreshCommand,
    JjRevertCommand,
    JjSquashCommand,
    JjSquashInteractiveCommand,
    JjUndoCommand,
)
from .commands.restore_commands import (  # noqa: F401
    JjDiscardInteractiveCommand,
    JjRestoreFileCommand,
)
from .commands.revision_file_commands import (  # noqa: F401
    JjEditFileInRevisionCommand,
)
from .commands.run_command import JjRunCommand  # noqa: F401
from .commands.split_command import (  # noqa: F401
    JjSplitCancelCommand,
    JjSplitCollapseCommand,
    JjSplitCommand,
    JjSplitConfirmCommand,
    JjSplitDeselectAllCommand,
    JjSplitExpandCommand,
    JjSplitNavNextCommand,
    JjSplitNavPrevCommand,
    JjSplitSelectAllCommand,
    JjSplitToggleCommand,
)
from .commands.tag_commands import (  # noqa: F401
    JjGitPushTagCommand,
    JjTagDeleteCommand,
    JjTagListCommand,
    JjTagSetCommand,
)
from .commands.workspace_commands import (  # noqa: F401
    JjWorkspaceAddCommand,
    JjWorkspaceForgetCommand,
    JjWorkspaceListCommand,
    JjWorkspaceRemoveCommand,
    JjWorkspaceRenameCommand,
    JjWorkspaceUpdateStaleCommand,
)
from .core.jj_cli import init_executor, shutdown_executor
from .listeners.file_events import JjEventListener  # noqa: F401
from .listeners.log_view_events import (  # noqa: F401
    LogViewEventListener,
    LogViewInputHandler,
)
from .listeners.revision_file_events import RevisionFileListener  # noqa: F401
from .listeners.split_events import (  # noqa: F401
    SplitViewEventListener,
    SplitViewInputHandler,
)
from .views.revision_file import delete_old_files

# Plugin version
__version__ = "0.4.10"


def plugin_loaded():
    """Called when the plugin is loaded."""
    init_executor()
    delete_old_files()

    settings = sublime.load_settings("Jujutsu.sublime-settings")

    # Log startup
    if settings.get("debug", False):
        print(f"Jujutsu {__version__} loaded")


def plugin_unloaded():
    """Called when the plugin is unloaded."""
    # Shutdown the thread pool
    shutdown_executor()
