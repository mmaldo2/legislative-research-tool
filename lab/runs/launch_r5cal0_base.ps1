# Detached launcher: r5cal0 BASE arms (REV 5.1 §2 order — trained arms only after the
# margin addendum). Survives the session; poll lab/runs/r5cal0_base.log.
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
& .\.venv\Scripts\python.exe -m lab.experiments.probe_calibration_run base *>> lab\runs\r5cal0_base.log
"EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5cal0_base.log
