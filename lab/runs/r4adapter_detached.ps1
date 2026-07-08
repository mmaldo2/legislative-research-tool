$env:PYTHONPATH = "."
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
Set-Location "C:\Users\marcu\legislative-research-tool"
& ".\.venv\Scripts\python.exe" -u "C:\Users\marcu\.claude\jobs\c6bb3171\tmp\r4adapter_export.py" *>> "lab\runs\round4_adapter_export.log"
