# Agent Instructions

Read `CLAUDE.md` for the project's commands, conventions, architecture, and environment guidance.

## Windows Shell Execution

- This workspace runs on Windows. A bare `bash` command resolves to
  `C:\Windows\System32\bash.exe`, the WSL launcher, and sandboxed Codex processes may receive
  `Wsl/.../E_ACCESSDENIED` when it tries to access the WSL service.
- When a skill or helper requires Bash, invoke
  `C:\Program Files\Git\bin\bash.exe` explicitly. Git Bash is installed and verified working.
- Prefer native PowerShell for ordinary workspace commands. Do not retry the WSL launcher or
  conclude that Bash or Node is unavailable when this specific WSL service error occurs.
