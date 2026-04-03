#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "filelock>=3.16.1",
#   "scikit-learn>=1.5.2",
# ]
# ///

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock


CHILD_ENV = "CLAUDE_LEARNINGS_CHILD"
EXTRACTION_MODEL = os.environ.get("CLAUDE_LEARNINGS_EXTRACTION_MODEL", "opus")
MAX_TRANSCRIPT_MESSAGES = int(os.environ.get("CLAUDE_LEARNINGS_MAX_TRANSCRIPT_MESSAGES", "16"))
MAX_EVENT_COUNT = int(os.environ.get("CLAUDE_LEARNINGS_MAX_EVENT_COUNT", "12"))
MAX_PROMPT_CHARS = int(os.environ.get("CLAUDE_LEARNINGS_MAX_PROMPT_CHARS", "1200"))
CLAUDE_TIMEOUT_SECONDS = int(os.environ.get("CLAUDE_LEARNINGS_TIMEOUT_SECONDS", "90"))
CLASSIFIER_THRESHOLD = float(os.environ.get("CLAUDE_LEARNINGS_CLASSIFIER_THRESHOLD", "0.58"))
SEVERE_THRESHOLD = float(os.environ.get("CLAUDE_LEARNINGS_SEVERE_THRESHOLD", "0.78"))
CLASSIFIER_VERSION = "v1"
_classifier_bundle: tuple[Any, Any] | None = None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.lower() in {"1", "true", "yes", "on"}


def read_stdin_json() -> dict[str, Any] | None:
    raw = sys.stdin.read().strip()
    if not raw:
        return None
    return json.loads(raw)


def get_project_root(payload: dict[str, Any]) -> Path:
    root = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    return Path(root).expanduser().resolve()


def get_paths(project_root: Path) -> dict[str, Path]:
    base = project_root / ".claude" / "learnings"
    return {
        "base": base,
        "lock": base / ".lock",
        "md": project_root / "LEARNINGS.md",
        "events": base / "negative_events.jsonl",
        "pending": base / "pending_events.json",
        "log": base / "hook.log",
    }


def append_log(path: Path, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{utc_now()}] {message}\n")


def classifier_cache_path() -> Path:
    return Path.home() / ".claude" / "hooks" / "cache" / f"feedback_classifier_{CLASSIFIER_VERSION}.joblib"


def training_examples() -> list[tuple[str, int]]:
    return [
        ("thanks, that worked perfectly", 0),
        ("great, ship it", 0),
        ("looks good to me", 0),
        ("can you add tests for this function", 0),
        ("please rename this variable", 0),
        ("explain this code path", 0),
        ("update the docs for this", 0),
        ("can you fix the lint errors", 0),
        ("this is not what I asked for", 1),
        ("stop changing unrelated files", 1),
        ("please be more concise next time", 1),
        ("that explanation was too long", 1),
        ("the fix works but you overexplained it", 1),
        ("don't do that again", 1),
        ("this is frustrating and still broken", 1),
        ("wtf is this output", 1),
        ("you are wrong again", 1),
        ("why did you change files I did not ask for", 1),
        ("not helpful", 1),
        ("you ignored my request", 1),
        ("this still does not work", 1),
        ("be direct and stop padding the answer", 1),
        ("avoid unrelated edits", 1),
        ("that was way too verbose", 1),
        ("this answer is too long", 1),
        ("you missed the point", 1),
        ("i asked for a small change and you changed too much", 1),
        ("please stop overexplaining", 1),
        ("not what i wanted", 1),
        ("you changed unrelated files again", 1),
    ]


def get_classifier_bundle() -> tuple[Any, Any]:
    global _classifier_bundle
    if _classifier_bundle is not None:
        return _classifier_bundle
    from joblib import dump, load
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression

    cache_path = classifier_cache_path()
    if cache_path.exists():
        _classifier_bundle = load(cache_path)
        return _classifier_bundle
    texts = [text for text, _label in training_examples()]
    labels = [label for _text, label in training_examples()]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), lowercase=True, sublinear_tf=True)
    x = vectorizer.fit_transform(texts)
    model = LogisticRegression(max_iter=2000, class_weight="balanced")
    model.fit(x, labels)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    dump((vectorizer, model), cache_path)
    _classifier_bundle = (vectorizer, model)
    return _classifier_bundle


