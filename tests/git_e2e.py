r"""End-to-end test with real git: install the merge driver, diverge, merge, rebase.

    "C:\Program Files\QGIS 4.x\bin\python-qgis.bat" tests\git_e2e.py

Runs in temporary folders with a temporary settings folder: the user's git
configuration and settings are not touched (repository-level install only).
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
CONFIG = tempfile.mkdtemp()
os.environ["QGS_RESOLVER_CONFIG"] = CONFIG
os.environ["QGS_RESOLVER_LANG"] = "en"
with open(os.path.join(CONFIG, "settings.json"), "w", encoding="utf-8") as handle:
    json.dump({"driver_gui": False}, handle)        # never open a window in a test

from qgs_resolver.core import gitutil, xmlio  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")
failures = []


def check(condition, message):
    print(("ok   " if condition else "FAIL ") + message)
    if not condition:
        failures.append(message)


def git(repo, *args, check_rc=True):
    return gitutil.run_git(list(args), cwd=repo, check=check_rc)


def commit_version(repo, scenario, name, message):
    shutil.copy(os.path.join(DATA, scenario, name + ".qgs"), os.path.join(repo, "project.qgs"))
    git(repo, "add", "project.qgs")
    git(repo, "commit", "-q", "-m", message)


def setup(scenario):
    cloud = tempfile.mkdtemp()
    git(cloud, "init", "-q", "--bare")
    repo = tempfile.mkdtemp()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    report = gitutil.install(repo)
    git(repo, "add", ".gitattributes")
    commit_version(repo, scenario, "base", "base")
    git(repo, "branch", "-M", "main")
    git(repo, "remote", "add", "origin", cloud)
    git(repo, "push", "-q", "origin", "main")
    # a colleague pushes the cloud version
    other = tempfile.mkdtemp()
    git(other, "clone", "-q", "-b", "main", cloud, ".")
    git(other, "config", "user.name", "Colleague")
    git(other, "config", "user.email", "colleague@example.invalid")
    commit_version(other, scenario, "cloud", "cloud change")
    git(other, "push", "-q", "origin", "main")
    # my local change
    commit_version(repo, scenario, "mine", "my change")
    return repo, report


def layer_names(path):
    root = xmlio.read_file(path).root
    return sorted(layer.findtext("layername") for layer in root.find("projectlayers").findall("maplayer"))


# ---- merge without conflict: silent -------------------------------------------- #
repo, report = setup("clean")
print("\n".join("     " + line for line in report))
git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", check_rc=False)
status = git(repo, "status", "--porcelain")
check("UU" not in status, "clean merge: no conflict left ({})".format(status or "clean"))
check(layer_names(os.path.join(repo, "project.qgs")) == ["Rivers (main)", "buildings", "parks", "roads"],
      "clean merge: both sides in the file")
log = git(repo, "log", "--oneline", "-3")
check("Merge" in log, "clean merge: merge commit created")

# ---- merge with a real conflict: left to the user ------------------------------- #
repo, _report = setup("conflict")
git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", check_rc=False)
status = git(repo, "status", "--porcelain")
check("UU project.qgs" in status, "conflict: git reports the conflict")
try:
    xmlio.read_file(os.path.join(repo, "project.qgs"))
    readable = True
except xmlio.XmlError:
    readable = False
check(readable, "conflict: the working file is a valid project (no conflict markers)")
check(gitutil.is_conflicted(repo, os.path.join(repo, "project.qgs")), "conflict: stages available for the window")
stages = [gitutil.stage(repo, os.path.join(repo, "project.qgs"), number) for number in (1, 2, 3)]
check(all(stages), "conflict: base / ours / theirs read from the index")

# ---- rebase: "mine" is my commit even though git calls it "theirs" -------------- #
repo, _report = setup("view")
git(repo, "pull", "-q", "--rebase", "origin", "main", check_rc=False)
status = git(repo, "status", "--porcelain")
check("UU" not in status, "rebase: merged silently ({})".format(status or "clean"))
root = xmlio.read_file(os.path.join(repo, "project.qgs")).root
xmin = root.find("mapcanvas").find("extent").findtext("xmin")
check(xmin == "1", "rebase: my extent kept (xmin={})".format(xmin))

print("\n{} failure(s)".format(len(failures)))
sys.exit(1 if failures else 0)
