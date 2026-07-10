$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v1 *>> lab\runs\r5brief0.log
"V1_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5brief0.log
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v2ep1 *>> lab\runs\r5brief0.log
"V2EP1_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5brief0.log
