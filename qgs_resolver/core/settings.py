"""User settings, shared by the QGIS plugin and the external tool (one JSON file)."""

import json
import os
import sys

DEFAULTS = {
    "extent": "mine",        # map extent: mine | cloud | merge
    "visibility": "mine",    # layer check boxes and expanded state: mine | cloud | merge
    "other": "ask",          # any other conflict: ask | mine | cloud
    "silent": True,          # nothing to ask -> write the result without showing the window
    "driver_gui": True,      # git merge driver: open the window when a decision is needed
    "repair": True,          # fix references to removed layers, duplicated tree nodes...
    "auxiliary": "mine",     # .qgz auxiliary storage (.qgd) and attachments: mine | cloud
    "language": "auto",      # auto | en | ru
    "appearance": "qgis",    # window started by git: qgis (the interface theme saved by the plugin) | system
}
CHOICES = {
    "extent": ("mine", "cloud", "merge"),
    "visibility": ("mine", "cloud", "merge"),
    "other": ("ask", "mine", "cloud"),
    "auxiliary": ("mine", "cloud"),
    "language": ("auto", "en", "ru"),
    "appearance": ("qgis", "system"),
}


def config_dir():
    override = os.environ.get("QGS_RESOLVER_CONFIG")
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "qgs-resolver")


def settings_path():
    return os.path.join(config_dir(), "settings.json")


def load():
    settings = dict(DEFAULTS)
    try:
        with open(settings_path(), encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        stored = {}
    for key, value in stored.items():
        if key in DEFAULTS and type(value) is type(DEFAULTS[key]):
            if key not in CHOICES or value in CHOICES[key]:
                settings[key] = value
    return settings


def save(settings):
    os.makedirs(config_dir(), exist_ok=True)
    data = {key: settings.get(key, value) for key, value in DEFAULTS.items()}
    with open(settings_path(), "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
