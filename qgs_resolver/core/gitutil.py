"""Git plumbing: rebase detection, conflict stages, installation of the merge driver and tools.

Three integrations, all optional:

* merge driver (``merge.qgs.driver``): git calls the tool itself during
  ``pull`` / ``merge`` / ``rebase`` for every ``*.qgs`` / ``*.qgz`` file. When nothing
  needs a decision the file is merged silently, otherwise the window opens
  (or the file is left as a conflict). Works in every Git client, visual or not.
* mergetool / difftool (``git mergetool --tool=qgs``, ``git difftool --tool=qgs``),
  also usable as the "external merge / diff tool" of SourceTree, Fork, TortoiseGit...
* textconv for ``.qgz``: ``git diff`` shows the XML inside the archive.
"""

import os
import posixpath
import subprocess
import sys

from .settings import config_dir

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = "qgs"
ATTACHMENTS_DRIVER = "qgs-attachments"
ATTRIBUTES = [
    "*.qgs merge={0}".format(DRIVER),
    "*.qgz merge={0} diff={0} -text".format(DRIVER),
    # only the merge attribute: an LFS rule for *.zip (filter=lfs ...) keeps working
    "*_attachments.zip merge={0}".format(ATTACHMENTS_DRIVER),
]
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0     # CREATE_NO_WINDOW


class GitError(Exception):
    pass


_GIT = None


