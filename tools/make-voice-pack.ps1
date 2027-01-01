# Used by the GitHub build only. Puts the voice pack in -Out: from our own voice-1
# release if it exists, otherwise from the sherpa-onnx project's official releases.
# Every model is checked against voice-pack.sha256 either way.
param([Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = "Stop"
$tmp = Join-Path $env:RUNNER_TEMP "voice-get"
New-Item -ItemType Directory -Force $tmp, $Out | Out-Null
gh release download voice-1 --repo $env:GITHUB_REPOSITORY --pattern SimNight-voice.zip --dir $tmp --clobber 2>$null
if ($LASTEXITCODE -eq 0) {
    Expand-Archive (Join-Path $tmp "SimNight-voice.zip") $Out -Force
} else {
    $from = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
    foreach ($u in "tts-models/sherpa-onnx-supertonic-tts-int8-2026-03-06", "asr-models/sherpa-onnx-moonshine-tiny-en-int8") {
        $f = Join-Path $tmp "$(Split-Path $u -Leaf).tar.bz2"
        curl.exe -sSfL --retry 3 -o $f "$from/$u.tar.bz2"
        if ($LASTEXITCODE -ne 0) { throw "download failed: $u" }
        python -c "import sys,tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2], filter='data')" $f $tmp
        if ($LASTEXITCODE -ne 0) { throw "unpacking failed: $u" }
    }
    Copy-Item -Recurse (Join-Path $tmp "sherpa-onnx-supertonic-tts-int8-2026-03-06") (Join-Path $Out "speak")
    $l = Join-Path $tmp "sherpa-onnx-moonshine-tiny-en-int8"
    Remove-Item -Recurse (Join-Path $l "test_wavs")
    Copy-Item -Recurse $l (Join-Path $Out "listen")
}
$global:LASTEXITCODE = 0
foreach ($line in Get-Content (Join-Path $PSScriptRoot "../voice-pack.sha256")) {
    $want, $name = $line -split "\s+", 2
    if ((Get-FileHash (Join-Path $Out $name) -Algorithm SHA256).Hash -ne $want) { throw "$name doesn't match its fingerprint" }
}
Write-Host "voice pack checked"
