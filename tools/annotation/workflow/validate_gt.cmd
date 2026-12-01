@echo off
chcp 65001 >nul
"D:\皇室战争\.worktrees\plan4-vision-baseline\.venv\Scripts\python.exe" "%~dp0gt_validator.py" "%~dp0ground_truth.csv"
pause
