"""Tabs for editing a file as it is in another revision.

Each tab shows an ordinary file in Sublime's cache directory, so opening,
saving and reloading work as usual. Its view settings record which file and
change it belongs to.
"""

import os
import shutil
import time
import uuid

import sublime

REVISION_SETTING = "jj_revision_file"
STATUS_KEY = "jj_revision_file"

# The copies are kept for a while after the tab is closed, so that edits
# which could not be saved to the change can be recovered
MAX_AGE_DAYS = 7


def _revisions_dir():
    return os.path.join(sublime.cache_path(), "Jujutsu", "revisions")


def _base_path(view):
    return os.path.join(os.path.dirname(view.file_name()), os.pardir, "base")


def _tab_name(path, change_id):
    """Add the change id to the file name, before the extension."""
    name, extension = os.path.splitext(os.path.basename(path))
    if not extension:
        # Sublime detects the syntax of files such as Makefile by name
        return name
    return f"{name} [{change_id.replace('/', '-')}]{extension}"


def _write(path, content):
    with open(path, "wb") as f:
        f.write(content)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def get_revision_file(view):
    """Return the repo_root, change_id and path of a revision tab, or None."""
    info = view.settings().get(REVISION_SETTING)
    return info if isinstance(info, dict) else None


def open_revision_file(window, repo_root, change_id, path, content):
    """Open a tab for a file in a change, or focus the existing one."""
    info = {"repo_root": repo_root, "change_id": change_id, "path": path}
    for view in window.views():
        if get_revision_file(view) == info:
            window.focus_view(view)
            return

    directory = os.path.join(_revisions_dir(), uuid.uuid4().hex)
    os.makedirs(os.path.join(directory, "edit"))
    file_path = os.path.join(directory, "edit", _tab_name(path, change_id))
    _write(file_path, content)
    _write(os.path.join(directory, "base"), content)

    view = window.open_file(file_path)
    view.settings().set(REVISION_SETTING, info)
    show_revision_status(view)


def show_revision_status(view, saved=True):
    """Show in the status bar which change the tab belongs to."""
    info = get_revision_file(view)
    if info:
        prefix = "editing" if saved else "NOT SAVED to"
        view.set_status(STATUS_KEY, f"jj: {prefix} {info['change_id']}")


def read_base(view):
    """Return the content that the change had when it was last read."""
    return _read(_base_path(view))


def write_base(view, content):
    _write(_base_path(view), content)


def copy_for_saving(view):
    """Copy the saved file, so that later saves do not affect this one."""
    copy = os.path.join(os.path.dirname(view.file_name()), os.pardir, "new")
    shutil.copyfile(view.file_name(), copy)
    return os.path.abspath(copy)


def replace_content(view, content):
    """Replace the tab's content with the content from the change."""
    _write(view.file_name(), content)
    write_base(view, content)
    view.run_command("revert")


def delete_old_files():
    """Delete copies that are old and not open in a tab."""
    root = _revisions_dir()
    if not os.path.isdir(root):
        return

    open_directories = {
        os.path.dirname(os.path.dirname(view.file_name()))
        for window in sublime.windows()
        for view in window.views()
        if view.file_name() and get_revision_file(view)
    }
    oldest = time.time() - MAX_AGE_DAYS * 24 * 60 * 60
    for name in os.listdir(root):
        directory = os.path.join(root, name)
        # "base" is rewritten on each save
        base = os.path.join(directory, "base")
        if directory not in open_directories and os.path.isfile(base):
            if os.path.getmtime(base) < oldest:
                shutil.rmtree(directory, ignore_errors=True)
