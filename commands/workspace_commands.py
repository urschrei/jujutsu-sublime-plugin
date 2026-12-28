"""Workspace management commands."""

import html
import os

import sublime

from ..views.diff_view import show_diff_view
from .base import JjWindowCommand
from .helpers import (
    KIND_ACTION,
    KIND_WORKING_COPY,
    confirm_action,
    refresh_all_views,
)


def open_workspace_window(path):
    """Focus the window that has the directory open, or open a new one."""
    real_path = os.path.realpath(path)
    for window in sublime.windows():
        if real_path in (os.path.realpath(folder) for folder in window.folders()):
            window.bring_to_front()
            return

    sublime.run_command("new_window")
    sublime.active_window().set_project_data({"folders": [{"path": path}]})


def build_workspace_quick_panel_item(workspace):
    """Build a QuickPanelItem for a workspace."""
    annotation = ""
    if workspace.is_current:
        annotation = "current"
    elif not os.path.isdir(workspace.path):
        annotation = "directory not found"

    return sublime.QuickPanelItem(
        trigger=f"{workspace.name}@",
        details=[
            html.escape(f"{workspace.change_id}: {workspace.description}"),
            html.escape(workspace.path),
        ],
        annotation=annotation,
        kind=KIND_WORKING_COPY,
    )


class JjWorkspaceListCommand(JjWindowCommand):
    """List workspaces; open the selected one or show its diff."""

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        self.cli = cli

        def on_workspaces(workspaces):
            if not workspaces:
                self.show_error("Could not list workspaces")
                return

            self.window.show_quick_panel(
                [build_workspace_quick_panel_item(ws) for ws in workspaces],
                lambda idx: self._select_action(workspaces[idx]) if idx >= 0 else None,
                placeholder="Workspaces",
            )

        cli.workspace_list(on_workspaces)

    def _select_action(self, workspace):
        """Offer to open the workspace, unless it is open or missing."""
        if workspace.is_current or not os.path.isdir(workspace.path):
            self._show_diff(workspace)
            return

        items = [
            sublime.QuickPanelItem(
                trigger="Open in its own window",
                details=html.escape(workspace.path),
                kind=KIND_ACTION,
            ),
            sublime.QuickPanelItem(
                trigger="Show working-copy diff",
                details=html.escape(f"{workspace.change_id}: {workspace.description}"),
                kind=KIND_ACTION,
            ),
        ]

        def on_select(idx):
            if idx == 0:
                open_workspace_window(workspace.path)
            elif idx == 1:
                self._show_diff(workspace)

        self.window.show_quick_panel(
            items, on_select, placeholder=f"Workspace {workspace.name}"
        )

    def _show_diff(self, workspace):
        def on_diff(success, text_or_error):
            if not success:
                self.show_error(f"Failed to get diff: {text_or_error}")
                return
            content = text_or_error.strip() or "(no changes in this working copy)"
            show_diff_view(self.window, f"JJ Diff: {workspace.name}@", content + "\n")

        self.cli.get_diff_raw(on_diff, revision=workspace.change_id)


class JjWorkspaceAddCommand(JjWindowCommand):
    """Add a workspace and open it in a new Sublime window."""

    def run(self):
        cli = self.get_cli()
        repo_root = self.get_repo_root()
        if cli is None or repo_root is None:
            return

        self.cli = cli
        self.repo_root = repo_root

        default_path = os.path.join(
            os.path.dirname(repo_root), os.path.basename(repo_root) + "-ws"
        )
        self.window.show_input_panel(
            "New workspace directory:", default_path, self._on_path, None, None
        )

    def _on_path(self, path):
        path = os.path.expanduser(path.strip())
        if not path:
            return
        if not os.path.isabs(path):
            path = os.path.join(os.path.dirname(self.repo_root), path)

        if os.path.exists(path) and os.listdir(path):
            self.show_error(f"Directory already exists and is not empty: {path}")
            return

        def on_result(success, error):
            if not success:
                self.show_error(f"Failed to add workspace: {error}")
                return

            self.show_status(f"Workspace created at {path}")
            refresh_all_views(self.window)
            open_workspace_window(path)

        # The workspace name defaults to the directory basename
        self.cli.workspace_add(path, on_result)


