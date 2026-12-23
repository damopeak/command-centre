@echo off
cd /d "%~dp0"
echo Log in to Source2Store in the window that opens. It closes by itself once your parcels show.
python source2store.py --login
pause
