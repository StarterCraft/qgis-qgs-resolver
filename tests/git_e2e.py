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
    # QGIS writes <project>_attachments.zip next to a .qgs; it changes on every save
    with open(os.path.join(repo, "project_attachments.zip"), "wb") as handle:
        handle.write(b"PK attachments of " + name.encode())
    git(repo, "add", "project.qgs", "project_attachments.zip")
    git(repo, "commit", "-q", "-m", message)


# what "git lfs track *.zip" writes (filter=lfs left out: git-lfs may not be installed here)
LFS_LIKE_RULE = "*.zip -text merge=binary\n"


def write_settings(**values):
    with open(os.path.join(CONFIG, "settings.json"), "w", encoding="utf-8") as handle:
        json.dump(dict({"driver_gui": False}, **values), handle)


def setup(scenario, install_first=True, extra_rules=""):
    cloud = tempfile.mkdtemp()
    git(cloud, "init", "-q", "--bare")
    repo = tempfile.mkdtemp()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    with open(os.path.join(repo, ".gitattributes"), "w", encoding="utf-8") as handle:
        handle.write(LFS_LIKE_RULE + extra_rules)
    report = gitutil.install(repo) if install_first else []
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
with open(os.path.join(repo, "project_attachments.zip"), "rb") as handle:
    attachments = handle.read()
check(attachments == b"PK attachments of mine", "attachments: mine kept despite the *.zip rule ({})".format(attachments))

# ---- conflict made before the install, re-merged with checkout -m --------------- #
# (merge=binary on .qgs stands for a text merge that fails, as on real projects)
repo, _report = setup("clean", install_first=False, extra_rules="*.qgs merge=binary\n")
git(repo, "pull", "-q", "--no-rebase", "--no-edit", "origin", "main", check_rc=False)
status = git(repo, "status", "--porcelain")
check("UU project.qgs" in status and "UU project_attachments.zip" in status,
      "no driver: both files conflict ({})".format(status))
gitutil.install(repo)
write_settings(auxiliary="cloud")
git(repo, "checkout", "-m", "--", "project.qgs", "project_attachments.zip", check_rc=False)
write_settings()
try:
    names = layer_names(os.path.join(repo, "project.qgs"))
except xmlio.XmlError:
    names = []
check(names == ["Rivers (main)", "buildings", "parks", "roads"], "checkout -m: project re-merged by the driver")
with open(os.path.join(repo, "project_attachments.zip"), "rb") as handle:
    attachments = handle.read()
check(attachments == b"PK attachments of cloud", "checkout -m: attachments per setting ({})".format(attachments))
git(repo, "add", ".gitattributes", "project.qgs", "project_attachments.zip")
git(repo, "commit", "-q", "--no-edit")
check(git(repo, "status", "--porcelain") == "", "checkout -m: merge committed")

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

# ---- nested attributes file overriding ours (K3_GIS/.GITATTRIBUTES) -------------- #
def new_repo():
    repo = tempfile.mkdtemp()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    return repo


repo = new_repo()
os.makedirs(os.path.join(repo, "gis", "deep"))
with open(os.path.join(repo, ".gitattributes"), "w", encoding="utf-8") as handle:
    handle.write(LFS_LIKE_RULE)
with open(os.path.join(repo, "gis", ".GITATTRIBUTES"), "wb") as handle:
    handle.write(b"*.zip -text merge=binary\r\n")
with open(os.path.join(repo, "gis", "deep", ".gitattributes"), "w", encoding="utf-8") as handle:
    handle.write("*.qgs merge=binary\n")
for name in ("gis/p.qgs", "gis/p_attachments.zip", "gis/deep/q.qgs", "top_attachments.zip"):
    with open(os.path.join(repo, *name.split("/")), "wb") as handle:
        handle.write(b"x")
report = gitutil.install(repo)
values = gitutil.merge_attributes(repo, ["gis/p.qgs", "gis/p_attachments.zip", "gis/deep/q.qgs",
                                         "top_attachments.zip", "gis/new/x_attachments.zip"])
check(all(value == gitutil.expected_driver(path) for path, value in values.items()),
      "nested attributes: our drivers win everywhere ({})".format(values))
with open(os.path.join(repo, "gis", ".GITATTRIBUTES"), "rb") as handle:
    nested = handle.read()
check(nested.startswith(b"*.zip -text merge=binary\r\n") and nested.count(b"\n") == nested.count(b"\r\n"),
      "nested attributes: rule appended, CRLF kept")
check(any("GITATTRIBUTES is not named" in line for line in report), "nested attributes: upper-case name reported")
check(not any("overrides" in line for line in report), "nested attributes: nothing left overridden")

# ---- .qgz kept in Git LFS: the driver gets pointers ---------------------------- #
def qgz_bytes(scenario, name):
    import io
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        with open(os.path.join(DATA, scenario, name + ".qgs"), "rb") as handle:
            archive.writestr("project.qgs", handle.read())
        archive.writestr("project.qgd", name.encode())
    return buffer.getvalue()


def commit_qgz(repo, name, message):
    with open(os.path.join(repo, "project.qgz"), "wb") as handle:
        handle.write(qgz_bytes("clean", name))
    git(repo, "add", "project.qgz")
    git(repo, "commit", "-q", "-m", message)


try:
    lfs_available = bool(git(tempfile.gettempdir(), "lfs", "version"))
except gitutil.GitError:
    lfs_available = False
if not lfs_available:
    print("skip .qgz in Git LFS: git-lfs is not installed")
else:
    repo = new_repo()
    git(repo, "lfs", "install", "--local")
    with open(os.path.join(repo, ".gitattributes"), "w", encoding="utf-8") as handle:
        handle.write("*.qgz filter=lfs diff=lfs merge=lfs -text\n")
    gitutil.install(repo)
    git(repo, "add", ".gitattributes")
    commit_qgz(repo, "base", "base")
    git(repo, "checkout", "-q", "-b", "cloud")
    commit_qgz(repo, "cloud", "cloud change")
    git(repo, "checkout", "-q", "main")
    commit_qgz(repo, "mine", "my change")
    check(gitutil.is_lfs_pointer(git(repo, "cat-file", "-p", "HEAD:project.qgz").encode()), "lfs: the index holds a pointer")
    git(repo, "merge", "-q", "--no-edit", "cloud", check_rc=False)
    status = git(repo, "status", "--porcelain")
    check("UU" not in status, "lfs: .qgz merged silently ({})".format(status or "clean"))
    merged_blob = gitutil.run_git(["cat-file", "-p", "HEAD:project.qgz"], cwd=repo, binary=True)
    check(gitutil.is_lfs_pointer(merged_blob), "lfs: the merge result is committed as a pointer")
    try:
        names = layer_names(os.path.join(repo, "project.qgz"))
    except xmlio.XmlError:
        names = []
    check(names == ["Rivers (main)", "buildings", "parks", "roads"], "lfs: both sides in the working file")
    check("<maplayer" in git(repo, "diff", "HEAD~1", "HEAD", "--", "project.qgz"),
          "lfs: git diff shows the XML of committed versions")

print("\n{} failure(s)".format(len(failures)))
sys.exit(1 if failures else 0)
