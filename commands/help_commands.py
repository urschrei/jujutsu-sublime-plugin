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
        self.window.show_quick_panel(
            [entry.build_quick_panel_item() for entry in entries],
            lambda idx: self._load(entries[idx], self._open) if idx >= 0 else None,
            placeholder="Show help for a command or a guide",
        )

    def _load(self, entry, callback):
        """Call back with the entry once its text is available."""
        if entry.text is not None:
            callback(entry)
            return

        def on_guide(success, text_or_error):
            if success:
                entry.text = text_or_error
                callback(entry)
            else:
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
