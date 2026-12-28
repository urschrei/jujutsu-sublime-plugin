"""Command for editing a file in a revision other than the working copy."""

import os

import sublime

from ..core.repo import get_repo_manager
from ..views.revision_file import (
    copy_for_saving,
    get_revision_file,
    open_revision_file,
    read_base,
    replace_content,
    show_revision_status,
    write_base,
)
from .base import JjWindowCommand
from .file_commands import get_active_relpath
from .helpers import (
    DEFAULT_LOG_LIMIT,
    KIND_ACTION,
    build_change_quick_panel_item,
    refresh_all_views,
)

KIND_FILE = (sublime.KIND_ID_NAVIGATION, "F", "File")


class JjEditFileInRevisionCommand(JjWindowCommand):
    """Edit a file in a mutable change without checking the change out.

    The file opens in a tab, and each save writes it to the change.
    """

    def run(self):
        cli = self.get_cli()
        repo_root = self.get_repo_root()
        if cli is None or repo_root is None:
            return

        self.cli = cli
        self.repo_root = repo_root
        self.active_path = get_active_relpath(self.window, repo_root)

        def on_supported(supported):
            if supported:
                cli.get_log(
                    self._select_change, revset="mutable()", limit=DEFAULT_LOG_LIMIT
                )
            else:
                self.show_error("Editing a file in a revision requires jj 0.46")

        cli.supports_command(["file", "edit"], on_supported)

    def _select_change(self, changes):
        if not changes:
            self.show_status("No mutable changes")
            return

        self.window.show_quick_panel(
            [build_change_quick_panel_item(change) for change in changes],
            lambda idx: self._load_files(changes[idx]) if idx >= 0 else None,
            placeholder="Select change to edit a file in",
        )

    def _load_files(self, change):
        def on_files(success, files_or_error, changed):
            if success:
                self._select_file(change, files_or_error, changed)
            else:
                self.show_error(f"Failed to list files: {files_or_error}")

        self.cli.list_files(change.change_id, on_files)

    def _select_file(self, change, files, changed):
        """List the active file, then the files the change modifies."""
        changed = set(changed)
        files = sorted(
            files,
            key=lambda path: (path != self.active_path, path not in changed, path),
        )
        items = [
            sublime.QuickPanelItem(
                trigger=path,
                annotation="modified in this change" if path in changed else "",
                kind=KIND_FILE,
            )
            for path in files
        ]
        self.window.show_quick_panel(
            items,
            lambda idx: self._open(change, files[idx]) if idx >= 0 else None,
            placeholder=f"Select file to edit in {change.change_id}",
        )

    def _open(self, change, path):
        if change.is_working_copy:
            self.window.open_file(os.path.join(self.repo_root, path))
            return

        def on_content(success, content_or_error):
            if success:
                open_revision_file(
                    self.window,
                    self.repo_root,
                    change.change_id,
                    path,
                    content_or_error,
                )
            else:
                self.show_error(f"Failed to read {path}: {content_or_error}")

        self.cli.read_file(change.change_id, path, on_content)


# Ids of views being saved; the value is whether to save again afterwards
_saving = {}


def save_revision_file(view, overwrite=False):
    """Write the saved content of a revision tab to its change."""
    info = get_revision_file(view)
    if info is None:
        return
    if view.id() in _saving:
        _saving[view.id()] = True
        return

    source = copy_for_saving(view)
    base = None if overwrite else read_base(view)
    cli = get_repo_manager().get_cli_for_root(info["repo_root"])

    def on_result(result):
        save_again = _saving.pop(view.id())
        if result.status == "saved":
            write_base(view, result.content)
        show_revision_status(view, saved=result.status == "saved")

        if result.status == "saved":
            message = f"jj: saved {info['path']} to {info['change_id']}"
            if result.message:
                message += f"; {result.message}"
            sublime.status_message(message)
            if view.window():
                refresh_all_views(view.window())
            if save_again:
                save_revision_file(view)
        elif result.status == "changed":
            _resolve_concurrent_change(view, info, result.content)
        else:
            sublime.error_message(
                f"Jujutsu: {info['path']} was not saved to {info['change_id']}.\n\n"
                f"{result.message}\n\nYour edits are in {view.file_name()}"
            )

    _saving[view.id()] = False
    cli.write_file(info["change_id"], info["path"], source, base, on_result)


def _resolve_concurrent_change(view, info, content):
    """Ask what to do if the file was changed since it was last read."""
    window = view.window()
    if window is None:
        return

    items = [
        sublime.QuickPanelItem(
            trigger="Keep editing",
            details="Do not save to the change yet",
            kind=KIND_ACTION,
        ),
        sublime.QuickPanelItem(
            trigger="Overwrite",
            details="Save this version to the change",
            kind=KIND_ACTION,
        ),
        sublime.QuickPanelItem(
            trigger="Reload",
            details="Discard the edits in this tab and load the change's version",
            kind=KIND_ACTION,
        ),
    ]

    def on_select(idx):
        if idx == 1:
            save_revision_file(view, overwrite=True)
        elif idx == 2:
            replace_content(view, content)
            show_revision_status(view)

    window.show_quick_panel(
        items,
        on_select,
        placeholder=f"{info['path']} was changed in {info['change_id']} outside this tab",
    )
