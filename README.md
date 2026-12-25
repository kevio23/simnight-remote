# SimNight Remote: race on the host's leaderboard from home

This small app runs on your own sim PC while you drive iRacing. It sends your laps and live data to the host's leaderboard, so friends can watch you live and your times go on the board.

## What it does and doesn't do

- It reads iRacing only through iRacing's **official telemetry SDK**, and only for **your own car**. Other cars in your session are ignored and never sent.
- It sends small messages **out** over HTTPS to the host's leaderboard address and nothing else: a live update about every 3 seconds, and each lap when you finish it, with the lap's telemetry trace (time, speed, throttle, brake, gear, steering and your car's position round the track, about 50 KB a lap) so the host's screens can compare you corner by corner. Every 10 seconds it also fetches the leaderboard for its rig window (the same board the viewer page shows).
- It **listens on no port**, so nothing on the internet can connect to your PC through it. You don't need to change your router or firewall.
- It never asks for your iRacing login. It doesn't read iRacing's memory, change anything in iRacing, or update itself.
- It runs at below-normal priority so it never takes time from iRacing. If your internet drops, it keeps quiet and tries again.
- No admin rights needed.

## Which laps count

Only **clean laps on an unchanged iRacing setup** count:
- the session's fixed setup, or one of iRacing's own setups (or the default baseline setup, unless the host has turned that off), **not changed in the garage**. Adjustments from the cockpit while driving (brake bias, traction control and so on) are fine.
- no incidents, all four wheels on track, no pit road, a full flying lap.

The leaderboard also checks each lap against your live data (it has to see you drive the whole lap), and that the sector times and speed trace make sense. A lap that's much faster than the current record waits for the host's OK.

## Download

Get `SimNightRemote-windows.zip` from this repo's [Releases](../../releases) page (the latest one). Don't run copies sent around by anyone else: download it here.

**Check the download (optional).** Each release lists a `SHA256SUMS.txt`. In PowerShell, in the folder with the zip:

```powershell
Get-FileHash .\SimNightRemote-windows.zip
```

The long code must match the one in `SHA256SUMS.txt`. If you have the GitHub CLI, you can also prove the zip was built by this repo's GitHub Actions, from the code you can read here:

```powershell
gh attestation verify .\SimNightRemote-windows.zip -R <this repo's owner>/<this repo's name>
```

## Set up (once)

1. Unzip `SimNightRemote-windows.zip` somewhere permanent, for example `Documents\SimNightRemote`.
2. Optional: check the download (see above).
3. Double-click `SimNightRemote.exe`. Windows may say "Windows protected your PC" because the app isn't signed: click **More info → Run anyway**.
4. Paste the **leaderboard address** the host gave you (it starts with `https://`).
5. Paste your **driver key** (it starts with `snr_`). It doesn't show as you paste. It's saved in Windows Credential Manager, not in a file. Don't share it: it's what lets the leaderboard know it's you.
6. The window says **Driving as: your name**. Leave it open while you race.
7. The app asks once whether to **open by itself whenever iRacing starts**. Type `y` for yes or `n` for no.

Your key is locked to the iRacing account you first drive with, so it won't work for anyone else. If you change iRacing account, ask the host for a new key. The app never sends your iRacing customer number, only a scrambled fingerprint of it.

## The rig window (second monitor)

The app opens a window with your current lap, live gap to your best this session, last lap, speed and gear, and whether this lap will count. Next to it is the host's leaderboard for the track you're on, with you highlighted. Drag it onto your second monitor and press **F11** for full screen (**Esc** to leave). Press **T** to switch the board between Tonight and All time. Press **H** for **head to head**: you and the other drivers on your track and class side by side (best and last laps, gaps, averages, sectors, all-time PBs) and where the time is, sector by sector and corner by corner. The window remembers where you put it. It's just a window: it opens no network port. The leaderboard refreshes every 10 seconds. Don't want it? Start the app with `--no-window`.

## Every race night

If you said yes to auto-start, just start iRacing: the app opens by itself. Otherwise double-click `SimNightRemote.exe`, then start iRacing. Each lap shows up in the window as "sent to the leaderboard" or "not counted" with the reason.

## Start with iRacing (optional)

- **Turn on:** `SimNightRemote.exe --autostart on`
- **Turn off:** `SimNightRemote.exe --autostart off`, or in Windows under Settings > Apps > Startup.

It adds a small helper, `SimNightAutoStart.exe`, that starts when you sign in to Windows and checks the list of running program names every 5 seconds. When iRacing appears, it opens the app once. It uses no network, never touches iRacing and needs no admin rights. It's copied to `%LOCALAPPDATA%\SimNightRemote\autostart`, with one entry for your Windows user under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`. After downloading a new version, open it once and auto-start switches to it.

## Change or remove

- **New key from the host:** `SimNightRemote.exe --replace-key`
- **Remove your key from this PC:** `SimNightRemote.exe --forget-key` (or in PowerShell: `cmdkey /delete:SimNight/RemoteDriverKey`)
- **Different leaderboard address:** `SimNightRemote.exe --url https://...`
- **Uninstall:** run `--autostart off` and `--forget-key`, then delete the folder and `%LOCALAPPDATA%\SimNightRemote`.
- **Try it without iRacing:** `SimNightRemote.exe --demo --dry-run --seconds 30` prints what it would send and sends nothing.

## What's in this repo

Only the friends' app. It holds no keys, passwords, addresses or personal details. The host's leaderboard address and your key come from the host privately and are never part of this code. The app reads iRacing with [pyirsdk](https://pypi.org/project/pyirsdk/) (iRacing's official telemetry SDK) and sends with [aiohttp](https://pypi.org/project/aiohttp/), both pinned to exact versions in `requirements.txt`.
