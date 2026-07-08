$env:PYTHONPATH = "."
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
Set-Location "C:\Users\marcu\legislative-research-tool"
$base = "tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights"
foreach ($ep in 1, 2, 3, 4) {
    & ".\.venv\Scripts\python.exe" -u -m lab.experiments.gate_run probe "$base/r4sft0-ep$ep" "r4sft0-ep$ep" *>> "lab\runs\round4_r4probe.log"
}
