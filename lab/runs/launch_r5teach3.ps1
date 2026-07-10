$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.round5_corpus_run sonnet-pairwise2 *>> lab\runs\r5teach3.log
"EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5teach3.log
