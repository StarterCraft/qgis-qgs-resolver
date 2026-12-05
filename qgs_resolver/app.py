"""Command line of the external tool (``python -m qgs_resolver ...``).

    driver   BASE CURRENT OTHER [PATH]     git merge driver (%O %A %B %P): writes CURRENT
    attachments BASE CURRENT OTHER [PATH]  git merge driver for <project>_attachments.zip: picks a side
    merge    BASE LOCAL REMOTE MERGED      git mergetool ($BASE $LOCAL $REMOTE $MERGED)
    diff     LEFT RIGHT                    git difftool ($LOCAL $REMOTE)
    textconv FILE                          git textconv: the XML of a .qgs / .qgz
    resolve  PROJECT                       resolve a conflicted project of a repository
    compare  PROJECT                       compare a project with its last commit
    install  [--repo DIR] [--default-tool] set up git (default: for all repositories)
    settings                               settings window
    (nothing)                              choose a project, then resolve or compare it

Exit codes: 0 resolved / done, 1 not resolved (conflict left for git), 2 error.
The merge itself never needs Qt: the window is loaded only when it is shown.
"""

import argparse
import os
import sys

from .core import gitutil, i18n, settings as settings_store, xmlio
from .core.i18n import tr
from .core.merge import OURS, THEIRS
from .core.session import MODE_DIFF, MODE_MERGE, Session

EXIT_OK, EXIT_UNRESOLVED, EXIT_ERROR = 0, 1, 2


def _err(text):
    try:
        sys.stderr.write(text + "\n")
    except (UnicodeEncodeError, AttributeError):  # console code page / pythonw
        pass


def load_settings():
    values = settings_store.load()
    if values.get("language") != "auto":
        i18n.set_language(values["language"])
    return values


# --------------------------------------------------------------------------- #
#  Sessions
# --------------------------------------------------------------------------- #
def parse_input(data, name, gui, parent=None):
    """Document from bytes; on a parse error the XML editor lets the user fix it (if ``gui``)."""
    try:
        return xmlio.parse_bytes(data, name)
    except xmlio.XmlError as error:
        if not gui:
            _err(tr("Cannot read {0}: {1}").format(name, error))
            return None
        return fix_document(data, name, parent, error)


def fix_document(data, name, parent=None, error=None):
    """The XML editor for a version that is not valid XML. Returns the fixed Document or None (cancelled)."""
    from .ui.xml_editor import XmlEditorDialog
    if error is None:
        try:
            return xmlio.parse_bytes(data, name)
        except xmlio.XmlError as first_error:
            error = first_error
    text = xmlio.project_text(data) if data else ""
    while True:
        dialog = XmlEditorDialog(tr("Cannot read {0}").format(name), text, parent, error=error,
                                 hint=tr("This version of the project is not valid XML. Fix it here (the file "
                                         "itself is not changed) or cancel."))
        if not dialog.exec():
            return None
        text = dialog.text()
        try:
            document = xmlio.parse_text(text, name)
        except xmlio.XmlError as new_error:
            error = new_error
            continue
        if data.startswith(xmlio.ZIP_MAGIC):
            return xmlio.parse_bytes(xmlio.replace_project_text(data, text), name)
        return document


def build_session(base, ours, theirs, names, settings, mode=MODE_MERGE, mine_side=OURS, gui=False, parent=None):
    """Session from raw bytes (base may be None or empty). None if an input cannot be read."""
    if gui:
        ensure_app()
    documents = []
    for data, key in ((base, "base"), (ours, "ours"), (theirs, "theirs")):
        if key == "base" and not data:
            documents.append(None)
            continue
        document = parse_input(data or b"", names.get(key, key), gui, parent)
        if document is None:
            return None
        documents.append(document)
    return Session(*documents, settings=settings, mode=mode, mine_side=mine_side, names=names)


def read_bytes(path):
    if not path or not os.path.exists(path):
        return b""
    with open(path, "rb") as handle:
        return handle.read()


def summary(session, target):
    result = session.result
    if not result.unresolved:
        _err(tr("Merged {0} without conflicts.").format(target))
    else:
        _err(tr("{0}: {1} conflict(s) need a decision.").format(target, len(result.unresolved)))
        for conflict in result.unresolved[:20]:
            _err("  - {} {}".format("/".join(conflict.path[1:]), conflict.name))
    for fix in result.fixes:
        _err("  * " + fix.message)


# --------------------------------------------------------------------------- #
#  GUI helpers
# --------------------------------------------------------------------------- #
_APP = None


def ensure_app():
    global _APP
    from .ui.qt import application
    _APP = application(sys.argv[:1])
    return _APP