def git_executable():
    """git, also inside QGIS on Windows where the OSGeo4W environment replaces PATH."""
    global _GIT
    if _GIT is None:
        from shutil import which
        candidates = [os.environ.get("QGS_RESOLVER_GIT"), which("git")]
        if sys.platform == "win32":
            for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"),
                         os.environ.get("ProgramFiles(x86)"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
                if base:
                    candidates.append(os.path.join(base, "Git", "cmd", "git.exe"))
            for folder in os.environ.get("QGS_RESOLVER_PATH", "").split(os.pathsep):
                candidates.append(os.path.join(folder, "git.exe"))
        _GIT = next((path for path in candidates if path and os.path.isfile(path)), "git")
    return _GIT


def run_git(args, cwd=None, binary=False, check=True, input=None):
    try:
        process = subprocess.run([git_executable()] + list(args), cwd=cwd, capture_output=True, input=input,
                                 creationflags=_NO_WINDOW, check=False)
    except OSError as error:
        raise GitError("git is not available: {}".format(error)) from None
    if check and process.returncode != 0:
        raise GitError(process.stderr.decode("utf-8", "replace").strip() or "git {} failed".format(args[0]))
    return process.stdout if binary else process.stdout.decode("utf-8", "replace").strip()


def repo_root(path):
    folder = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
    try:
        return os.path.normpath(run_git(["rev-parse", "--show-toplevel"], cwd=folder))
    except GitError:
        return None


def in_rebase(cwd=None):
    """True during a rebase: there "ours" is the upstream (cloud) and "theirs" your commit."""
    try:
        git_dir = run_git(["rev-parse", "--absolute-git-dir"], cwd=cwd or os.getcwd())
    except GitError:
        return False
    return any(os.path.isdir(os.path.join(git_dir, name)) for name in ("rebase-merge", "rebase-apply"))


def relpath(repo, path):
    return os.path.relpath(os.path.abspath(path), repo).replace(os.sep, "/")


def is_conflicted(repo, path):
    try:
        return bool(run_git(["ls-files", "-u", "--", relpath(repo, path)], cwd=repo))
    except GitError:
        return False


def stage(repo, path, number):
    """Content of conflict stage 1 (base), 2 (ours) or 3 (theirs), or None when absent."""
    try:
        data = run_git(["show", ":{}:{}".format(number, relpath(repo, path))], cwd=repo, binary=True)
    except GitError:
        return None
    return lfs_content(data, relpath(repo, path), repo)


def commit_label(repo, rev="HEAD"):
    """"1efde36 «Merge branch …» (author, 05.12.2026 22:52)" for the window, or ``rev`` if git cannot tell."""
    try:
        out = run_git(["log", "-1", "--encoding=UTF-8", "--date=format:%d.%m.%Y %H:%M",
                       "--format=%h%x00%s%x00%an%x00%ad", rev, "--"], cwd=repo, binary=True)
    except GitError:
        return rev
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:          # a message written by a client in the Windows code page
        text = out.decode("cp1251", "replace")
    fields = text.strip().split("\0")
    if len(fields) != 4 or not fields[0]:
        return rev
    sha, subject, author, date = fields
    if len(subject) > 60:
        subject = subject[:59] + "…"
    return "{} «{}» ({}, {})".format(sha, subject, author, date)


def in_head(repo, path):
    """True when ``path`` is committed (cheap: the content is not read)."""
    try:
        run_git(["cat-file", "-e", "HEAD:{}".format(relpath(repo, path))], cwd=repo)
        return True
    except GitError:
        return False


def head_version(repo, path):
    try:
        data = run_git(["show", "HEAD:{}".format(relpath(repo, path))], cwd=repo, binary=True)
    except GitError:
        return None
    return lfs_content(data, relpath(repo, path), repo)


# --------------------------------------------------------------------------- #
#  Git LFS: the index holds a small pointer file instead of the content.
#  Merge drivers and textconv get these pointers, not the project.
# --------------------------------------------------------------------------- #
_LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"


def is_lfs_pointer(data):
    return bool(data) and len(data) < 1024 and data.startswith(_LFS_POINTER)


def lfs_content(data, path=None, cwd=None):
    """The content behind an LFS pointer (downloaded if needed); other data unchanged."""
    if not is_lfs_pointer(data):
        return data
    return run_git(["lfs", "smudge", "--", path or "file"], cwd=cwd, binary=True, input=data)


def lfs_pointer(data, path=None, cwd=None):
    """LFS pointer for ``data``; the content is stored in the repository's LFS objects."""
    return run_git(["lfs", "clean", "--", path or "file"], cwd=cwd, binary=True, input=data)


def mark_resolved(repo, path):
    run_git(["add", "--", relpath(repo, path)], cwd=repo)


def branch_label(repo, ref):
    try:
        return run_git(["rev-parse", "--abbrev-ref", ref], cwd=repo)
    except GitError:
        return ""


# --------------------------------------------------------------------------- #
#  Launcher and installation
# --------------------------------------------------------------------------- #
def _osgeo_root():
    root = os.environ.get("OSGEO4W_ROOT")
    if root and os.path.isfile(os.path.join(root, "bin", "o4w_env.bat")):
        return root
    folder = os.path.dirname(sys.executable)
    for candidate in (os.path.dirname(folder), folder):
        if os.path.isfile(os.path.join(candidate, "bin", "o4w_env.bat")):
            return candidate
    return None


def _python():
    name = os.path.basename(sys.executable).lower()
    if name.startswith("python"):
        return sys.executable
    for candidate in ("python3", "python"):
        from shutil import which
        found = which(candidate)
        if found:
            return found
    return "python3"


_BOOTSTRAP = '''"""Generated by QGS Resolver: runs the tool from its folder, whatever the folder is named."""
import importlib.util
import sys

PACKAGE_DIR = {package_dir!r}
spec = importlib.util.spec_from_file_location("qgs_resolver", PACKAGE_DIR + "/__init__.py",
                                              submodule_search_locations=[PACKAGE_DIR])
module = importlib.util.module_from_spec(spec)
sys.modules["qgs_resolver"] = module
spec.loader.exec_module(module)
from qgs_resolver.app import main  # noqa: E402

sys.exit(main())
'''


def write_bootstrap():
    """Python script that imports the package from its real folder.

    The plugin folder is not always named ``qgs_resolver`` (e.g. linked into a
    profile as ``qgis-qgs-resolver``), so ``python -m qgs_resolver`` cannot be relied on.
    """
    path = os.path.join(config_dir(), "qgs-resolver.py")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(_BOOTSTRAP.format(package_dir=PACKAGE_DIR.replace("\\", "/")))
    return path


def write_launcher():
    """Create the command git runs (a .cmd using the Python of QGIS on Windows). Returns its path."""
    os.makedirs(config_dir(), exist_ok=True)
    bootstrap = write_bootstrap()
    if sys.platform == "win32":
        path = os.path.join(config_dir(), "qgs-resolver.cmd")
        root = _osgeo_root()
        lines = ["@echo off", "rem Generated by QGS Resolver: runs the tool with the Python of QGIS.",
                 "setlocal",
                 # o4w_env.bat replaces PATH. The caller's PATH is kept aside only to find git.exe
                 # (git_executable): added to PATH it can bring another Qt (Anaconda...) whose DLLs
                 # break the PyQt6 of QGIS ("DLL load failed ... procedure not found").
                 'set "QGS_RESOLVER_PATH=%PATH%"']
        if root:
            lines += ['call "{}\\bin\\o4w_env.bat"'.format(root),
                      'if exist "{0}\\bin\\qt6_env.bat" call "{0}\\bin\\qt6_env.bat"'.format(root),
                      r"path %OSGEO4W_ROOT%\apps\qgis\bin;%PATH%",
                      r"set QGIS_PREFIX_PATH=%OSGEO4W_ROOT:\=/%/apps/qgis",
                      r"set QT_PLUGIN_PATH=%OSGEO4W_ROOT%\apps\qgis\qtplugins;%OSGEO4W_ROOT%\apps\qt6\plugins",
                      r"set PYTHONPATH=%OSGEO4W_ROOT%\apps\qgis\python;%PYTHONPATH%",
                      r'"%OSGEO4W_ROOT%\bin\python.exe" "{}" %*'.format(bootstrap)]
        else:
            lines += ['"{}" "{}" %*'.format(_python(), bootstrap)]
        lines.append("exit /b %ERRORLEVEL%")
        with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write("\n".join(lines) + "\n")
    else:
        path = os.path.join(config_dir(), "qgs-resolver")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write('#!/bin/sh\n# Generated by QGS Resolver\nexec "{}" "{}" "$@"\n'.format(_python(), bootstrap))
        os.chmod(path, 0o755)
    return path


def _sh_path(path):
    return '"{}"'.format(path.replace("\\", "/"))


def git_config_entries(launcher):
    command = _sh_path(launcher)
    return [
        ("merge.{}.name".format(DRIVER), "QGIS project merge (QGS Resolver)"),
        ("merge.{}.driver".format(DRIVER), "{} driver %O %A %B %P".format(command)),
        ("merge.{}.name".format(ATTACHMENTS_DRIVER), "QGIS project attachments (QGS Resolver)"),
        ("merge.{}.driver".format(ATTACHMENTS_DRIVER), "{} attachments %O %A %B %P".format(command)),
        ("mergetool.{}.cmd".format(DRIVER), '{} merge "$BASE" "$LOCAL" "$REMOTE" "$MERGED"'.format(command)),
        ("mergetool.{}.trustExitCode".format(DRIVER), "true"),
        ("difftool.{}.cmd".format(DRIVER), '{} diff "$LOCAL" "$REMOTE"'.format(command)),
        ("diff.{}.textconv".format(DRIVER), "{} textconv".format(command)),
        ("diff.{}.binary".format(DRIVER), "false"),
    ]


def _global_attributes_file():
    try:
        configured = run_git(["config", "--global", "--get", "core.attributesFile"], check=False)
    except GitError:
        configured = ""
    if configured:
        return os.path.expanduser(configured)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "git", "attributes")


