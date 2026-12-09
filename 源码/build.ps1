param([string]$Python = "python", [string]$CacheDir)
$ErrorActionPreference = "Stop"
$sourceDir = $PSScriptRoot
$releaseDir = Split-Path -Parent $sourceDir
$cache = if ($CacheDir) { [IO.Path]::GetFullPath($CacheDir) } else { Join-Path $releaseDir '构建缓存' }
$env:PYINSTALLER_CONFIG_DIR = Join-Path $cache 'pyinstaller-config'
New-Item -ItemType Directory -Force -Path $cache | Out-Null
Push-Location $sourceDir
try {
    & $Python -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw '用量与计价回归失败' }
    $assets = (Join-Path $sourceDir 'web') + ';web'
    & (Join-Path $sourceDir 'desktop/build-host.ps1') -CacheDir $cache
    $hostAssets = (Join-Path $cache 'native-host') + ';native-host'
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed --noupx --name 'Infinite Token' --icon (Join-Path $sourceDir 'icon.ico') --version-file (Join-Path $sourceDir 'version.txt') --collect-all zstandard --add-data $assets --add-data $hostAssets --distpath $releaseDir --workpath (Join-Path $cache '打包') --specpath $cache (Join-Path $sourceDir 'app.py')
    if ($LASTEXITCODE -ne 0) { throw 'Windows程序打包失败' }
} finally {
    Pop-Location
}

