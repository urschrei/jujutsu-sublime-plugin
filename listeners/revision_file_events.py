"""Event listener for tabs that edit a file in a revision."""

import sublime_plugin

from ..commands.revision_file_commands import save_revision_file


class RevisionFileListener(sublime_plugin.EventListener):
    """Write revision tabs to their change when they are saved."""

    def on_post_save(self, view):
        save_revision_file(view)
