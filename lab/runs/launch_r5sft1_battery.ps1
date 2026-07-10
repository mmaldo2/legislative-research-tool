$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
$env:PYTHONPATH = "C:\Users\marcu\legislative-research-tool"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "C:\Users\marcu\legislative-research-tool"
$base = "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/sampler_weights"
& .\.venv\Scripts\python.exe -m lab.experiments.probe_calibration_run checkpoint-probe "$base/r5sft1-ep1" r5sft1-ep1 *>> lab\runs\r5sft1_battery.log
& .\.venv\Scripts\python.exe -m lab.experiments.probe_calibration_run checkpoint-probe "$base/r5sft1-ep2" r5sft1-ep2 *>> lab\runs\r5sft1_battery.log
& .\.venv\Scripts\python.exe -m lab.experiments.probe_calibration_run checkpoint-probe "$base/r5sft1-ep3" r5sft1-ep3 *>> lab\runs\r5sft1_battery.log
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v2b-ep2 *>> lab\runs\r5sft1_battery.log
& .\.venv\Scripts\python.exe -m lab.experiments.r5brief_run v2b-ep3 *>> lab\runs\r5sft1_battery.log
"BATTERY_EXIT=$LASTEXITCODE" | Out-File -Append -Encoding utf8 lab\runs\r5sft1_battery.log
