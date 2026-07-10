$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v2b-ep2 *>> lab\runs\r5brief1.log
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v2b-ep3 *>> lab\runs\r5brief1.log
"BRIEF1_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5brief1.log
