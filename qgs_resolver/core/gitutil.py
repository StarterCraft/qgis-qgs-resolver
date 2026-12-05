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
import subprocess
import sys

from .settings import config_dir

PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DRIVER = "qgs"
ATTRIBUTES = [
    "*.qgs merge={0}".format(DRIVER),
    "*.qgz merge={0} diff={0} -text".format(DRIVER),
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


def run_git(args, cwd=None, binary=False, check=True):
    try:
        process = subprocess.run([git_executable()] + list(args), cwd=cwd, capture_output=True,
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
    """Bytes of conflict stage 1 (base), 2 (ours) or 3 (theirs), or None when absent."""
    try:
        return run_git(["show", ":{}:{}".format(number, relpath(repo, path))], cwd=repo, binary=True)
    except GitError:
        return None


def head_version(repo, path):
    try:
        return run_git(["show", "HEAD:{}".format(relpath(repo, path))], cwd=repo, binary=True)
    except GitError:
        return None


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


def write_launcher():
    """Create the command git runs (a .cmd using the Python of QGIS on Windows). Returns its path."""
    os.makedirs(config_dir(), exist_ok=True)
    if sys.platform == "win32":
        path = os.path.join(config_dir(), "qgs-resolver.cmd")
        root = _osgeo_root()
        lines = ["@echo off", "rem Generated by QGS Resolver: runs the tool with the Python of QGIS.",
                 "setlocal",
                 # o4w_env.bat replaces PATH: keep the caller's PATH (git, ...) at the end
                 'set "QGS_RESOLVER_PATH=%PATH%"']
        if root:
            lines += ['call "{}\\bin\\o4w_env.bat"'.format(root),
                      'if exist "{0}\\bin\\qt6_env.bat" call "{0}\\bin\\qt6_env.bat"'.format(root),
                      r"path %OSGEO4W_ROOT%\apps\qgis\bin;%PATH%;%QGS_RESOLVER_PATH%",
                      r"set QGIS_PREFIX_PATH=%OSGEO4W_ROOT:\=/%/apps/qgis",
                      r"set QT_PLUGIN_PATH=%OSGEO4W_ROOT%\apps\qgis\qtplugins;%OSGEO4W_ROOT%\apps\qt6\plugins",
                      r'set PYTHONPATH=%OSGEO4W_ROOT%\apps\qgis\python;{};%PYTHONPATH%'.format(PACKAGE_PARENT),
                      r'"%OSGEO4W_ROOT%\bin\python.exe" -m qgs_resolver %*']
        else:
            lines += ['set PYTHONPATH={};%PYTHONPATH%'.format(PACKAGE_PARENT),
                      '"{}" -m qgs_resolver %*'.format(_python())]
        lines.append("exit /b %ERRORLEVEL%")
        with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write("\n".join(lines) + "\n")
    else:
        path = os.path.join(config_dir(), "qgs-resolver")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write('#!/bin/sh\n# Generated by QGS Resolver\nPYTHONPATH="{}:$PYTHONPATH" exec "{}" -m qgs_resolver "$@"\n'
                         .format(PACKAGE_PARENT, _python()))
        os.chmod(path, 0o755)
    return path


def _sh_path(path):
    return '"{}"'.format(path.replace("\\", "/"))


def git_config_entries(launcher):
    command = _sh_path(launcher)
    return [
        ("merge.{}.name".format(DRIVER), "QGIS project merge (QGS Resolver)"),
        ("merge.{}.driver".format(DRIVER), "{} driver %O %A %B %P".format(command)),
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


def _add_attributes(path):
    existing = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            existing = handle.read()
    missing = [line for line in ATTRIBUTES if line not in existing.splitlines()]
    if missing:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            if existing and not existing.endswith("\n"):
                handle.write("\n")
            handle.write("# QGIS projects: merged by QGS Resolver\n" + "\n".join(missing) + "\n")
    return missing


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
    attributes = os.path.join(repo, ".gitattributes") if repo else _global_attributes_file()
    added = _add_attributes(attributes)
    report.append("{}: {}".format(attributes, ", ".join(added) if added else "already set"))
    return report


def installed(repo=None):
    """True when the merge driver is configured (for ``repo`` or globally)."""
    try:
        return bool(run_git(["config", "--get", "merge.{}.driver".format(DRIVER)], cwd=repo, check=False))
    except GitError:
        return False
