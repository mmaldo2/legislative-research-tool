$env:PYTHONPATH = "."
$env:TINKER_API_KEY = [Environment]::GetEnvironmentVariable("TINKER_API_KEY", "User")
Set-Location "C:\Users\marcu\legislative-research-tool"
& ".\.venv\Scripts\python.exe" -u -c "from lab.experiments.tinker_runs import run_sft; run_sft(['lab/runs/corpus_manifest_r4teach0.json','lab/runs/corpus_manifest_r4teach1.json'], epochs=4, cap_usd=35.0, run_name='r4sft0')" *>> "lab\runs\round4_r4sft0.log"
