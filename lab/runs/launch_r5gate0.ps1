$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.r5gate_run base *>> lab\runs\r5gate0.log
"BASE_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5gate0.log
& .\.venv\Scripts\python.exe -m lab.experiments.r5gate_run trained *>> lab\runs\r5gate0.log
"TRAINED_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5gate0.log