def classify_prompt(prompt: str) -> dict[str, Any]:
    cleaned = " ".join(prompt.split())[:MAX_PROMPT_CHARS]
    lowered = cleaned.lower()
    hard_negative = any(
        phrase in lowered
        for phrase in [
            "not what i asked",
            "stop changing unrelated",
            "be more concise",
            "too long",
            "overexplained",
            "don't do that again",
            "wrong again",
            "frustrating",
            "wtf",
            "not helpful",
            "ignored my request",
            "unrelated files",
            "too verbose",
            "missed the point",
        ]
    )
    severe_negative = any(
        phrase in lowered
        for phrase in [
            "wtf",
            "not what i asked",
            "wrong again",
            "frustrating",
            "still broken",
            "stop changing unrelated",
            "ignored my request",
            "don't do that again",
        ]
    )
    vectorizer, model = get_classifier_bundle()
    x = vectorizer.transform([cleaned])
    negative_probability = float(model.predict_proba(x)[0][1])
    is_negative = hard_negative or negative_probability >= CLASSIFIER_THRESHOLD
    is_severe = severe_negative or negative_probability >= SEVERE_THRESHOLD
    return {
        "label": "NEGATIVE" if is_negative else "NEUTRAL",
        "score": negative_probability,
        "is_negative": is_negative,
        "is_severe": is_severe,
        "reason": "hard_negative_phrase" if hard_negative else "local_ml_classifier",
        "text": cleaned,
    }


def extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return ""


def parse_transcript(path: str | None) -> list[dict[str, str]]:
    if not path:
        return []
    transcript = Path(path).expanduser()
    if not transcript.exists():
        return []
    messages: list[dict[str, str]] = []
    with transcript.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            entry_type = entry.get("type")
            if entry_type not in {"user", "assistant"}:
                continue
            message = entry.get("message", {})
            role = message.get("role") if isinstance(message, dict) else entry_type
            if role not in {"user", "assistant"}:
                role = entry_type
            content = message.get("content") if isinstance(message, dict) else ""
            text = extract_text(content)
            if not text:
                continue
            messages.append(
                {
                    "role": role,
                    "text": text,
                    "timestamp": str(entry.get("timestamp", "")),
                }
            )
    return messages


def render_transcript_excerpt(messages: list[dict[str, str]]) -> str:
    if not messages:
        return "(no transcript messages available)"
    recent = messages[-MAX_TRANSCRIPT_MESSAGES:]
    rendered: list[str] = []
    for message in recent:
        role = message["role"].upper()
        rendered.append(f"{role}: {message['text']}")
    return "\n\n".join(rendered)


def load_existing_markdown(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def append_event(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=True) + "\n")


def load_recent_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows[-MAX_EVENT_COUNT:]


def load_pending_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def write_pending_events(path: Path, events: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(events, ensure_ascii=True, indent=2) + "\n")


def enqueue_pending_event(path: Path, event: dict[str, Any]) -> None:
    pending = load_pending_events(path)
    pending.append(event)
    write_pending_events(path, pending)


def render_events(events: list[dict[str, Any]]) -> str:
    if not events:
        return "(no prior negative events)"
    lines: list[str] = []
    for event in events:
        ts = event.get("timestamp", "")
        prompt = str(event.get("prompt", "")).strip().replace("\n", " ")
        lines.append(f"- {ts}: {prompt[:220]}")
    return "\n".join(lines)


def build_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string"},
            "new_learning_items": {
                "type": "array",
                "items": {"type": "string"},
            },
            "learnings_markdown": {"type": "string"},
        },
        "required": ["summary", "new_learning_items", "learnings_markdown"],
    }


