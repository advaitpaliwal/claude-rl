#!/usr/bin/env bash
set -euo pipefail

HOOK_TARGET="${HOME}/.claude/hooks/claude_rl.py"

python3 - <<'PY'
import json
from pathlib import Path

claude_dir = Path.home() / ".claude"
settings_path = claude_dir / "settings.json"
claude_md_path = claude_dir / "CLAUDE.md"
hook_command = "uv run ~/.claude/hooks/claude_rl.py"
managed_start = "<!-- claude-rl:start -->"
managed_end = "<!-- claude-rl:end -->"

if settings_path.exists():
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    hooks = settings.get("hooks", {})
    for event in ("UserPromptSubmit", "Stop"):
        entries = hooks.get(event, [])
        kept = []
        for entry in entries:
            new_hooks = [hook for hook in entry.get("hooks", []) if hook.get("command") != hook_command]
            if new_hooks:
                entry = dict(entry)
                entry["hooks"] = new_hooks
                kept.append(entry)
        if kept:
            hooks[event] = kept
        elif event in hooks:
            del hooks[event]
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

if claude_md_path.exists():
    content = claude_md_path.read_text(encoding="utf-8")
    if managed_start in content and managed_end in content:
        start = content.index(managed_start)
        end = content.index(managed_end) + len(managed_end)
        content = (content[:start].rstrip() + "\n\n" + content[end:].lstrip()).rstrip() + "\n"
        claude_md_path.write_text(content, encoding="utf-8")
PY

rm -f "${HOOK_TARGET}"
echo "claude-rl uninstalled"
