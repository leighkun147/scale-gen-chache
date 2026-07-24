"""
orchestrator.py
Pipeline controller for the multi-agent EUEE question generation workflow.

Pipeline flow:
  BRAINSTORM → [Visual Split] → GENERATE QUESTIONS → ANSWER WITH EXPLANATION
  → [Answer Validation] → FINAL POLISH → [Metadata Merge & Save]

Output files:
  output/questions.json                        — Fully validated production questions
  output/quarantined_visual_questions.json     — Blueprints requiring visual assets
  output/quarantined_questions_unknown_answer.json — Answer-mismatch questions
  output/quarantined_failed_questions.json     — Schema / fatal / stage failures
"""

import json
import os
import re
import tempfile
from agents.brainstorm import run_brainstorm
from agents.generate import run_generate
from agents.answer import run_answer
from agents.polish import run_polish
import telegram_bot

# ─── Constants ────────────────────────────────────────────────────────────────

STATE_FILE            = 'state.json'
PROMPT_TEMPLATE_PATH  = 'main-prompt.json'

OUTPUT_DIR                   = 'output'
QUESTIONS_FILE               = os.path.join(OUTPUT_DIR, 'questions.json')
VISUAL_QUARANTINE_FILE       = os.path.join(OUTPUT_DIR, 'quarantined_visual_questions.json')
ANSWER_QUARANTINE_FILE       = os.path.join(OUTPUT_DIR, 'quarantined_questions_unknown_answer.json')
FAILURE_QUARANTINE_FILE      = os.path.join(OUTPUT_DIR, 'quarantined_failed_questions.json')


# ─── File I/O Utilities ───────────────────────────────────────────────────────

class CorruptOutputError(RuntimeError):
    """Raised when an existing output JSON file is corrupt and must not be wiped."""