def build_meta_rules() -> str:
    return """
Meta rules for maintaining LEARNINGS.md:
- Reflect on the immediate mistake or correction.
- Abstract the underlying pattern instead of preserving the one-off incident.
- Generalize into a reusable rule Claude can apply in future turns.
- Keep only durable behavioral guidance.
- Deduplicate aggressively and merge overlap.
- Prefer short, concrete directives over explanation-heavy prose.
- Do not include implementation details, names of temporary files, or transient task state.
- Do not mention the classifier, hook, or automation machinery.
- Keep the document compact enough to be scanned quickly at session start.
""".strip()


def build_extraction_prompt(
    project_root: Path,
    current_markdown: str,
    transcript_excerpt: str,
    recent_events: str,
    latest_prompt: str,
) -> tuple[str, str]:
    system_prompt = (
        "You maintain a per-project LEARNINGS.md file for Claude Code. "
        "Capture only durable behavioral preferences and recurring failure patterns. "
        "Do not include task-specific implementation details, one-off bugs, secrets, or private data. "
        "Deduplicate aggressively. Keep the result concise, sharp, and directly usable by Claude Code."
    )
    user_prompt = f"""
Project root: {project_root}

Latest negative user prompt:
{latest_prompt}

Current learnings.md:
{current_markdown or "(none yet)"}

Recent conversation excerpt:
{transcript_excerpt}

Recent negative feedback events:
{recent_events}

Meta rules:
{build_meta_rules()}

Rewrite the learnings file as concise markdown.

Rules:
- Follow this cycle internally: reflect, abstract, generalize, then write.
- Output a durable set of behavioral learnings for future turns in this project.
- Prefer stable instructions like tone, scoping, verification, and communication style.
- Avoid speculative or weak learnings.
- If two learnings overlap, merge them.
- Keep the markdown compact.
- Use this format:
  # Project Learnings
  ## Summary
  - ...
  ## Working Preferences
  - ...
  ## Avoid
  - ...
  ## Signals
  - ...
- Omit empty sections.
- `Summary` should contain only the highest-value 3-6 bullets.

Return JSON only that matches the provided schema.
""".strip()
    return system_prompt, user_prompt


def call_claude_json(model: str, system_prompt: str, user_prompt: str, schema: dict[str, Any], timeout_seconds: int) -> dict[str, Any]:
    env = os.environ.copy()
    env[CHILD_ENV] = "1"
    cmd = [
        "claude",
        "-p",
        "--model",
        model,
        "--tools",
        "",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema),
        "--system-prompt",
        system_prompt,
        user_prompt,
    ]
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout_seconds,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip() or "claude subprocess failed")
    payload = json.loads(completed.stdout)
    if isinstance(payload, dict) and isinstance(payload.get("structured_output"), dict):
        return payload["structured_output"]
    if isinstance(payload, dict):
        return payload
    raise RuntimeError("unexpected claude json output")


def call_claude_for_learnings(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    return call_claude_json(
        model=EXTRACTION_MODEL,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema=build_schema(),
        timeout_seconds=CLAUDE_TIMEOUT_SECONDS,
    )


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
        temp_name = tmp.name
    Path(temp_name).replace(path)


def normalize_markdown(markdown: str) -> str:
    cleaned = markdown.strip()
    if not cleaned:
        cleaned = "# Project Learnings\n"
    if not cleaned.endswith("\n"):
        cleaned += "\n"
    return cleaned


def fallback_markdown(current_markdown: str) -> str:
    if current_markdown.strip():
        return normalize_markdown(current_markdown)
    return (
        "# Project Learnings\n\n"
        "## Summary\n"
        "- Prefer direct, scoped responses when the user is correcting prior behavior.\n"
        "- Treat corrective feedback as durable guidance for future turns.\n\n"
        "## Working Preferences\n"
        "- When the user sounds frustrated, answer directly and focus on the requested outcome.\n\n"
        "## Avoid\n"
        "- Avoid unrelated changes, speculative detours, or padded explanations.\n"
    )


def emit_additional_context(message: str) -> None:
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": message,
        }
    }
    print(json.dumps(payload, ensure_ascii=True))


