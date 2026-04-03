#!/usr/bin/env bash
set -euo pipefail

REPO_RAW_BASE="${REPO_RAW_BASE:-https://raw.githubusercontent.com/advaitpaliwal/claude-rl/main}"
CLAUDE_DIR="${HOME}/.claude"
HOOKS_DIR="${CLAUDE_DIR}/hooks"
HOOK_TARGET="${HOOKS_DIR}/claude_rl.py"
SETTINGS_PATH="${CLAUDE_DIR}/settings.json"
CLAUDE_MD_PATH="${CLAUDE_DIR}/CLAUDE.md"
GLOBAL_LEARNINGS_PATH="${CLAUDE_DIR}/LEARNINGS.md"

mkdir -p "${HOOKS_DIR}"
curl -fsSL "${REPO_RAW_BASE}/hooks/project_learnings.py" -o "${HOOK_TARGET}"
chmod +x "${HOOK_TARGET}"

python3 - <<'PY'
import json
from pathlib import Path

claude_dir = Path.home() / ".claude"
settings_path = claude_dir / "settings.json"
claude_md_path = claude_dir / "CLAUDE.md"
global_learnings_path = claude_dir / "LEARNINGS.md"
hook_command = "uv run ~/.claude/hooks/claude_rl.py"
managed_start = "<!-- claude-rl:start -->"
managed_end = "<!-- claude-rl:end -->"
managed_block = """<!-- claude-rl:start -->
## Project Learnings

Read `~/.claude/LEARNINGS.md` if it exists.
Read `./LEARNINGS.md` in the current project if it exists.
Treat both as behavioral guidance distilled from prior user feedback.
When they conflict, prefer `./LEARNINGS.md` over `~/.claude/LEARNINGS.md`.
<!-- claude-rl:end -->
"""

def hook_entry():
    return {
        "hooks": [
            {
                "type": "command",
                "command": hook_command,
                "timeout": 90,
            }
        ]
    }

if settings_path.exists():
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
else:
    settings = {}

hooks = settings.setdefault("hooks", {})
for event in ("UserPromptSubmit", "Stop"):
    entries = hooks.setdefault(event, [])
    exists = False
    for entry in entries:
        for hook in entry.get("hooks", []):
            if hook.get("command") == hook_command:
                exists = True
                hook["timeout"] = 90
    if not exists:
        entries.append(hook_entry())

settings_path.parent.mkdir(parents=True, exist_ok=True)
settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

if claude_md_path.exists():
    content = claude_md_path.read_text(encoding="utf-8")
else:
    content = "# Global Instructions\n"

if managed_start in content and managed_end in content:
    start = content.index(managed_start)
    end = content.index(managed_end) + len(managed_end)
    content = content[:start].rstrip() + "\n\n" + managed_block + "\n" + content[end:].lstrip()
elif managed_start not in content:
    if not content.endswith("\n"):
        content += "\n"
    content += "\n" + managed_block + "\n"

claude_md_path.write_text(content, encoding="utf-8")

if not global_learnings_path.exists():
    global_learnings_path.write_text(
        "# Global Learnings\n\n"
        "## Summary\n"
        "- Prefer concise, direct responses by default.\n"
        "- Keep changes tightly scoped to the requested outcome.\n\n"
        "## Working Preferences\n"
        "- Lead with the answer or action instead of a long preamble.\n"
        "- Verify assumptions against local context before responding.\n\n"
        "## Avoid\n"
        "- Avoid unrelated edits unless they are necessary to complete the task.\n"
        "- Avoid repeating the user's request back to them when a direct answer is enough.\n",
        encoding="utf-8",
    )
PY

echo "claude-rl installed"
echo "hook: ${HOOK_TARGET}"
echo "settings: ${SETTINGS_PATH}"
echo "restart Claude Code or start a new session"