def can_show_window():
    try:
        from .ui.qt import gui_available
    except ImportError:
        return False
    return gui_available()


def show_window(session, parent=None, title=None, accept_when_clean=False):
    """Modal resolver window (a deferred session is read while it shows progress). True when the user saved."""
    ensure_app()
    from .ui.main_window import ResolverDialog
    dialog = ResolverDialog(session, parent, title, fixer=fix_document, accept_when_clean=accept_when_clean)
    return bool(dialog.exec())


def resolve_interactively(session, output, gui_mode, target, gui_allowed=True):
    """Silent merge when possible, else the window (if allowed). Writes ``output``. Returns the exit code."""
    result = session.run()
    silent = session.settings.get("silent", True) and gui_mode != "always"
    if not result.unresolved and silent:
        session.write(output)
        summary(session, target)
        return EXIT_OK
    if gui_mode == "never" or not gui_allowed or not can_show_window():
        summary(session, target)
        return EXIT_UNRESOLVED
    if show_window(session, title=tr("QGS Resolver — {0}").format(target)):
        session.write(output)
        return EXIT_OK
    return EXIT_UNRESOLVED


def _mine_side(cwd=None):
    return THEIRS if gitutil.in_rebase(cwd) else OURS


# --------------------------------------------------------------------------- #
#  Commands
# --------------------------------------------------------------------------- #
def read_content(path, name=None):
    """File bytes; a Git LFS pointer is replaced by the content it points to."""
    data = read_bytes(path)
    return gitutil.lfs_content(data, name or path) if gitutil.is_lfs_pointer(data) else data


def cmd_driver(args, settings):
    target = args.path or args.current
    names = {"base": target + " (base)", "ours": target + " (HEAD)", "theirs": target + " (incoming)",
             "output": target}
    gui_allowed = settings.get("driver_gui", True) and args.gui != "never"
    files = (args.base, args.current, args.other)
    # a .qgz kept in Git LFS: git hands the driver pointers, the result must be a pointer too
    lfs = any(gitutil.is_lfs_pointer(read_bytes(path)) for path in files)
    try:
        versions = [read_content(path, target) for path in files]
    except gitutil.GitError as error:
        _err(tr("{0}: Git LFS could not provide the file: {1}").format(target, error))
        return EXIT_UNRESOLVED
    session = build_session(*versions, names, settings, mine_side=_mine_side(), gui=False)
    if session is None:
        return EXIT_UNRESOLVED          # git keeps the conflict; CURRENT is untouched
    code = resolve_interactively(session, args.current, args.gui, target, gui_allowed)
    if code == EXIT_OK and lfs:
        try:
            pointer = gitutil.lfs_pointer(read_bytes(args.current), target)
        except gitutil.GitError as error:
            _err(tr("{0}: Git LFS could not store the result: {1}").format(target, error))
            return EXIT_UNRESOLVED
        with open(args.current, "wb") as handle:
            handle.write(pointer)
    return code


def cmd_merge(args, settings):
    target = os.path.basename(args.merged)
    names = {"base": args.base, "ours": args.local, "theirs": args.remote, "output": args.merged}
    gui = args.gui != "never" and can_show_window()
    versions = [read_content(path) for path in (args.base, args.local, args.remote)]
    if gui:
        # the window opens at once and reads the versions while showing progress;
        # with nothing to decide (silent mode) it closes by itself
        session = Session.deferred(dict(zip(("base", "ours", "theirs"), versions)), settings,
                                   mine_side=_mine_side(), names=names)
        silent = settings.get("silent", True) and args.gui != "always"
        if not show_window(session, title=tr("QGS Resolver — {0}").format(target), accept_when_clean=silent):
            return EXIT_UNRESOLVED
        session.write(args.merged)
        summary(session, target)
        return EXIT_OK
    session = build_session(*versions, names, settings, mine_side=_mine_side())
    if session is None:
        return EXIT_UNRESOLVED
    return resolve_interactively(session, args.merged, args.gui, target)


def cmd_diff(args, settings):
    left, right = read_content(args.left), read_content(args.right)
    names = {"ours": args.left, "theirs": args.right,
             "ours_label": args.left_label or tr("Left"), "theirs_label": args.right_label or tr("Right")}
    if not left or not right:
        _err(tr("One side is empty (file added or deleted): nothing to compare."))
        return EXIT_OK
    if can_show_window() and not args.text:
        session = Session.deferred({"base": left, "ours": left, "theirs": right}, settings, mode=MODE_DIFF,
                                   names=names)
        show_window(session, title=tr("QGS Resolver — {0}").format(os.path.basename(args.right)))
        return EXIT_OK
    session = build_session(left, left, right, names, settings, mode=MODE_DIFF)
    if session is None:
        return EXIT_ERROR
    session.run()
    for entity in session.result.entities:
        print("{}: {} ({} change(s))".format(entity.ref.group, entity.label, len(entity.changes)))
    return EXIT_OK