def build_event(payload: dict[str, Any], project_root: Path, sentiment: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp": utc_now(),
        "session_id": payload.get("session_id", ""),
        "project_root": str(project_root),
        "transcript_path": str(payload.get("transcript_path", "")),
        "prompt": sentiment["text"],
        "sentiment_label": sentiment["label"],
        "sentiment_score": sentiment["score"],
        "severity": "severe" if sentiment.get("is_severe") else "normal",
        "classification_reason": sentiment.get("reason", ""),
    }


def consolidate_events(
    project_root: Path,
    paths: dict[str, Path],
    transcript_path: str,
    target_events: list[dict[str, Any]],
) -> bool:
    if not target_events:
        return False
    current_markdown = load_existing_markdown(paths["md"])
    transcript_messages = parse_transcript(transcript_path)
    transcript_excerpt = render_transcript_excerpt(transcript_messages)
    recent_events = render_events(load_recent_events(paths["events"]))
    latest_prompt = str(target_events[-1].get("prompt", ""))[:MAX_PROMPT_CHARS]
    system_prompt, user_prompt = build_extraction_prompt(
        project_root=project_root,
        current_markdown=current_markdown,
        transcript_excerpt=transcript_excerpt,
        recent_events=recent_events,
        latest_prompt=latest_prompt,
    )
    extraction = None
    if not truthy(os.environ.get("CLAUDE_LEARNINGS_DRY_RUN")):
        try:
            extraction = call_claude_for_learnings(system_prompt, user_prompt)
        except Exception as exc:
            append_log(paths["log"], f"claude extraction failed: {exc}")
    markdown = normalize_markdown(
        str(extraction.get("learnings_markdown", "")) if extraction else fallback_markdown(current_markdown)
    )
    atomic_write(paths["md"], markdown)
    return True


def handle_user_prompt(payload: dict[str, Any], project_root: Path, paths: dict[str, Path]) -> int:
    prompt = str(payload.get("prompt", "")).strip()
    if not prompt:
        return 0
    try:
        sentiment = classify_prompt(prompt)
    except Exception as exc:
        append_log(paths["log"], f"sentiment classification failed: {exc}")
        return 0
    if not sentiment["is_negative"]:
        return 0
    event = build_event(payload, project_root, sentiment)
    append_event(paths["events"], event)
    enqueue_pending_event(paths["pending"], event)
    if not sentiment.get("is_severe"):
        return 0
    pending = load_pending_events(paths["pending"])
    if consolidate_events(project_root, paths, str(payload.get("transcript_path", "")), pending):
        write_pending_events(paths["pending"], [])
        extra = (
            f"Severe negative feedback was detected for this project. "
            f"Consult {paths['md']} before responding and follow it over older habits."
        )
        emit_additional_context(extra)
    return 0


def handle_stop(payload: dict[str, Any], project_root: Path, paths: dict[str, Path]) -> int:
    pending = load_pending_events(paths["pending"])
    if not pending:
        return 0
    if consolidate_events(project_root, paths, str(payload.get("transcript_path", "")), pending):
        write_pending_events(paths["pending"], [])
    return 0


def main() -> int:
    if truthy(os.environ.get(CHILD_ENV)):
        return 0
    try:
        payload = read_stdin_json()
    except Exception:
        return 0
    if not payload:
        return 0
    hook_event = str(payload.get("hook_event_name", ""))
    project_root = get_project_root(payload)
    paths = get_paths(project_root)
    paths["base"].mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(paths["lock"]))
    with lock:
        if hook_event == "UserPromptSubmit":
            return handle_user_prompt(payload, project_root, paths)
        if hook_event == "Stop":
            return handle_stop(payload, project_root, paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
