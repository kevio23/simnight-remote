# Opens the app by itself when iRacing is running. Run through
# "Start With iRacing - ON.bat" / "Start With iRacing - OFF.bat". No admin rights.
#
# ON puts one ordinary shortcut in your Windows Startup folder. At sign-in the app
# opens minimised and waits, doing nothing until you join an iRacing session.
# OFF deletes that shortcut. You can also delete it yourself: press Win+R and
# type shell:startup
param(
    [Parameter(Mandatory)][ValidateSet("SimNight", "SimNightRemote")][string]$App,
    [Parameter(Mandatory)][ValidateSet("On", "Off")][string]$Mode
)
$ErrorActionPreference = "Stop"
$exe = Join-Path $PSScriptRoot "$App.exe"
$link = Join-Path ([Environment]::GetFolderPath("Startup")) "$App (waits for iRacing).lnk"

# Tidy up after SimNight v0.1.48 / SimNight Remote v0.1.7, which used a separate helper program.
$old = Join-Path $env:LOCALAPPDATA "$App\autostart"
Get-Process SimNightAutoStart -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith("$old\", "OrdinalIgnoreCase") } |
    ForEach-Object { $_.Kill(); $_.WaitForExit(5000) | Out-Null }
Remove-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "$App auto-start" -ErrorAction SilentlyContinue
if (Test-Path $old) { Remove-Item $old -Recurse -Force }

if ($Mode -eq "Off") {
    if (Test-Path $link) { Remove-Item $link }
    Write-Host "OFF: $App no longer opens with iRacing. Open $App.exe yourself."
    Write-Host "If $App is open now, it stays open until you close it."
    exit 0
}

if (-not (Test-Path $exe)) {
    Write-Host "$App.exe isn't in this folder, so nothing was changed."
    Write-Host "If Windows Security removed it, look in Windows Security > Virus & threat protection > Protection history."
    exit 1
}
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$s.TargetPath = $exe
$s.Arguments = "--wait"
$s.WorkingDirectory = $PSScriptRoot
$s.WindowStyle = 7      # minimised
$s.Description = "Opens $App when you join an iRacing session"
$s.Save()
Invoke-Item $link       # start waiting now, not only from the next sign-in
Write-Host "ON: $App starts by itself when you join an iRacing session."
Write-Host "It waits minimised on the taskbar from sign-in. You can still open $App.exe yourself at any time."
