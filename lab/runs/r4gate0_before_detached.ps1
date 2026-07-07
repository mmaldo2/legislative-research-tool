$env:PYTHONPATH = "."
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
Set-Location "C:\Users\marcu\legislative-research-tool"
& ".\.venv\Scripts\python.exe" -u -m lab.experiments.gate_run before *>> "lab\runs\round4_r4gate0_before.log"
