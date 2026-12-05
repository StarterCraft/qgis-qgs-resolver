"""Developer tool: list the tr("...") strings of the package missing from the Russian dictionary.

    python scripts/check_translations.py
"""
import ast
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from qgs_resolver.core.i18n import _RU  # noqa: E402

missing = []
for path in sorted(glob.glob(os.path.join(ROOT, "qgs_resolver", "**", "*.py"), recursive=True)):
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr" and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            text = node.args[0].value
            if text not in _RU and text not in missing:
                missing.append(text)
for text in missing:
    print(repr(text))
print("{} missing".format(len(missing)), file=sys.stderr)
sys.exit(1 if missing else 0)
