# Unpacks SimNight-voice.zip (from the voice-1 release) into %LOCALAPPDATA%\SimNightRemote\voice
# after checking each model against the fingerprints that came with this app.
# To undo: delete that folder. The coach then uses Windows' basic voice.
param([string]$Zip)
$ErrorActionPreference = "Stop"
$home1 = Join-Path $env:LOCALAPPDATA "SimNightRemote"
$to = Join-Path $home1 "voice"
if (-not $Zip) {
    $downloads = (New-Object -ComObject Shell.Application).NameSpace("shell:Downloads").Self.Path
    $Zip = @($PSScriptRoot, $downloads) | Where-Object { $_ } |
        ForEach-Object { Get-ChildItem $_ -Filter "SimNight-voice*.zip" -ErrorAction SilentlyContinue } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Zip -or -not (Test-Path $Zip)) {
    Write-Host "SimNight-voice.zip isn't in your Downloads folder yet. Download it from the voice-1 release, then run this again."
    exit 1
}
if (Get-Process SimNightRemote -ErrorAction SilentlyContinue) {
    Write-Host "Close SimNight Remote first, then run this again."
    exit 1
}
New-Item -ItemType Directory -Force $home1 | Out-Null
$new = Join-Path $home1 "voice-new"
if (Test-Path $new) { Remove-Item $new -Recurse -Force }
Write-Host "Unpacking $Zip (about 190 MB, give it a minute)..."
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($Zip, $new)
foreach ($line in Get-Content (Join-Path $PSScriptRoot "voice-pack.sha256")) {
    if (-not $line.Trim()) { continue }
    $want, $name = $line -split "\s+", 2
    $file = Join-Path $new $name
    if (-not (Test-Path $file) -or (Get-FileHash $file -Algorithm SHA256).Hash -ne $want) {
        Remove-Item $new -Recurse -Force
        Write-Host "$name doesn't match what it should be, so nothing was installed. Download SimNight-voice.zip again."
        exit 1
    }
}
if (Test-Path $to) { Remove-Item $to -Recurse -Force }
Move-Item $new $to
Write-Host "Done. Start SimNight Remote and switch the coach on to hear your coach."
Write-Host "You can delete SimNight-voice.zip now."
