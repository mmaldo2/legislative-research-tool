$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.round5_corpus_run sonnet *>> lab\runs\r5teach0.log
"EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5teach0.log
