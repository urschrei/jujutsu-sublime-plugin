"""Command for reading jj's documentation."""

import html
import os

import sublime

from ..core.help import (
    JJ_COMMANDS,
    build_palette_help,
    parse_command_docs,
    parse_descriptions,
    parse_guides,
    summarise,
)
from ..core.jj_cli import JJCli
from ..views.diff_view import show_scratch_view
from .base import JjWindowCommand

MARKDOWN_SYNTAX = "Packages/Markdown/Markdown.sublime-syntax"

KIND_PALETTE = (sublime.KIND_ID_FUNCTION, "P", "Palette Command")
KIND_COMMAND = (sublime.KIND_ID_KEYWORD, "J", "jj Command")
KIND_GUIDE = (sublime.KIND_ID_MARKUP, "G", "Guide")


def load_package_file(name):
    """Return the text of a file in this package."""
    package = __name__.split(".")[0]
    return sublime.load_resource(f"Packages/{package}/{name}")


class HelpEntry:
    """An item in the list of help topics."""

    def __init__(self, title, summary, kind, text=None, guide=None, annotation=""):
        self.title = title
        self.summary = summary
        self.kind = kind
        self.text = text  # None until loaded, for a guide
        self.guide = guide
        self.annotation = annotation

    def build_quick_panel_item(self):
        return sublime.QuickPanelItem(
            trigger=self.title,
            details=html.escape(self.summary, quote=False),
            annotation=self.annotation,
            kind=self.kind,
        )


class HelpPreview:
    """An output panel that shows the highlighted entry of the list.

    The panel is opened before the list, because a panel that opens later
    could take the focus and close the list.
    """

    NAME = "jj_help"

    def __init__(self, window):
        self.window = window
        self.previous_panel = window.active_panel()
        self.panel = window.create_output_panel(self.NAME)
        self.panel.assign_syntax(MARKDOWN_SYNTAX)
        self.panel.settings().update(
            {"word_wrap": True, "gutter": False, "scroll_past_end": False}
        )
        window.run_command("show_panel", {"panel": f"output.{self.NAME}"})

    def show(self, text):
        self.panel.run_command("jj_log_view_replace", {"content": text})
        self.panel.sel().clear()
        self.panel.set_viewport_position((0, 0), False)

    def close(self):
        """Close the panel, and reopen the one that it replaced."""
        if self.window.active_panel() == f"output.{self.NAME}":
            if self.previous_panel:
                self.window.run_command("show_panel", {"panel": self.previous_panel})
            else:
                self.window.run_command("hide_panel")
        self.window.destroy_output_panel(self.NAME)


class JjHelpCommand(JjWindowCommand):
    """Show the documentation of a command or a guide."""

    def is_enabled(self):
        """The documentation does not depend on a repository."""
        return True

    def run(self):
        self.cli = self.get_cli() or JJCli(os.path.expanduser("~"))

        def on_docs(success, docs_or_error):
            if success:
                self._select_entry(self._build_entries(docs_or_error))
            else:
                self.show_error(f"Failed to get the documentation: {docs_or_error}")

        self.cli.get_command_docs(on_docs)

    def _build_entries(self, markdown):
        """List our commands, then all jj commands, then the guides."""
        docs = parse_command_docs(markdown)
        descriptions = parse_descriptions(load_package_file("README.md"))
        palette = sublime.decode_value(load_package_file("Default.sublime-commands"))
        entries = []

        for item in palette:
            command, caption = item["command"], item["caption"]
            if command not in JJ_COMMANDS:
                continue
            description = descriptions.get(caption, "")
            entries.append(
                HelpEntry(
                    caption,
                    description,
                    KIND_PALETTE,
                    text=build_palette_help(command, caption, description, docs),
                    annotation=", ".join(f"jj {name}" for name in JJ_COMMANDS[command]),
                )
            )

        for name, section in docs.items():
            title = f"jj {name}".strip()
            entries.append(
                HelpEntry(title, summarise(section), KIND_COMMAND, text=section + "\n")
            )

        for name, summary in parse_guides(docs).items():
            entries.append(HelpEntry(f"Guide: {name}", summary, KIND_GUIDE, guide=name))

        return entries

    def _select_entry(self, entries):
        preview = HelpPreview(self.window)
        highlighted = None

        def show_preview(entry):
            # A guide can arrive after another entry is highlighted
            if entry is highlighted:
                preview.show(entry.text)

        def on_highlight(idx):
            nonlocal highlighted
            highlighted = entries[idx] if idx >= 0 else None
            if highlighted:
                self._load(highlighted, show_preview, report_errors=False)

        def on_select(idx):
            nonlocal highlighted
            highlighted = None
            preview.close()
            if idx >= 0:
                self._load(entries[idx], self._open)

        # Fill the panel in case the initial highlight is not reported
        on_highlight(0 if entries else -1)
        self.window.show_quick_panel(
            [entry.build_quick_panel_item() for entry in entries],
            on_select,
            on_highlight=on_highlight,
            placeholder="Show help for a command or a guide",
        )

    def _load(self, entry, callback, report_errors=True):
        """Call back with the entry once its text is available."""
        if entry.text is not None:
            callback(entry)
            return

        def on_guide(success, text_or_error):
            if success:
                entry.text = text_or_error
                callback(entry)
            elif report_errors:
                self.show_error(f"Failed to get the guide: {text_or_error}")

        self.cli.get_guide(entry.guide, on_guide)

    def _open(self, entry):
        title = (
            entry.title[len("JJ: ") :] if entry.kind == KIND_PALETTE else entry.title
        )
        show_scratch_view(
            self.window,
            f"JJ Help: {title}",
            entry.text,
            syntax=MARKDOWN_SYNTAX,
            word_wrap=True,
        )
