"""
telegram_bot.py
───────────────
Telegram tracker for the ScaleGen pipeline (@scalegen300k_bot).

Push notifications
  • Saved question (production)
  • Answer-mismatch quarantine
  • Visual quarantine
  • Per-block summary
  • Subject start / finish / pipeline complete

Interactive commands (send to the bot from your chat)
  /start  /help   — command list
  /stats          — lifetime + session counters
  /status         — live pipeline state from state.json
  /blocks         — per-block saved counts (current session)
  /last           — last saved / quarantined items
"""

from __future__ import annotations

import html
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from typing import Any, Optional

from dotenv import load_dotenv

_ENV_PATH = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(_ENV_PATH, override=True)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
QUESTIONS_FILE = os.path.join(OUTPUT_DIR, "questions.json")
VISUAL_QUARANTINE_FILE = os.path.join(OUTPUT_DIR, "quarantined_visual_questions.json")
# Prefer the lowercase path used by orchestrator; fall back to capital-Q legacy name.
ANSWER_QUARANTINE_FILE = os.path.join(
    OUTPUT_DIR, "quarantined_questions_unknown_answer.json"
)
ANSWER_QUARANTINE_FILE_LEGACY = os.path.join(
    OUTPUT_DIR, "Quarantined_questions_unknown_answer.json"
)
FAILURE_QUARANTINE_FILE = os.path.join(OUTPUT_DIR, "quarantined_failed_questions.json")
STATE_FILE = os.path.join(os.path.dirname(__file__), "state.json")

TG_MAX_LEN = 4000
logger = logging.getLogger("pipeline")

# ── Session counters (in-memory for the running process) ──────────────────────
_lock = threading.Lock()
_session = {
    "subject": None,
    "blocks_done": 0,
    "questions_saved": 0,
    "answer_quarantined": 0,
    "visual_quarantined": 0,
    "failure_quarantined": 0,
    "skipped": 0,
    "per_block": defaultdict(lambda: {
        "saved": 0,
        "answer_quarantined": 0,
        "visual_quarantined": 0,
        "failure_quarantined": 0,
        "blueprints": 0,
    }),
    "last_saved": None,
    "last_answer_q": None,
    "last_visual_q": None,
    "last_failure_q": None,
}

_listener_started = False
_listener_stop = threading.Event()


# ─── Low-level Telegram API ───────────────────────────────────────────────────

def _api_url(method: str) -> str:
    return f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"


def _post(method: str, payload: dict, timeout: int = 30) -> Optional[dict]:
    if not TELEGRAM_BOT_TOKEN:
        return None
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(_api_url(method), data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        logger.warning(f"[telegram] HTTP {e.code} on {method}: {body[:300]}")
    except Exception as e:
        logger.warning(f"[telegram] {method} failed: {e}")
    return None


def is_configured() -> bool:
    return bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)


