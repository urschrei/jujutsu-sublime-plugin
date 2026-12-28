"""Command for resolving divergent changes."""

import sublime

from ..core.formatting import base_change_id
from ..views.diff_view import show_diff_view
from .base import JjWindowCommand
from .helpers import (
    DEFAULT_LOG_LIMIT,
    KIND_ACTION,
    build_change_quick_panel_item,
    refresh_all_views,
)

DIVERGENT_REVSET = "mutable() & divergent()"


class JjConvergeCommand(JjWindowCommand):
    """Replace the versions of a divergent change with one commit.

    jj converge combines the versions (jj 0.45 or later). If it cannot,
    the user selects a version to keep.
    """

    def run(self):
        cli = self.get_cli()
        if cli is None:
            return

        self.cli = cli
        self._select_change("No divergent changes")

    def _select_change(self, empty_message):
        """Select one of the divergent changes, if there are several."""

        def on_log(changes):
            # Ancestors first: resolving one can resolve its descendants
            newest_versions = {}
            for change in reversed(changes):
                newest_versions[base_change_id(change.change_id)] = change
            ids = list(newest_versions)

            if not ids:
                self.show_status(empty_message)
                return
            if len(ids) == 1:
                self._load_versions(ids[0])
                return

            items = []
            for change_id, change in newest_versions.items():
                item = build_change_quick_panel_item(change)
                item.trigger = change_id
                items.append(item)

            self.window.show_quick_panel(
                items,
                lambda idx: self._load_versions(ids[idx]) if idx >= 0 else None,
                placeholder="Select divergent change to resolve",
            )

        self.cli.get_log(on_log, revset=DIVERGENT_REVSET, limit=DEFAULT_LOG_LIMIT)

    def _load_versions(self, change_id):
        self.cli.get_log(
            lambda versions: self._show_versions(change_id, versions),
            revset=f"change_id({change_id})",
        )

    def _show_versions(self, change_id, versions, reason=None):
        """Offer to combine or compare the versions, or to keep one.

        The reason explains why jj could not combine them.
        """
        if len(versions) < 2:
            self.show_status(f"{change_id} is not divergent")
            return

        immutable = [v for v in versions if v.is_immutable]
        items = []
        actions = []

        if reason is None and not immutable:
            items.append(
                sublime.QuickPanelItem(
                    trigger="Combine the versions",
                    details="Let jj merge them into one commit",
                    kind=KIND_ACTION,
                )
            )
            actions.append(lambda: self._combine(change_id, versions))

        # An immutable version cannot be abandoned, so it must be the one kept
        for version in immutable or versions:
            item = build_change_quick_panel_item(version, [version.timestamp])
            item.trigger = f"Keep {version.change_id}"
            items.append(item)
            actions.append(lambda kept=version: self._keep(change_id, kept, versions))

        if len(versions) == 2:
            items.append(
                sublime.QuickPanelItem(
                    trigger="Compare the versions",
                    details=f"Show what changes from {versions[1].change_id} "
                    f"to {versions[0].change_id}",
                    kind=KIND_ACTION,
                )
            )
            actions.append(lambda: self._compare(versions[1], versions[0]))

        self.window.show_quick_panel(
            items,
            lambda idx: actions[idx]() if idx >= 0 else None,
            placeholder=reason or f"{change_id} has {len(versions)} versions",
        )

    def _combine(self, change_id, versions):
        def on_result(success, reason):
            if success:
                self._on_resolved(f"Combined the versions of {change_id}")
            else:
                self._show_versions(change_id, versions, reason=reason)

        self.cli.converge(change_id, on_result)

    def _keep(self, change_id, kept, versions):
        def on_result(success, error):
            if success:
                self._on_resolved(f"Kept one version of {change_id}")
            else:
                refresh_all_views(self.window)
                self.show_error(
                    f"Failed to keep {kept.change_id}: {error}\n"
                    'Use "JJ: Operation Log (Restore)..." to revert partial changes.'
                )

        discarded = [v for v in versions if v.commit_id != kept.commit_id]
        self.cli.keep_version(kept, discarded, on_result)

    def _compare(self, old, new):
        def on_diff(success, text_or_error):
            if not success:
                self.show_error(f"Failed to compare: {text_or_error}")
                return
            content = text_or_error.strip() or "(the versions have the same changes)"
            show_diff_view(
                self.window,
                f"JJ Diff: {old.change_id} to {new.change_id}",
                content + "\n",
            )

        self.cli.interdiff(old.commit_id, new.commit_id, on_diff)

    def _on_resolved(self, message):
        """Report the result, then offer any remaining divergent changes."""
        self.show_status(message)
        refresh_all_views(self.window)
        self._select_change(message)
