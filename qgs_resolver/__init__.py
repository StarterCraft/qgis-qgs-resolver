"""QGS Resolver: merge and compare QGIS projects kept in git.

The package is both a QGIS plugin (classFactory) and an external tool
(``python -m qgs_resolver``, used by git as merge driver / mergetool / difftool).
Nothing QGIS-specific is imported here, so the external tool starts fast.
"""

__version__ = "0.1.0-alpha"


def classFactory(iface):  # pylint: disable=invalid-name
    from .plugin import ResolverPlugin
    return ResolverPlugin(iface)
