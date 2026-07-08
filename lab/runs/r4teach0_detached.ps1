# Round 4 teacher-corpus DETACHED launcher (session-independent: the in-session background
# tasks were reaped twice; a 12h run must outlive the session). Resume-safe to re-run.
$env:PYTHONPATH = "."
Set-Location "C:\Users\marcu\legislative-research-tool"
& ".\.venv\Scripts\python.exe" -u -m lab.experiments.teacher_corpus_run *>> "lab\runs\round4_r4teach0_run.log"
