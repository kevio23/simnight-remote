"""SimNight Remote: the small app friends run on their own sim rig at home.

It reads iRacing's official telemetry SDK for the friend's own car only and
sends live data and finished laps OUT over HTTPS to the host's viewer service.
It listens on no port, so nothing can connect to the friend's PC through it.
"""
VERSION = "0.1.0"