_ATTRIBUTES_COMMENT = "# QGIS projects: merged by QGS Resolver"


def _add_attributes(path):
    """Put our lines at the end of an attributes file. Returns the lines that were missing.

    In a .gitattributes file the last matching line wins: our block must come after
    rules such as ``*.zip filter=lfs diff=lfs merge=lfs -text`` written by ``git lfs track``.
    """
    existing = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as handle:     # keep the file's line endings
            existing = handle.read()
    newline = "\r\n" if "\r\n" in existing else "\n"
    lines = existing.splitlines()
    missing = [line for line in ATTRIBUTES if line not in lines]
    kept = [line for line in lines if line not in ATTRIBUTES and line != _ATTRIBUTES_COMMENT]
    while kept and not kept[-1].strip():
        kept.pop()
    text = newline.join(kept + ([""] if kept else []) + [_ATTRIBUTES_COMMENT] + ATTRIBUTES) + newline
    if text != existing:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
    return missing


def expected_driver(path):
    """Merge driver we install for ``path`` (None: not ours)."""
    name = path.lower()
    if name.endswith("_attachments.zip"):
        return ATTACHMENTS_DRIVER
    if name.endswith((".qgs", ".qgz")):
        return DRIVER
    return None


def _ls_files(repo, patterns):
    out = run_git(["ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"]
                  + [":(glob,icase){}".format(pattern) for pattern in patterns], cwd=repo, binary=True)
    return sorted({name for name in out.decode("utf-8", "replace").split("\0") if name})


