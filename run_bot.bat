
@echo off
:loop
python main_bale_v5.py
if exist restart.flag (
    del restart.flag
    timeout /t 2 /nobreak >nul
    goto loop
)