class JjWorkspaceForgetCommand(JjWindowCommand):
    """Stop tracking one or more workspaces (multi-select)."""

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        self.cli = cli
        self.selected_workspaces = set()
        self._load_workspaces()

    def _load_workspaces(self):
        def on_workspaces(workspaces):
            if not workspaces:
                self.show_error("Could not list workspaces")
                return
            if len(workspaces) == 1:
                self.show_status("Only one workspace exists")
                return

            self.workspaces = workspaces
            self._show_picker()

        self.cli.workspace_list(on_workspaces)

    def _show_picker(self, restore_index=0):
        items = []

        has_confirm = bool(self.selected_workspaces)
        if has_confirm:
            items.append(
                sublime.QuickPanelItem(
                    trigger=f"Forget {len(self.selected_workspaces)} workspace(s)",
                    details="Stop tracking their working-copy commits",
                    kind=KIND_ACTION,
                )
            )

        for ws in self.workspaces:
            is_selected = ws.name in self.selected_workspaces
            details = f"{ws.change_id}: {ws.description}"
            if is_selected:
                details = f"<b>{details}</b>"
            items.append(
                sublime.QuickPanelItem(
                    trigger=f"{ws.name}@",
                    details=details,
                    annotation="selected" if is_selected else "",
                    kind=KIND_WORKING_COPY,
                )
            )

        def on_select(idx):
            if idx < 0:
                return

            offset = 1 if has_confirm else 0

            if has_confirm and idx == 0:
                self._forget_selected()
                return

            ws = self.workspaces[idx - offset]
            if ws.name in self.selected_workspaces:
                self.selected_workspaces.remove(ws.name)
            else:
                self.selected_workspaces.add(ws.name)

            self._show_picker(restore_index=idx)

        self.window.show_quick_panel(
            items,
            on_select,
            selected_index=restore_index,
            placeholder="Toggle workspaces to forget, then confirm",
        )

    def _forget_selected(self):
        names = sorted(self.selected_workspaces)

        def on_result(success, error):
            if success:
                self.show_status(f"Forgot {len(names)} workspace(s)")
                refresh_all_views(self.window)
            else:
                self.show_error(f"Failed to forget workspaces: {error}")

        self.cli.workspace_forget(names, on_result)


class JjWorkspaceRemoveCommand(JjWindowCommand):
    """Remove a workspace and delete its directory (with confirmation)."""

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        self.cli = cli

        def on_workspaces(workspaces):
            removable = [ws for ws in workspaces if ws.is_removable]
            if not removable:
                self.show_status("No other workspaces to remove")
                return

            self.window.show_quick_panel(
                [build_workspace_quick_panel_item(ws) for ws in removable],
                lambda idx: self._confirm(removable[idx]) if idx >= 0 else None,
                placeholder="Select workspace to remove",
            )

        cli.workspace_list(on_workspaces)

    def _confirm(self, workspace):
        confirm_action(
            self.window,
            trigger=f"Delete {workspace.path}",
            details=[
                "The working copy is saved in a commit first",
                "Ignored files, such as build output, are lost",
            ],
            placeholder=f"Remove workspace {workspace.name} and its directory?",
            on_confirm=lambda: self._remove(workspace),
            on_cancel=lambda: self.show_status("Remove cancelled"),
            irreversible=True,
        )

    def _remove(self, workspace):
        self.show_status(f"Removing workspace {workspace.name}...")

        def on_result(success, error):
            if success:
                self.show_status(f"Removed workspace {workspace.name}")
                refresh_all_views(self.window)
            else:
                self.show_error(f"Failed to remove workspace: {error}")

        self.cli.workspace_remove(workspace.name, on_result)


class JjWorkspaceRenameCommand(JjWindowCommand):
    """Rename the current workspace."""

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        self.cli = cli

        def on_done(name):
            name = name.strip()
            if not name:
                self.show_status("Rename cancelled (empty name)")
                return

            def on_result(success, error):
                if success:
                    self.show_status(f"Workspace renamed to {name}")
                else:
                    self.show_error(f"Failed to rename workspace: {error}")

            self.cli.workspace_rename(name, on_result)

        self.window.show_input_panel(
            "New name for current workspace:", "", on_done, None, None
        )


class JjWorkspaceUpdateStaleCommand(JjWindowCommand):
    """Update a stale working copy to the repo's current state.

    Needed after another workspace (or process) has rewritten this
    workspace's working-copy commit.
    """

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        def on_result(success, error):
            if success:
                self.show_status("Working copy updated")
                refresh_all_views(self.window)
            else:
                self.show_error(f"Failed to update: {error}")

        cli.workspace_update_stale(on_result)
