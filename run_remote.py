"""Entry point for the packaged SimNightRemote.exe (PyInstaller)."""
import sys

from simnight_remote.app import run

if __name__ == "__main__":
    sys.exit(run())