def merge_attachments(base, current, other, settings, mine_side):
    """Whole-file three-way choice for ``<project>_attachments.zip``.

    The archive (project style database, ICC profile...) cannot be merged, and
    QGIS renames its members on every save. Changed on one side only: that side.
    Changed on both: the side of the "auxiliary" setting, the same rule the .qgs
    uses for its references to the attachments, so the two files stay consistent.
    Returns (bytes of the result, side taken, decided by the setting).
    """
    if current == other or other == base:
        return current, OURS, False
    if current == base:
        return other, THEIRS, False
    side = mine_side if settings.get("auxiliary", "mine") == "mine" else (THEIRS if mine_side == OURS else OURS)
    return (current if side == OURS else other), side, True


def cmd_attachments(args, settings):
    target = args.path or args.current
    base = read_bytes(args.base) if args.base and os.path.getsize(args.base) else None
    mine_side = _mine_side()
    data, side, by_setting = merge_attachments(base, read_bytes(args.current), read_bytes(args.other), settings,
                                               mine_side)
    if side == THEIRS:
        with open(args.current, "wb") as handle:
            handle.write(data)
    who = tr("Mine") if side == mine_side else tr("Cloud")
    if by_setting:
        _err(tr("{0}: changed on both sides, took «{1}» (attachments setting).").format(target, who))
    else:
        _err(tr("{0}: took «{1}».").format(target, who))
    return EXIT_OK


def cmd_textconv(args, _settings):
    try:
        data = read_content(args.file)
    except gitutil.GitError:
        data = read_bytes(args.file)    # LFS object not available: show the pointer
    if gitutil.is_lfs_pointer(data):
        sys.stdout.write(data.decode("utf-8", "replace"))
        return EXIT_OK
    text = xmlio.project_text(data)
    out = getattr(sys.stdout, "buffer", None)
    if out is not None:
        out.write(text.encode("utf-8"))
    else:
        sys.stdout.write(text)
    return EXIT_OK


def _incoming_label(repo):
    """The commit being merged (merge), replayed (rebase) or picked, with its message."""
    for ref in ("MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD"):
        label = gitutil.commit_label(repo, ref)
        if label != ref:
            branch = gitutil.branch_label(repo, ref) if ref == "MERGE_HEAD" else ""
            return "{}: {}".format(branch, label) if branch and branch != ref else label
    return "MERGE_HEAD"


def resolve_in_repo(path, settings, parent=None, add=True):
    """Resolve a conflicted project of a repository from the index stages. Returns the exit code."""
    repo = gitutil.repo_root(path)
    if repo is None or not gitutil.is_conflicted(repo, path):
        return None
    names = {"base": "base", "ours": gitutil.commit_label(repo, "HEAD"), "theirs": _incoming_label(repo),
             "output": path}
    # read from git (and Git LFS) in the background, while the window shows progress
    sources = {key: (lambda number=number: gitutil.stage(repo, path, number) or b"")
               for key, number in (("base", 1), ("ours", 2), ("theirs", 3))}
    session = Session.deferred(sources, settings, mine_side=_mine_side(repo), names=names)
    if not show_window(session, parent, tr("QGS Resolver — {0}").format(os.path.basename(path))):
        return EXIT_UNRESOLVED
    session.write(path)
    if add:
        gitutil.mark_resolved(repo, path)
    return EXIT_OK


def compare_with_head(path, settings, parent=None):
    repo = gitutil.repo_root(path)
    if not repo or not gitutil.in_head(repo, path):
        return None
    names = {"ours": gitutil.commit_label(repo, "HEAD"), "theirs": path, "ours_label": tr("Last commit"),
             "theirs_label": tr("On disk"),
             "same": tr("No differences: the project on disk is the same as in the last commit.")}
    cache = {}

    def head():
        if "head" not in cache:
            cache["head"] = gitutil.head_version(repo, path) or b""
        return cache["head"]

    session = Session.deferred({"base": head, "ours": head, "theirs": lambda: read_bytes(path)}, settings,
                               mode=MODE_DIFF, names=names)
    show_window(session, parent, tr("QGS Resolver — {0}").format(os.path.basename(path)))
    return EXIT_OK


def cmd_resolve(args, settings):
    code = resolve_in_repo(os.path.abspath(args.project), settings, add=not args.no_add)
    if code is None:
        _err(tr("{0} has no git conflict.").format(args.project))
        return EXIT_ERROR
    return code


