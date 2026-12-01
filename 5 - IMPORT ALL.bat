@echo off
cd /d "%~dp0"
py ytmusic_playlist_importer.py import --all
pause
