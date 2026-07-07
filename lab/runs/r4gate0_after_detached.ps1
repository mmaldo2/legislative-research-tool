$env:PYTHONPATH = "."
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
Set-Location "C:\Users\marcu\legislative-research-tool"
& ".\.venv\Scripts\python.exe" -u -m lab.experiments.gate_run after "tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights/r4sft0-ep2" "r4sft0-ep2" *>> "lab\runs\round4_r4gate0_after.log"
