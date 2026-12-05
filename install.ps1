# Links the plugin into a QGIS profile (directory junction), so edits in the repo are live
# after a plugin reload or a QGIS restart. With -Git, also sets up git for all your repositories
# (merge driver, mergetool, difftool, global .gitattributes), using the Python of QGIS.
#
#   .\install.ps1                         # QGIS4, profile "default"
#   .\install.ps1 -Git                    # + git integration for all repositories
#   .\install.ps1 -QgisDir QGIS3          # QGIS 3.40+
#   .\install.ps1 -Profile work
#   .\install.ps1 -Uninstall
param(
    [string]$QgisDir = "QGIS4",
    [string]$Profile = "default",
    [string]$QgisRoot = "",
    [switch]$Git,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "qgs_resolver"
$plugins = Join-Path $env:APPDATA "QGIS\$QgisDir\profiles\$Profile\python\plugins"
$dst = Join-Path $plugins "qgs_resolver"

if ($Uninstall) {
    if (Test-Path $dst) {
        # Removing a junction removes only the link, never the repo files.
        (Get-Item $dst).Delete()
        Write-Host "Removed link $dst"
    }
    Write-Host "Git settings are kept: remove them with 'git config --global --remove-section merge.qgs' (and merge.qgs-attachments, mergetool.qgs, difftool.qgs, diff.qgs)."
    return
}
New-Item -ItemType Directory -Force $plugins | Out-Null
if (Test-Path $dst) {
    $item = Get-Item $dst
    if ($item.LinkType -ne "Junction") { throw "$dst exists and is not a link; remove it manually." }
    $item.Delete()
}
New-Item -ItemType Junction -Path $dst -Target $src | Out-Null
Write-Host "Linked $dst -> $src"
Write-Host "Start QGIS, then Plugins > Manage and Install Plugins > Installed > enable 'QGS Resolver' (experimental)."

if ($Git) {
    if (-not $QgisRoot) {
        $found = Get-ChildItem "C:\Program Files" -Directory -Filter "QGIS 4*" -ErrorAction SilentlyContinue |
            Sort-Object { [version]($_.Name -replace '[^0-9.]', '') } | Select-Object -Last 1
        if (-not $found) { throw "QGIS 4 not found in C:\Program Files: pass -QgisRoot 'C:\Program Files\QGIS x.y.z'." }
        $QgisRoot = $found.FullName
    }
    $python = Join-Path $QgisRoot "bin\python-qgis.bat"
    if (-not (Test-Path $python)) { throw "$python not found." }
    $env:PYTHONPATH = "$PSScriptRoot;$env:PYTHONPATH"
    $env:QGS_RESOLVER_PATH = $env:PATH     # o4w_env.bat replaces PATH: let the tool still find git
    & $python -m qgs_resolver install
    if ($LASTEXITCODE -ne 0) { throw "git integration failed." }
}
