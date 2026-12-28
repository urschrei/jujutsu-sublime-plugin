"""jj's documentation, and how it relates to the commands in this package.

The text comes from the installed jj, so it always matches its version.
"""

import re

# The jj commands that each command in the palette is a front end for.
# Commands that are only used to fill a list are left out.
JJ_COMMANDS = {
    "jj_abandon": ["abandon"],
    "jj_absorb": ["absorb"],
    "jj_absorb_interactive": ["absorb"],
    "jj_annotate_file": ["file annotate"],
    "jj_bookmark_delete": ["bookmark delete"],
    "jj_bookmark_list": ["bookmark list", "edit"],
    "jj_bookmark_move": ["bookmark move"],
    "jj_bookmark_rename": ["bookmark rename"],
    "jj_bookmark_set": ["bookmark set"],
    "jj_commit": ["commit"],
    "jj_conflicted_files": ["resolve"],
    "jj_conflicts": ["edit", "resolve"],
    "jj_converge": ["converge", "interdiff"],
    "jj_describe": ["describe"],
    "jj_discard_interactive": ["restore"],
    "jj_duplicate": ["duplicate"],
    "jj_edit": ["edit"],
    "jj_edit_file_in_revision": ["file edit"],
    "jj_evolog": ["evolog"],
    "jj_file_history": ["log", "diff"],
    "jj_file_search": ["file search"],
    "jj_fix": ["fix"],
    "jj_git_fetch": ["git fetch"],
    "jj_git_push": ["git push"],
    "jj_git_push_change": ["git push"],
    "jj_git_push_tag": ["git push"],
    "jj_help": ["help"],
    "jj_log": ["log", "edit"],
    "jj_log_view": ["log"],
    "jj_new": ["new"],
    "jj_op_log": ["operation log", "operation restore"],
    "jj_parallelize": ["parallelize"],
    "jj_pull_retrunk": ["git fetch", "rebase"],
    "jj_quick_squash": ["squash"],
    "jj_rebase": ["rebase"],
    "jj_refresh": [],
    "jj_restore_file": ["restore"],
    "jj_revert": ["revert"],
    "jj_run": ["run"],
    "jj_split": ["split"],
    "jj_squash": ["squash"],
    "jj_squash_interactive": ["squash"],
    "jj_tag_delete": ["tag delete"],
    "jj_tag_list": ["tag list", "edit"],
    "jj_tag_set": ["tag set"],
    "jj_undo": ["undo"],
    "jj_workspace_add": ["workspace add"],
    "jj_workspace_forget": ["workspace forget"],
    "jj_workspace_list": ["workspace list", "diff"],
    "jj_workspace_remove": ["workspace remove"],
    "jj_workspace_rename": ["workspace rename"],
    "jj_workspace_update_stale": ["workspace update-stale"],
}

_COMMAND_HEADING_RE = re.compile(r"^## `jj ?(.*)`$", re.MULTILINE)
_GUIDE_RE = re.compile(r"^ *- `(\w+)`:\n +(.+)$", re.MULTILINE)
_README_ROW_RE = re.compile(r"^\| \*\*(JJ: .+?)\*\* \| (.+) \|$", re.MULTILINE)


def parse_command_docs(markdown):
    """Split the output of `jj util markdown-help` by command.

    Returns a dict of command names without "jj", such as "file edit", to
    sections in Markdown. The name of jj itself is empty.
    """
    headings = list(_COMMAND_HEADING_RE.finditer(markdown))
    ends = [heading.start() for heading in headings[1:]] + [len(markdown)]
    return {
        heading.group(1): markdown[heading.start() : end].strip()
        for heading, end in zip(headings, ends)
    }


def parse_guides(command_docs):
    """Return a dict of guide names to summaries, for `jj help -k`."""
    return dict(_GUIDE_RE.findall(command_docs.get("help", "")))


def parse_descriptions(readme):
    """Return a dict of palette captions to descriptions from the README."""
    return dict(_README_ROW_RE.findall(readme))


def summarise(section):
    """Return the first line of a section after its heading."""
    lines = [line for line in section.splitlines()[1:] if line.strip()]
    return lines[0] if lines else ""


def build_palette_help(command, caption, description, command_docs):
    """Describe a command in the palette and the jj commands it uses."""
    parts = [f"# {caption}", description]
    for name in JJ_COMMANDS.get(command, []):
        missing = f"## `jj {name}`\n\nThe installed version of jj has no such command."
        parts.append(command_docs.get(name, missing))
    return "\n\n".join(part for part in parts if part) + "\n"