def cmd_compare(args, settings):
    code = compare_with_head(os.path.abspath(args.project), settings)
    if code is None:
        _err(tr("{0} is not committed in a git repository.").format(args.project))
        return EXIT_ERROR
    return code


def cmd_install(args, _settings):
    try:
        for line in gitutil.install(os.path.abspath(args.repo) if args.repo else None, args.default_tool):
            print(line)
    except gitutil.GitError as error:
        _err(str(error))
        return EXIT_ERROR
    return EXIT_OK


def cmd_settings(_args, settings):
    ensure_app()
    from .ui.settings_dialog import SettingsDialog
    SettingsDialog(settings).exec()
    return EXIT_OK


def cmd_start(_args, settings):
    ensure_app()
    from .ui.qt import QtWidgets
    path, _filter = QtWidgets.QFileDialog.getOpenFileName(None, tr("QGIS project"), "",
                                                          tr("QGIS projects (*.qgs *.qgz)"))
    if not path:
        return EXIT_OK
    code = resolve_in_repo(path, settings)
    if code is None:
        code = compare_with_head(path, settings)
    if code is None:
        QtWidgets.QMessageBox.information(None, "QGS Resolver", tr("{0} is not committed in a git repository.").format(path))
        return EXIT_ERROR
    return code


def parser():
    main = argparse.ArgumentParser(prog="qgs-resolver", description="Merge and compare QGIS projects (.qgs/.qgz).")
    main.add_argument("--stylesheet", metavar="FILE",
                      help="Qt stylesheet (.qss) for the windows, instead of the interface theme saved by QGIS")
    commands = main.add_subparsers(dest="command")

    def gui_option(command):
        command.add_argument("--gui", choices=("auto", "always", "never"), default="auto",
                             help="auto: window only when a decision is needed (default)")

    sub = commands.add_parser("driver", help="git merge driver: driver %%O %%A %%B %%P")
    sub.add_argument("base")
    sub.add_argument("current")
    sub.add_argument("other")
    sub.add_argument("path", nargs="?")
    gui_option(sub)
    sub.set_defaults(func=cmd_driver)

    sub = commands.add_parser("merge", help="git mergetool: merge $BASE $LOCAL $REMOTE $MERGED")
    for name in ("base", "local", "remote", "merged"):
        sub.add_argument(name)
    gui_option(sub)
    sub.set_defaults(func=cmd_merge)

    sub = commands.add_parser("diff", help="git difftool: diff $LOCAL $REMOTE")
    sub.add_argument("left")
    sub.add_argument("right")
    sub.add_argument("--left-label")
    sub.add_argument("--right-label")
    sub.add_argument("--text", action="store_true", help="print the list of changes instead of the window")
    sub.set_defaults(func=cmd_diff)

    sub = commands.add_parser("attachments", help="git merge driver for <project>_attachments.zip: %%O %%A %%B %%P")
    sub.add_argument("base")
    sub.add_argument("current")
    sub.add_argument("other")
    sub.add_argument("path", nargs="?")
    sub.set_defaults(func=cmd_attachments)

    sub = commands.add_parser("textconv", help="print the project XML (.qgs or inside a .qgz)")
    sub.add_argument("file")
    sub.set_defaults(func=cmd_textconv)

    sub = commands.add_parser("resolve", help="resolve a conflicted project of a repository")
    sub.add_argument("project")
    sub.add_argument("--no-add", action="store_true", help="do not mark the file as resolved (git add)")
    sub.set_defaults(func=cmd_resolve)

    sub = commands.add_parser("compare", help="compare a project with its last commit")
    sub.add_argument("project")
    sub.set_defaults(func=cmd_compare)

    sub = commands.add_parser("install", help="set up git (merge driver, mergetool, difftool, .gitattributes)")
    sub.add_argument("--repo", help="only this repository (default: all repositories of the user)")
    sub.add_argument("--default-tool", action="store_true", help="also set merge.tool / diff.tool")
    sub.set_defaults(func=cmd_install)

    sub = commands.add_parser("settings", help="settings window")
    sub.set_defaults(func=cmd_settings)
    return main


def main(argv=None):
    args = parser().parse_args(argv)
    if args.stylesheet:
        os.environ["QGS_RESOLVER_STYLESHEET"] = os.path.abspath(args.stylesheet)     # read by ui.qt
    settings = load_settings()
    func = getattr(args, "func", cmd_start)
    try:
        return func(args, settings)
    except Exception as error:  # noqa: BLE001 - git must get an exit code, never a hang
        import traceback
        traceback.print_exc()
        _err("qgs-resolver: {}".format(error))
        return EXIT_ERROR