def merge_attributes(repo, paths):
    """{path: value of the merge attribute} as git sees it (paths relative to ``repo``)."""
    if not paths:
        return {}
    out = run_git(["check-attr", "-z", "--stdin", "merge"], cwd=repo, binary=True,
                  input="".join(path + "\0" for path in paths).encode("utf-8"))
    fields = out.decode("utf-8", "replace").split("\0")
    return {fields[i]: fields[i + 2] for i in range(0, len(fields) - 2, 3)}


def _overridden(repo, attribute_files):
    """Projects and attachments of ``repo`` (plus a probe in every folder with an attributes file)
    for which git would not use our drivers."""
    paths = set(_ls_files(repo, ["**/*.qgs", "**/*.qgz", "**/*_attachments.zip"]))
    for name in attribute_files:
        folder = posixpath.dirname(name)
        for probe in ("project.qgs", "project.qgz", "project_attachments.zip"):
            paths.add(posixpath.join(folder, probe))
    values = merge_attributes(repo, sorted(paths))
    return sorted(path for path, value in values.items() if value != expected_driver(path))


def _owner(path, attribute_files):
    """The deepest attributes file that applies to ``path``: our lines there win over all others."""
    best = None
    for name in attribute_files:
        folder = posixpath.dirname(name)
        depth = folder.count("/") if folder else -1
        if (not folder or path.startswith(folder + "/")) and (best is None or depth > best[0]):
            best = (depth, name)
    return best[1] if best else None


def _install_attributes(repo):
    """Our lines in the repository's .gitattributes and in every nested one that overrides them."""
    report = []
    attribute_files = _ls_files(repo, ["**/.gitattributes"])
    root = next((name for name in attribute_files if "/" not in name), ".gitattributes")
    if root not in attribute_files:
        attribute_files.insert(0, root)
    done = set()
    targets = [root]
    for _round in range(3):                       # a fix in one folder can uncover a deeper one
        for name in targets:
            added = _add_attributes(os.path.join(repo, name))
            done.add(name)
            report.append("{}: {}".format(name, ", ".join(added) if added else "already set"))
        left = _overridden(repo, attribute_files)
        targets = sorted({_owner(path, attribute_files) for path in left} - done - {None})
        if not targets:
            break
    for name in attribute_files:
        if posixpath.basename(name) != ".gitattributes":
            report.append("warning: {} is not named .gitattributes: git ignores it on Linux "
                          "(case-sensitive file names)".format(name))
    if left:
        report.append("warning: another attribute file (.git/info/attributes?) overrides our merge drivers for: "
                      + ", ".join(left[:5]) + (" ..." if len(left) > 5 else ""))
    return report


def install(repo=None, default_tool=False):
    """Install for one repository (``repo``) or for the user (``repo=None``). Returns report lines."""
    launcher = write_launcher()
    scope = ["--local"] if repo else ["--global"]
    report = ["launcher: {}".format(launcher)]
    for key, value in git_config_entries(launcher):
        run_git(["config"] + scope + [key, value], cwd=repo)
        report.append("git config {} {} {}".format(scope[0], key, value))
    if default_tool:
        for key in ("merge.tool", "diff.tool"):
            run_git(["config"] + scope + [key, DRIVER], cwd=repo)
            report.append("git config {} {} {}".format(scope[0], key, DRIVER))
    if repo:
        report.extend(_install_attributes(repo_root(repo) or repo))
    else:
        attributes = _global_attributes_file()
        added = _add_attributes(attributes)
        report.append("{}: {}".format(attributes, ", ".join(added) if added else "already set"))
    return report


def installed(repo=None):
    """True when the merge driver is configured (for ``repo`` or globally)."""
    try:
        return bool(run_git(["config", "--get", "merge.{}.driver".format(DRIVER)], cwd=repo, check=False))
    except GitError:
        return False
