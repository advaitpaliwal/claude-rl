# claude-rl

Hook-driven reinforcement loop for Claude Code:

- runs on every prompt
- detects corrective or negative feedback locally
- writes per-project `LEARNINGS.md`
- updates immediately for severe feedback
- updates on `Stop` for normal corrective feedback

## Install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/advaitpaliwal/claude-rl/main/scripts/install.sh)
```

## Uninstall

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/advaitpaliwal/claude-rl/main/scripts/uninstall.sh)
```

## What it changes

- installs the hook to `~/.claude/hooks/claude_rl.py`
- adds `UserPromptSubmit` and `Stop` hook entries in `~/.claude/settings.json`
- adds a managed learnings block to `~/.claude/CLAUDE.md`
- creates `~/.claude/LEARNINGS.md` if missing

## Files

- `hooks/project_learnings.py`
- `scripts/install.sh`
- `scripts/uninstall.sh`
- `examples/settings.json`
- `examples/CLAUDE.md`

## Runtime behavior

- global learnings: `~/.claude/LEARNINGS.md`
- project learnings: `./LEARNINGS.md`
- local project learnings override global learnings
- raw event state is stored in `./.claude/learnings/`

## Notes

- the local classifier runs on every prompt
- the stronger Claude model is only used to rewrite `LEARNINGS.md`
- severe feedback rewrites before the current response
- normal feedback rewrites after the current response
