@echo off
cd /d "%~dp0"
echo Log in to SellerFuse in the window that opens and tick "Remember me". It closes by itself when you are in.
python sellerfuse.py --login
pause