def load_json(file_path):
    """Load a JSON file and return the parsed object."""
    with open(file_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_json(data, file_path):
    """
    Atomically write data to a JSON file (temp file + os.replace).
    Prevents truncated/corrupt files on crash mid-write.
    """
    directory = os.path.dirname(file_path) or '.'
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix='.tmp_', suffix='.json', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, file_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def load_output_list(file_path, *, allow_corrupt_as_empty=False):
    """
    Load a JSON list from an output file.

    Missing / empty files → [].
    Corrupt or non-list files → raise CorruptOutputError unless
    allow_corrupt_as_empty=True (used only for read-only stats).
    """
    if not os.path.exists(file_path):
        return []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            if not content:
                return []
            data = json.loads(content)
            if isinstance(data, list):
                return data
            msg = f"{file_path} does not contain a JSON list"
            if allow_corrupt_as_empty:
                return []
            raise CorruptOutputError(msg)
    except (json.JSONDecodeError, IOError) as e:
        if allow_corrupt_as_empty:
            return []
        raise CorruptOutputError(f"Corrupt or unreadable output file {file_path}: {e}") from e


def append_and_save(record, file_path):
    """
    Append a single record to a JSON list file using atomic rewrite.
    Refuses to wipe an existing corrupt file.
    """
    records = load_output_list(file_path)
    records.append(record)
    save_json(records, file_path)


# ─── Coercion / Validation Helpers ────────────────────────────────────────────

def coerce_bool(value, default=False):
    """Parse LLM boolean-ish values safely (string 'false' → False)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "y"):
            return True
        if lowered in ("false", "0", "no", "n", ""):
            return False
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def is_valid_answer_index(index, options):
    """True if index is a non-bool int within options bounds."""
    if isinstance(index, bool) or not isinstance(index, int):
        return False
    if not isinstance(options, list) or len(options) != 4:
        return False
    return 0 <= index <= 3


def validate_mcq_fields(question, options, correct_index):
    """
    Validate core MCQ shape.
    Returns (ok: bool, reason: str).
    """
    if not isinstance(question, str) or not question.strip():
        return False, "empty_or_invalid_question"
    if not isinstance(options, list) or len(options) != 4:
        return False, "options_must_be_list_of_4"
    if any(not isinstance(o, str) or not o.strip() for o in options):
        return False, "empty_or_invalid_option"
    if len({o.strip() for o in options}) < 4:
        return False, "duplicate_options"
    if not is_valid_answer_index(correct_index, options):
        return False, "invalid_correct_answer_index"
    return True, ""


def validate_polished_output(polished, original_options, correct_index):
    """
    Validate polish stage output and detect pure option reorders.
    Returns (ok: bool, reason: str, polished_dict_or_none).
    """
    if not isinstance(polished, dict) or not polished:
        return False, "empty_or_invalid_polish_output", None

    question = polished.get("polished_question", "")
    options = polished.get("polished_options", [])
    explanation = polished.get("polished_explanation", "")

    ok, reason = validate_mcq_fields(question, options, correct_index)
    if not ok:
        return False, f"polish_{reason}", None

    if not isinstance(explanation, str) or not explanation.strip():
        return False, "empty_explanation", None

    # Detect reorder when option texts are unchanged as a multiset
    if isinstance(original_options, list) and len(original_options) == 4:
        orig_norm = [str(o).strip() for o in original_options]
        new_norm = [str(o).strip() for o in options]
        if sorted(orig_norm) == sorted(new_norm) and orig_norm != new_norm:
            return False, "options_reordered", None

    return True, "", polished


def _parse_grade(grade_part):
    """Convert grade token like '09' / '9' to int when possible."""
    if grade_part is None or grade_part == "":
        return None
    try:
        return int(str(grade_part).lstrip("0") or "0")
    except (TypeError, ValueError):
        return grade_part


def derive_chapter_fields(source_chapter, subject_string=""):
    """
    Derive subject, Grade, chapter, sub_chapter from source_chapter.

    Prefers peeling the known subject_string prefix so multi-word chapter
    names (Unit_1_Introduction_...) do not collapse to chapter='Unit'.
    Returns (subject, grade, chapter, sub_chapter).
    """
    raw = (source_chapter or "").strip()

    if subject_string and raw.startswith(subject_string + "_"):
        rest = raw[len(subject_string) + 1:]
        parts = subject_string.split("_", 1)
        subject = parts[0].capitalize()
        grade = _parse_grade(parts[1] if len(parts) > 1 else "")

        unit_match = re.match(r"(Unit[_\s]?\d+)[_\s]*(.*)$", rest, re.IGNORECASE)
        if unit_match:
            chapter = re.sub(r"[_\s]+", " ", unit_match.group(1)).strip()
            sub_chapter = unit_match.group(2).replace("_", " ").strip()
            return subject, grade, chapter, sub_chapter

        num_match = re.match(r"^(\d+(?:\.\d+)*)[_\s]*(.*)$", rest)
        if num_match:
            chapter = num_match.group(1)
            sub_chapter = num_match.group(2).replace("_", " ").strip()
            return subject, grade, chapter, sub_chapter

        rest_parts = rest.split("_", 1)
        chapter = rest_parts[0] if rest_parts else ""
        sub_chapter = rest_parts[1].replace("_", " ") if len(rest_parts) > 1 else ""
        return subject, grade, chapter, sub_chapter

    # Fallback: subject_string alone, or naive underscore split of source_chapter
    if subject_string:
        parts = subject_string.split("_", 1)
        subject = parts[0].capitalize()
        grade = _parse_grade(parts[1] if len(parts) > 1 else "")
    else:
        parts = raw.split("_")
        subject = parts[0].capitalize() if parts and parts[0] else ""
        grade = _parse_grade(parts[1]) if len(parts) >= 2 else None

    parts = raw.split("_")
    chapter = parts[2] if len(parts) >= 3 else ""
    sub_chapter = "_".join(parts[3:]) if len(parts) >= 4 else ""
    return subject, grade, chapter, sub_chapter


# ─── State Management ─────────────────────────────────────────────────────────

def load_state():
    """Load state.json, returning a safe default if missing or corrupt."""
    try:
        return load_json(STATE_FILE)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"started": {}, "finished": [], "current_subject": None}


def _normalize_block_id(block_id):
    return str(block_id)


def get_completed_block_ids(state_data=None):
    """Return the set of completed block IDs for the in-progress subject."""
    if state_data is None:
        state_data = load_state()
    started = state_data.get("started") or {}
    completed = started.get("completed_block_ids") or []
    return {_normalize_block_id(x) for x in completed}


def mark_block_completed(block_id):
    """Persist that a block finished processing so resume can skip it."""
    state_data = load_state()
    started = state_data.get("started")
    if not isinstance(started, dict):
        started = {}
        state_data["started"] = started
    completed = started.get("completed_block_ids")
    if not isinstance(completed, list):
        completed = []
    nid = _normalize_block_id(block_id)
    if nid not in completed:
        completed.append(nid)
    started["completed_block_ids"] = completed
    state_data["started"] = started
    save_json(state_data, STATE_FILE)


def update_state(
    subject_string,
    subject_name,
    total_blocks,
    total_groups,
    current_block_id_number,
    current_group_index,
    current_group_block_count,
    current_block_index_in_the_grouped,
    current_worker_agent
):
    """
    Write the live progress snapshot into state.json → 'started'.
    Preserves completed_block_ids so resume stays durable.
    """
    state_data = load_state()
    previous = state_data.get("started") if isinstance(state_data.get("started"), dict) else {}
    completed = previous.get("completed_block_ids", [])
    if not isinstance(completed, list):
        completed = []

    state_data['started'] = {
        'subject_string': subject_string,
        'subject_name': subject_name,
        'total_blocks': total_blocks,
        'total_groups': total_groups,
        'current_block_id_number': current_block_id_number,
        'current_group_index': current_group_index,
        'current_group_block_count': current_group_block_count,
        'current_block_index_in_the_grouped': current_block_index_in_the_grouped,
        'current_worker_Agent': current_worker_agent,
        'completed_block_ids': completed,
    }
    state_data['current_subject'] = subject_string
    save_json(state_data, STATE_FILE)


# ─── Prompt Assembly ──────────────────────────────────────────────────────────

def load_prompt_template():
    """Load the main-prompt.json skeleton (the base 3-dictionary list)."""
    return load_json(PROMPT_TEMPLATE_PATH)


def inject_subject_data(prompt, subject_string, subject_name,
                        euee_rules, table_of_contents):
    """
    Inject subject-level data into index 1 of the prompt.
    Called once per subject — stays constant across all blocks.
    """
    prompt[1]['subject_string'] = subject_string
    prompt[1]['subject_name'] = subject_name
    prompt[1]['euee_examination_rules_for_subject'] = euee_rules
    prompt[1]['Table of contents']['data'] = table_of_contents


def inject_target_blocks(prompt, group):
    """
    Inject a group of blocks into index 2 of the prompt.
    Called once per group — stays constant for all blocks in the group.
    """
    prompt[2]['Target_blocks'] = group


# ─── Output Directory Bootstrap ───────────────────────────────────────────────

def ensure_output_dir():
    """Create the output directory if it doesn't exist."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)


# ─── Blueprint Parsing Helpers ────────────────────────────────────────────────

def parse_blueprints(raw_output):
    """
    Parse the BRAINSTORM agent's raw output into a Python list of blueprint dicts.
    Returns an empty list on failure so the pipeline can continue gracefully.
    """
    if isinstance(raw_output, list):
        return raw_output
    if isinstance(raw_output, str):
        try:
            parsed = json.loads(raw_output)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
    return []


def parse_json_output(raw_output):
    """
    Parse any agent's raw output into a Python dict.
    Returns None on failure. Empty dicts are treated as failure.
    """
    if isinstance(raw_output, dict):
        return raw_output if raw_output else None
    if isinstance(raw_output, str):
        try:
            parsed = json.loads(raw_output)
            if isinstance(parsed, dict) and parsed:
                return parsed
        except json.JSONDecodeError:
            pass
    return None


# ─── Quarantine Writers ───────────────────────────────────────────────────────

def quarantine_visual_blueprint(blueprint):
    """Save a visual blueprint to quarantined_visual_questions.json."""
    visual_location = blueprint.get("visual_location")
    if visual_location not in ("question", "options", "explanation"):
        visual_location = "question"

    record = {
        "block_id":         blueprint.get("block_id"),
        "source_chapter":   blueprint.get("source_chapter", ""),
        "question_content": blueprint.get("question_content_and_target", ""),
        "difficulty_level": blueprint.get("difficulty_level"),
        "visual":           True,
        "visual_location":  visual_location,
    }
    append_and_save(record, VISUAL_QUARANTINE_FILE)
    print(f"|   |   '-- [VISUAL QUARANTINE] Blueprint saved → {VISUAL_QUARANTINE_FILE}")
    telegram_bot.notify_visual_quarantine(record)


def quarantine_answer_mismatch(question, options, gen_index, ans_index, block_id,
                               source_chapter="", difficulty_level=None):
    """Save an answer-mismatch question for human review."""
    record = {
        "question":                       question,
        "options":                        options,
        "generator_correct_answer_index": gen_index,
        "llm_correct_answer_index":       ans_index,
        "block_id":                       block_id,
        "source_chapter":                 source_chapter,
        "difficulty_level":               difficulty_level,
    }
    append_and_save(record, ANSWER_QUARANTINE_FILE)
    print(f"|   |   '-- [ANSWER QUARANTINE] Mismatch saved → {ANSWER_QUARANTINE_FILE}")
    telegram_bot.notify_answer_quarantine(record)


def quarantine_failure(reason, block_id, *, stage="", blueprint=None, question="",
                       options=None, details=None, source_chapter="", difficulty_level=None):
    """
    Persist schema / fatal / stage failures so they are not silently dropped.
    """
    record = {
        "reason":           reason,
        "stage":            stage,
        "block_id":         block_id,
        "source_chapter":   source_chapter or (blueprint or {}).get("source_chapter", ""),
        "difficulty_level": difficulty_level if difficulty_level is not None
                            else (blueprint or {}).get("difficulty_level"),
        "question":         question,
        "options":          options or [],
        "blueprint":        blueprint,
        "details":          details,
    }
    append_and_save(record, FAILURE_QUARANTINE_FILE)
    print(f"|   |   '-- [FAILURE QUARANTINE] {reason} → {FAILURE_QUARANTINE_FILE}")
    telegram_bot.notify_failure_quarantine(record)


# ─── Final Save ───────────────────────────────────────────────────────────────

def save_final_question(polished, protected_metadata, subject_string=""):
    """
    Merge polished LLM output with protected Python-managed metadata and save.

    Final production schema:
      question, options, correct_answer_index, explanation,
      subject, Grade, chapter, sub_chapter, difficulty_level, block_id
    """
    source_chapter = protected_metadata.get("source_chapter", "")
    subject, grade, chapter, sub_chapter = derive_chapter_fields(
        source_chapter, subject_string=subject_string
    )

    record = {
        "question":             polished.get("polished_question", ""),
        "options":              polished.get("polished_options", []),
        "correct_answer_index": protected_metadata["correct_answer_index"],
        "explanation":          polished.get("polished_explanation", ""),
        "subject":              subject,
        "Grade":                grade,
        "chapter":              chapter,
        "sub_chapter":          sub_chapter,
        "difficulty_level":     protected_metadata["difficulty_level"],
        "block_id":             protected_metadata["block_id"],
    }
    append_and_save(record, QUESTIONS_FILE)
    print(f"|   |   '-- [SAVED] Question appended → {QUESTIONS_FILE}")
    telegram_bot.notify_question_saved(record)


# ─── Per-Blueprint Pipeline ───────────────────────────────────────────────────

def process_blueprint(blueprint, base_prompt, block_id, subject_string, subject_name,
                      total_blocks, total_groups, group_index, group_block_count,
                      block_index_in_group, session_id=None):
    """
    Run stages 2–4 for a single non-visual blueprint.

    Returns one of:
      "saved" | "answer_quarantine" | "failure_quarantine" | "skipped"
    """
    bp_id = blueprint.get("block_id", block_id)
    source_chapter = blueprint.get("source_chapter", "")
    difficulty_raw = blueprint.get("difficulty_level", 0)
    try:
        difficulty_level = int(difficulty_raw)
    except (TypeError, ValueError):
        difficulty_level = 0

    protected = {
        "block_id":             bp_id,
        "source_chapter":       source_chapter,
        "difficulty_level":     difficulty_level,
        "correct_answer_index": None,
    }

    # ── Stage 2: GENERATE QUESTIONS ──────────────────────────────────────────
    update_state(subject_string, subject_name, total_blocks, total_groups,
                 bp_id, group_index, group_block_count,
                 block_index_in_group, "GENERATE QUESTIONS")

    print(f"|   |   |-- [GENERATE] generating MCQ for blueprint {bp_id}...")
    try:
        raw_gen = run_generate(base_prompt, blueprint, session_id=session_id)
    except Exception as e:
        print(f"|   |   '-- [GENERATE] ⚠  LLM error — quarantining: {e}")
        telegram_bot.notify_error(f"GENERATE block={bp_id}", str(e))
        quarantine_failure(
            "generate_llm_error", bp_id, stage="GENERATE QUESTIONS",
            blueprint=blueprint, details=str(e),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    gen = parse_json_output(raw_gen)
    if gen is None:
        print(f"|   |   '-- [GENERATE] ⚠  Could not parse output — quarantining.")
        quarantine_failure(
            "generate_parse_failure", bp_id, stage="GENERATE QUESTIONS",
            blueprint=blueprint, details=raw_gen if isinstance(raw_gen, (dict, list, str)) else str(raw_gen),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    question = gen.get("question", "")
    options = gen.get("options", [])
    gen_correct_index = gen.get("correct_answer_index")

    ok, reason = validate_mcq_fields(question, options, gen_correct_index)
    if not ok:
        print(f"|   |   '-- [GENERATE] ⚠  Invalid MCQ ({reason}) — quarantining.")
        quarantine_failure(
            reason, bp_id, stage="GENERATE QUESTIONS",
            blueprint=blueprint, question=question, options=options,
            details={"correct_answer_index": gen_correct_index},
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    protected["correct_answer_index"] = gen_correct_index

    # ── Stage 3: ANSWER WITH EXPLANATION (blind auditor) ─────────────────────
    update_state(subject_string, subject_name, total_blocks, total_groups,
                 bp_id, group_index, group_block_count,
                 block_index_in_group, "ANSWER WITH EXPLANATION")

    blind_payload = {"question": question, "options": options}
    print(f"|   |   |-- [ANSWER] auditing (blind)...")
    try:
        raw_ans = run_answer(base_prompt, blind_payload, session_id=session_id)
    except Exception as e:
        print(f"|   |   '-- [ANSWER] ⚠  LLM error — quarantining: {e}")
        telegram_bot.notify_error(f"ANSWER block={bp_id}", str(e))
        quarantine_failure(
            "answer_llm_error", bp_id, stage="ANSWER WITH EXPLANATION",
            blueprint=blueprint, question=question, options=options, details=str(e),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    ans = parse_json_output(raw_ans)
    if ans is None:
        print(f"|   |   '-- [ANSWER] ⚠  Could not parse output — quarantining.")
        quarantine_failure(
            "answer_parse_failure", bp_id, stage="ANSWER WITH EXPLANATION",
            blueprint=blueprint, question=question, options=options,
            details=raw_ans if isinstance(raw_ans, (dict, list, str)) else str(raw_ans),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    ans_correct_index = ans.get("llm_correct_answer_index")
    explanation = ans.get("explanation", "")
    fatal_flaws = coerce_bool(ans.get("fatal_flaws_found", False), default=False)

    if fatal_flaws:
        print(f"|   |   '-- [VALIDATOR] ⚠  Fatal flaw detected: {ans.get('flaw_details')} — quarantining.")
        quarantine_failure(
            "fatal_flaws_found", bp_id, stage="ANSWER WITH EXPLANATION",
            blueprint=blueprint, question=question, options=options,
            details=ans.get("flaw_details"),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    if not is_valid_answer_index(ans_correct_index, options):
        print(f"|   |   '-- [VALIDATOR] ⚠  Invalid answerer index — quarantining.")
        quarantine_failure(
            "invalid_llm_correct_answer_index", bp_id, stage="ANSWER WITH EXPLANATION",
            blueprint=blueprint, question=question, options=options,
            details={"llm_correct_answer_index": ans_correct_index},
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    if not isinstance(explanation, str) or not explanation.strip():
        print(f"|   |   '-- [VALIDATOR] ⚠  Empty explanation — quarantining.")
        quarantine_failure(
            "empty_explanation", bp_id, stage="ANSWER WITH EXPLANATION",
            blueprint=blueprint, question=question, options=options,
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    # Consensus gate (same-model agreement — not absolute ground truth)
    if ans_correct_index != gen_correct_index:
        print(
            f"|   |   '-- [VALIDATOR] ⚠  Answer mismatch "
            f"(gen={gen_correct_index}, ans={ans_correct_index}) — quarantining."
        )
        quarantine_answer_mismatch(
            question, options, gen_correct_index, ans_correct_index, bp_id,
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "answer_quarantine"

    print(f"|   |   |-- [VALIDATOR] ✓  Answers match (index={gen_correct_index}).")

    # ── Stage 4: FINAL POLISH ─────────────────────────────────────────────────
    update_state(subject_string, subject_name, total_blocks, total_groups,
                 bp_id, group_index, group_block_count,
                 block_index_in_group, "FINAL POLISH")

    polish_payload = {
        "question":    question,
        "options":     options,
        "explanation": explanation,
    }
    print(f"|   |   |-- [POLISH] polishing...")
    try:
        raw_polish = run_polish(base_prompt, polish_payload, session_id=session_id)
    except Exception as e:
        print(f"|   |   '-- [POLISH] ⚠  LLM error — quarantining: {e}")
        telegram_bot.notify_error(f"POLISH block={bp_id}", str(e))
        quarantine_failure(
            "polish_llm_error", bp_id, stage="FINAL POLISH",
            blueprint=blueprint, question=question, options=options, details=str(e),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    polished = parse_json_output(raw_polish)
    ok, reason, polished = validate_polished_output(polished, options, gen_correct_index)
    if not ok:
        print(f"|   |   '-- [POLISH] ⚠  Invalid polish ({reason}) — quarantining.")
        quarantine_failure(
            reason, bp_id, stage="FINAL POLISH",
            blueprint=blueprint, question=question, options=options,
            details=raw_polish if isinstance(raw_polish, (dict, list, str)) else str(raw_polish),
            source_chapter=source_chapter, difficulty_level=difficulty_level,
        )
        return "failure_quarantine"

    save_final_question(polished, protected, subject_string=subject_string)
    return "saved"


# ─── Main Orchestration Loop ──────────────────────────────────────────────────

def run_group(group, group_index, variables):
    """
    Process a single group of blocks through the full 4-stage pipeline.
    Skips blocks already listed in state.started.completed_block_ids.
    """
    ensure_output_dir()

    subject_string = variables['subject_string']
    subject_name = variables['subject_name']
    euee_rules = variables['euee-rules']
    table_of_contents = variables['chapters']

    total_blocks = sum(len(g) for g in variables['groups_of_blocks'])
    total_groups = len(variables['groups_of_blocks'])

    prompt = load_prompt_template()
    inject_subject_data(prompt, subject_string, subject_name, euee_rules, table_of_contents)

    current_group_number = group_index + 1
    group_block_count = len(group)
    session_id = f"session_{subject_string}_group_{group_index}"
    completed_ids = get_completed_block_ids()

    print(f"\n+-- Group {current_group_number}/{total_groups} "
          f"({group_block_count} blocks) ----------------------")

    inject_target_blocks(prompt, group)

    for block_index, block in enumerate(group):
        block_index_in_group = block_index + 1
        block_id = block.get('block-id_number', block_index)
        block_source = block.get('source', 'unknown')
        block_key = _normalize_block_id(block_id)

        print(f"|")
        print(f"|-- Block {block_index_in_group}/{group_block_count} "
              f"(ID: {block_id}, Source: {block_source})")

        if block_key in completed_ids:
            print(f"|   '-- [RESUME] Already completed — skipping block {block_id}.")
            continue

        # ── Stage 1: BRAINSTORM ────────────────────────────────────────────────
        update_state(
            subject_string, subject_name, total_blocks, total_groups,
            block_id, group_index, group_block_count,
            block_index_in_group, "BRAINSTORM"
        )
        print(f"|   |-- [BRAINSTORM] generating blueprints for block {block_id}...")
        try:
            raw_blueprints = run_brainstorm(prompt, block_id, session_id=session_id)
        except Exception as e:
            print(f"|   '-- [BRAINSTORM] ⚠  LLM error — will retry on resume: {e}")
            telegram_bot.notify_error(f"BRAINSTORM block={block_id}", str(e))
            quarantine_failure(
                "brainstorm_llm_error", block_id, stage="BRAINSTORM",
                details=str(e),
            )
            # Do not mark completed — resume should retry this block
            continue

        blueprints = parse_blueprints(raw_blueprints)

        if not blueprints:
            print(f"|   '-- [BRAINSTORM] ⚠  No valid blueprints returned — quarantining & marking done.")
            quarantine_failure(
                "brainstorm_empty_blueprints", block_id, stage="BRAINSTORM",
                details=raw_blueprints if isinstance(raw_blueprints, (dict, list, str)) else str(raw_blueprints),
            )
            mark_block_completed(block_id)
            completed_ids.add(block_key)
            telegram_bot.notify_block_complete(
                block_id=block_id,
                blueprints=0,
                saved=0,
                visual=0,
                answer_quarantined=0,
                non_visual=0,
                block_index=block_index_in_group,
                total_blocks_in_group=group_block_count,
            )
            continue

        print(f"|   |-- [BRAINSTORM] ✓  {len(blueprints)} blueprint(s) returned.")

        visual_count = 0
        non_visual_count = 0
        saved_count = 0
        answer_q_count = 0
        failure_q_count = 0

        for bp_num, blueprint in enumerate(blueprints, start=1):
            is_visual = coerce_bool(blueprint.get("visual", False), default=False)

            if is_visual:
                visual_count += 1
                print(f"|   |-- [Blueprint {bp_num}/{len(blueprints)}] visual=True → quarantining.")
                quarantine_visual_blueprint(blueprint)
            else:
                non_visual_count += 1
                print(f"|   |-- [Blueprint {bp_num}/{len(blueprints)}] visual=False → processing...")
                result = process_blueprint(
                    blueprint, prompt, block_id,
                    subject_string, subject_name,
                    total_blocks, total_groups,
                    group_index, group_block_count,
                    block_index_in_group, session_id=session_id
                )
                if result == "saved":
                    saved_count += 1
                elif result == "answer_quarantine":
                    answer_q_count += 1
                elif result == "failure_quarantine":
                    failure_q_count += 1

        # Block finished (success and/or quarantines) — durable for resume
        mark_block_completed(block_id)
        completed_ids.add(block_key)

        print(f"|   '-- Block {block_id} done: "
              f"{visual_count} visual quarantined, "
              f"{saved_count}/{non_visual_count} non-visual saved, "
              f"{answer_q_count} answer quarantined, "
              f"{failure_q_count} failure quarantined.")

        telegram_bot.notify_block_complete(
            block_id=block_id,
            blueprints=len(blueprints),
            saved=saved_count,
            visual=visual_count,
            answer_quarantined=answer_q_count,
            non_visual=non_visual_count,
            block_index=block_index_in_group,
            total_blocks_in_group=group_block_count,
        )

    print(f"'-- Group {current_group_number} complete.\n")
