# Detached launcher: r5cal0 TRAINED arms (r4sft0-ep2; REV 5.1 §2 — launched only after the
# margin addendum fc372c8 was committed + stamped). Poll lab/runs/r5cal0_trained.log.
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.probe_calibration_run trained *>> lab\runs\r5cal0_trained.log
"EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5cal0_trained.log
