param([Parameter(Mandatory)][string]$CacheDir)
$ErrorActionPreference = 'Stop'
$archive = Join-Path $CacheDir 'webview2.nupkg'
$package = 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3719.77/microsoft.web.webview2.1.0.3719.77.nupkg'
if (-not (Test-Path -LiteralPath $archive)) { Invoke-WebRequest -UseBasicParsing -Uri $package -OutFile $archive }
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne '2F6BE3A10A1A8D6D1FDE986AF4131DAB344F8181FFFE75590824E0F4B037ED73') { throw 'WebView2 SDK 文件校验失败' }
$bundle = Join-Path $CacheDir 'native-host'
New-Item -ItemType Directory -Force -Path $bundle | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($archive)
try {
    foreach ($member in @('lib/net462/Microsoft.Web.WebView2.Core.dll', 'lib/net462/Microsoft.Web.WebView2.WinForms.dll', 'runtimes/win-x64/native/WebView2Loader.dll', 'LICENSE.txt')) {
        $entry = $zip.GetEntry($member)
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,(Join-Path $bundle $entry.Name),$true)
    }
} finally { $zip.Dispose() }
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$dest = Join-Path $bundle 'InfiniteToken.Window.exe'
$icon = Join-Path (Split-Path -Parent $PSScriptRoot) 'icon.ico'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$dest" "/win32icon:$icon" "/win32manifest:$(Join-Path $PSScriptRoot 'app.manifest')" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll "/reference:$(Join-Path $bundle 'Microsoft.Web.WebView2.Core.dll')" "/reference:$(Join-Path $bundle 'Microsoft.Web.WebView2.WinForms.dll')" (Join-Path $PSScriptRoot 'Window.cs')
if ($LASTEXITCODE -ne 0) { throw '桌面窗口编译失败' }
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$(Join-Path $bundle 'InfiniteToken.Update.exe')" /reference:System.Web.Extensions.dll (Join-Path $PSScriptRoot 'UpdateWorker.cs')
if ($LASTEXITCODE -ne 0) { throw '更新程序编译失败' }