def send_message(text: str, chat_id: Optional[str] = None, parse_mode: str = "HTML") -> bool:
    """Send a message to the configured chat (or an override chat_id)."""
    if not TELEGRAM_BOT_TOKEN:
        return False
    target = chat_id or TELEGRAM_CHAT_ID
    if not target:
        return False

    chunks = _chunk(text, TG_MAX_LEN)
    ok = True
    for chunk in chunks:
        payload = {
            "chat_id": target,
            "text": chunk,
            "disable_web_page_preview": "true",
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        result = _post("sendMessage", payload)
        if not result or not result.get("ok"):
            # Retry once without parse_mode if HTML fails
            if parse_mode:
                payload.pop("parse_mode", None)
                result = _post("sendMessage", payload)
            if not result or not result.get("ok"):
                ok = False
    return ok


def _chunk(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts = []
    while text:
        parts.append(text[:limit])
        text = text[limit:]
    return parts


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _truncate(text: str, n: int = 500) -> str:
    text = (text or "").strip()
    if len(text) <= n:
        return text
    return text[: n - 1] + "…"


def _load_json_list(path: str) -> list:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if not content:
                return []
            data = json.loads(content)
            return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _answer_quarantine_count() -> int:
    a = len(_load_json_list(ANSWER_QUARANTINE_FILE))
    b = len(_load_json_list(ANSWER_QUARANTINE_FILE_LEGACY))
    # If both paths somehow point at different files, prefer the larger
    # (avoids double-count when they are the same inode / same content).
    if ANSWER_QUARANTINE_FILE == ANSWER_QUARANTINE_FILE_LEGACY:
        return a
    if os.path.exists(ANSWER_QUARANTINE_FILE) and os.path.exists(ANSWER_QUARANTINE_FILE_LEGACY):
        try:
            if os.path.samefile(ANSWER_QUARANTINE_FILE, ANSWER_QUARANTINE_FILE_LEGACY):
                return a
        except OSError:
            pass
        return max(a, b)
    return a or b


def _load_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


# ─── Session helpers ──────────────────────────────────────────────────────────

def reset_session(subject: Optional[str] = None) -> None:
    with _lock:
        _session["subject"] = subject
        _session["blocks_done"] = 0
        _session["questions_saved"] = 0
        _session["answer_quarantined"] = 0
        _session["visual_quarantined"] = 0
        _session["failure_quarantined"] = 0
        _session["skipped"] = 0
        _session["per_block"] = defaultdict(lambda: {
            "saved": 0,
            "answer_quarantined": 0,
            "visual_quarantined": 0,
            "failure_quarantined": 0,
            "blueprints": 0,
        })
        _session["last_saved"] = None
        _session["last_answer_q"] = None
        _session["last_visual_q"] = None
        _session["last_failure_q"] = None


def get_session_snapshot() -> dict:
    with _lock:
        per_block = {str(k): dict(v) for k, v in _session["per_block"].items()}
        return {
            "subject": _session["subject"],
            "blocks_done": _session["blocks_done"],
            "questions_saved": _session["questions_saved"],
            "answer_quarantined": _session["answer_quarantined"],
            "visual_quarantined": _session["visual_quarantined"],
            "failure_quarantined": _session["failure_quarantined"],
            "skipped": _session["skipped"],
            "per_block": per_block,
            "last_saved": _session["last_saved"],
            "last_answer_q": _session["last_answer_q"],
            "last_visual_q": _session["last_visual_q"],
            "last_failure_q": _session["last_failure_q"],
        }


# ─── Event notifiers (called by orchestrator / main) ──────────────────────────

def notify_pipeline_started(subject: str, total_blocks: int, total_groups: int) -> None:
    reset_session(subject)
    send_message(
        f"🚀 <b>ScaleGen started</b>\n"
        f"Subject: <code>{_esc(subject)}</code>\n"
        f"Blocks: <b>{total_blocks}</b> · Groups: <b>{total_groups}</b>\n\n"
        f"Send /stats /status /blocks anytime."
    )


def notify_subject_finished(subject: str) -> None:
    snap = get_session_snapshot()
    send_message(
        f"✅ <b>Subject finished</b>: <code>{_esc(subject)}</code>\n"
        f"Saved: <b>{snap['questions_saved']}</b>\n"
        f"Answer quarantine: <b>{snap['answer_quarantined']}</b>\n"
        f"Visual quarantine: <b>{snap['visual_quarantined']}</b>\n"
        f"Failure quarantine: <b>{snap['failure_quarantined']}</b>\n"
        f"Blocks done: <b>{snap['blocks_done']}</b>"
    )


def notify_pipeline_complete() -> None:
    send_message(
        "🏁 <b>PIPELINE COMPLETE</b>\n"
        "All subjects in list_of_files.json have been processed.\n\n"
        + format_stats()
    )


def notify_question_saved(record: dict) -> None:
    block_id = record.get("block_id")
    with _lock:
        _session["questions_saved"] += 1
        _session["per_block"][str(block_id)]["saved"] += 1
        _session["last_saved"] = record
        saved_n = _session["questions_saved"]

    options = record.get("options") or []
    correct = record.get("correct_answer_index")
    opt_lines = []
    for i, opt in enumerate(options):
        mark = " ✅" if i == correct else ""
        opt_lines.append(f"  {i}. {_esc(_truncate(opt, 120))}{mark}")

    send_message(
        f"💾 <b>QUESTION SAVED</b>  #{saved_n}\n"
        f"Block: <code>{_esc(block_id)}</code> · "
        f"Diff: <b>{_esc(record.get('difficulty_level'))}</b>\n"
        f"Subject: {_esc(record.get('subject'))} · "
        f"Grade: <b>{_esc(record.get('Grade'))}</b>\n"
        f"Chapter: {_esc(record.get('chapter'))} / {_esc(record.get('sub_chapter'))}\n\n"
        f"<b>Q:</b> {_esc(_truncate(record.get('question', ''), 600))}\n"
        + ("\n".join(opt_lines) if opt_lines else "")
        + f"\n\n<i>Session total saved: {saved_n}</i>"
    )


def notify_answer_quarantine(record: dict) -> None:
    block_id = record.get("block_id")
    with _lock:
        _session["answer_quarantined"] += 1
        _session["per_block"][str(block_id)]["answer_quarantined"] += 1
        _session["last_answer_q"] = record
        n = _session["answer_quarantined"]

    options = record.get("options") or []
    opt_lines = [f"  {i}. {_esc(_truncate(o, 120))}" for i, o in enumerate(options)]

    send_message(
        f"⚠️ <b>ANSWER QUARANTINE</b>  #{n}\n"
        f"Block: <code>{_esc(block_id)}</code>\n"
        f"Generator index: <b>{_esc(record.get('generator_correct_answer_index'))}</b>\n"
        f"Answerer index: <b>{_esc(record.get('llm_correct_answer_index'))}</b>\n\n"
        f"<b>Q:</b> {_esc(_truncate(record.get('question', ''), 600))}\n"
        + ("\n".join(opt_lines) if opt_lines else "")
    )


def notify_visual_quarantine(record: dict) -> None:
    block_id = record.get("block_id")
    with _lock:
        _session["visual_quarantined"] += 1
        _session["per_block"][str(block_id)]["visual_quarantined"] += 1
        _session["last_visual_q"] = record
        n = _session["visual_quarantined"]

    send_message(
        f"🖼️ <b>VISUAL QUARANTINE</b>  #{n}\n"
        f"Block: <code>{_esc(block_id)}</code>\n"
        f"Chapter: {_esc(record.get('source_chapter'))}\n"
        f"Diff: <b>{_esc(record.get('difficulty_level'))}</b>\n"
        f"Visual location: <code>{_esc(record.get('visual_location'))}</code>\n\n"
        f"<b>Blueprint:</b> {_esc(_truncate(record.get('question_content', ''), 700))}"
    )


def notify_failure_quarantine(record: dict) -> None:
    block_id = record.get("block_id")
    with _lock:
        _session["failure_quarantined"] += 1
        _session["per_block"][str(block_id)]["failure_quarantined"] += 1
        _session["last_failure_q"] = record
        n = _session["failure_quarantined"]

    send_message(
        f"🧯 <b>FAILURE QUARANTINE</b>  #{n}\n"
        f"Block: <code>{_esc(block_id)}</code>\n"
        f"Stage: <code>{_esc(record.get('stage'))}</code>\n"
        f"Reason: <b>{_esc(record.get('reason'))}</b>\n"
        f"Chapter: {_esc(record.get('source_chapter'))}\n\n"
        f"<b>Q:</b> {_esc(_truncate(record.get('question', '') or '', 500))}\n"
        f"<i>{_esc(_truncate(str(record.get('details') or ''), 400))}</i>"
    )


def notify_block_complete(
    block_id: Any,
    blueprints: int,
    saved: int,
    visual: int,
    answer_quarantined: int,
    non_visual: int,
    block_index: int,
    total_blocks_in_group: int,
) -> None:
    with _lock:
        _session["blocks_done"] += 1
        pb = _session["per_block"][str(block_id)]
        pb["blueprints"] = blueprints
        # saved / visual already incremented per event; sync answer_quarantined
        # from this block's local counter if needed
        blocks_done = _session["blocks_done"]
        total_saved = _session["questions_saved"]
        total_visual = _session["visual_quarantined"]
        total_ans_q = _session["answer_quarantined"]

    skipped_in_block = max(0, non_visual - saved - answer_quarantined)
    with _lock:
        _session["skipped"] += skipped_in_block

    send_message(
        f"📦 <b>Block done</b>  "
        f"{block_index}/{total_blocks_in_group} · ID <code>{_esc(block_id)}</code>\n"
        f"Blueprints: <b>{blueprints}</b>\n"
        f"Saved: <b>{saved}</b> / non-visual {non_visual}\n"
        f"Visual quarantine: <b>{visual}</b>\n"
        f"Answer quarantine: <b>{answer_quarantined}</b>\n"
        f"Skipped/failed: <b>{skipped_in_block}</b>\n\n"
        f"<i>Session — blocks: {blocks_done} · saved: {total_saved} · "
        f"visual Q: {total_visual} · answer Q: {total_ans_q}</i>"
    )


def notify_error(context: str, error: str) -> None:
    send_message(
        f"🛑 <b>Pipeline error</b>\n"
        f"Where: {_esc(context)}\n"
        f"Error: <code>{_esc(_truncate(error, 800))}</code>"
    )


# ─── Formatted replies for commands ───────────────────────────────────────────

def format_stats() -> str:
    snap = get_session_snapshot()
    disk_saved = len(_load_json_list(QUESTIONS_FILE))
    disk_visual = len(_load_json_list(VISUAL_QUARANTINE_FILE))
    disk_answer = _answer_quarantine_count()
    disk_failure = len(_load_json_list(FAILURE_QUARANTINE_FILE))

    return (
        f"📊 <b>ScaleGen stats</b>\n\n"
        f"<b>This session</b> ({_esc(snap['subject'] or '—')})\n"
        f"• Blocks done: <b>{snap['blocks_done']}</b>\n"
        f"• Questions saved: <b>{snap['questions_saved']}</b>\n"
        f"• Answer quarantined: <b>{snap['answer_quarantined']}</b>\n"
        f"• Visual quarantined: <b>{snap['visual_quarantined']}</b>\n"
        f"• Failure quarantined: <b>{snap['failure_quarantined']}</b>\n"
        f"• Skipped/failed: <b>{snap['skipped']}</b>\n\n"
        f"<b>On disk (lifetime)</b>\n"
        f"• questions.json: <b>{disk_saved}</b>\n"
        f"• visual quarantine: <b>{disk_visual}</b>\n"
        f"• answer quarantine: <b>{disk_answer}</b>\n"
        f"• failure quarantine: <b>{disk_failure}</b>"
    )


def format_status() -> str:
    state = _load_state()
    started = state.get("started") or {}
    finished = state.get("finished") or []
    current = state.get("current_subject") or started.get("subject_string") or "—"
    completed = started.get("completed_block_ids") or []

    return (
        f"📡 <b>Live status</b>\n"
        f"Current subject: <code>{_esc(current)}</code>\n"
        f"Agent: <code>{_esc(started.get('current_worker_Agent', '—'))}</code>\n"
        f"Block ID: <code>{_esc(started.get('current_block_id_number', '—'))}</code>\n"
        f"Group: <b>{_esc(started.get('current_group_index', '—'))}</b> / "
        f"{_esc(started.get('total_groups', '—'))}\n"
        f"Block in group: <b>{_esc(started.get('current_block_index_in_the_grouped', '—'))}</b> / "
        f"{_esc(started.get('current_group_block_count', '—'))}\n"
        f"Completed blocks (resume): <b>{len(completed)}</b> / "
        f"{_esc(started.get('total_blocks', '—'))}\n"
        f"Finished subjects: <b>{len(finished)}</b>"
        + (f"\n<code>{_esc(', '.join(finished[-8:]))}</code>" if finished else "")
    )


def format_blocks() -> str:
    snap = get_session_snapshot()
    per = snap["per_block"]
    if not per:
        return "📦 No per-block data yet this session."

    lines = [f"📦 <b>Per-block (session)</b> — {_esc(snap['subject'] or '—')}\n"]
    # Sort by block id string for stable display
    for block_id in sorted(per.keys(), key=lambda x: (len(x), x)):
        b = per[block_id]
        lines.append(
            f"• <code>{_esc(block_id)}</code> — "
            f"saved <b>{b.get('saved', 0)}</b> · "
            f"visual Q <b>{b.get('visual_quarantined', 0)}</b> · "
            f"answer Q <b>{b.get('answer_quarantined', 0)}</b> · "
            f"blueprints <b>{b.get('blueprints', 0)}</b>"
        )
    text = "\n".join(lines)
    return _truncate(text, TG_MAX_LEN)


def format_last() -> str:
    snap = get_session_snapshot()
    parts = ["🧾 <b>Last items (session)</b>\n"]

    if snap["last_saved"]:
        r = snap["last_saved"]
        parts.append(
            f"<b>Saved</b> block <code>{_esc(r.get('block_id'))}</code>\n"
            f"{_esc(_truncate(r.get('question', ''), 300))}\n"
        )
    else:
        parts.append("<i>No saved question yet.</i>\n")

    if snap["last_answer_q"]:
        r = snap["last_answer_q"]
        parts.append(
            f"\n<b>Answer quarantine</b> block <code>{_esc(r.get('block_id'))}</code>\n"
            f"gen={_esc(r.get('generator_correct_answer_index'))} "
            f"ans={_esc(r.get('llm_correct_answer_index'))}\n"
            f"{_esc(_truncate(r.get('question', ''), 300))}\n"
        )

    if snap["last_visual_q"]:
        r = snap["last_visual_q"]
        parts.append(
            f"\n<b>Visual quarantine</b> block <code>{_esc(r.get('block_id'))}</code>\n"
            f"{_esc(_truncate(r.get('question_content', ''), 300))}"
        )

    if snap.get("last_failure_q"):
        r = snap["last_failure_q"]
        parts.append(
            f"\n<b>Failure quarantine</b> block <code>{_esc(r.get('block_id'))}</code>\n"
            f"reason={_esc(r.get('reason'))} stage={_esc(r.get('stage'))}\n"
            f"{_esc(_truncate(r.get('question', '') or '', 300))}"
        )

    return "\n".join(parts)


def format_help() -> str:
    return (
        "🤖 <b>ScaleGen tracker</b> (@scalegen300k_bot)\n\n"
        "/stats — session + disk counts\n"
        "/status — live agent / block progress\n"
        "/blocks — questions saved per block\n"
        "/last — last saved & quarantined items\n"
        "/help — this message\n\n"
        "While the pipeline runs you also get push updates for:\n"
        "• saved questions\n"
        "• answer quarantines\n"
        "• visual quarantines\n"
        "• per-block summaries"
    )


# ─── Command listener (long-poll) ─────────────────────────────────────────────

def _handle_command(text: str, chat_id: str) -> None:
    cmd = (text or "").strip().split()[0].lower()
    # Strip @botname if present
    cmd = cmd.split("@")[0]

    if cmd in ("/start", "/help"):
        send_message(format_help(), chat_id=chat_id)
    elif cmd == "/stats":
        send_message(format_stats(), chat_id=chat_id)
    elif cmd == "/status":
        send_message(format_status(), chat_id=chat_id)
    elif cmd == "/blocks":
        send_message(format_blocks(), chat_id=chat_id)
    elif cmd == "/last":
        send_message(format_last(), chat_id=chat_id)
    else:
        send_message(
            "Unknown command. Try /help",
            chat_id=chat_id,
        )


def _listener_loop() -> None:
    offset = 0
    logger.info("[telegram] Command listener started.")
    while not _listener_stop.is_set():
        if not TELEGRAM_BOT_TOKEN:
            break
        result = _post(
            "getUpdates",
            {
                "offset": str(offset),
                "timeout": "25",
                "allowed_updates": json.dumps(["message"]),
            },
            timeout=35,
        )
        if not result or not result.get("ok"):
            time.sleep(3)
            continue

        for update in result.get("result", []):
            offset = max(offset, update["update_id"] + 1)
            message = update.get("message") or {}
            text = message.get("text") or ""
            chat = message.get("chat") or {}
            chat_id = str(chat.get("id", ""))
            if not text.startswith("/"):
                continue
            # Only respond to the configured chat (ignore strangers)
            if TELEGRAM_CHAT_ID and chat_id != str(TELEGRAM_CHAT_ID):
                send_message(
                    "⛔ Unauthorized chat.",
                    chat_id=chat_id,
                    parse_mode="",
                )
                continue
            try:
                _handle_command(text, chat_id)
            except Exception as e:
                logger.warning(f"[telegram] command handler error: {e}")


def start_listener() -> bool:
    """Start the background command listener once. Returns True if started."""
    global _listener_started
    if not is_configured():
        logger.warning(
            "[telegram] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing — bot disabled."
        )
        return False
    if _listener_started:
        return True
    _listener_started = True
    _listener_stop.clear()
    t = threading.Thread(target=_listener_loop, name="telegram-listener", daemon=True)
    t.start()
    return True


def stop_listener() -> None:
    _listener_stop.set()
