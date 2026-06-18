"""
orchestrator.py
Pipeline controller for the multi-agent EUEE question generation workflow.

Accepts the variables dictionary from main.py and orchestrates the
4-stage agent pipeline (Brainstorm → Generate → Answer → Polish)
across all grouped blocks for a single subject.
"""

import json
from agents.brainstorm import run_brainstorm
from agents.generate import run_generate
from agents.answer import run_answer
from agents.polish import run_polish

# ─── Constants ─────────────────────────────────────────────────────────────────

STATE_FILE = 'state.json'
PROMPT_TEMPLATE_PATH = 'main-prompt.json'


# ─── File I/O Utilities ───────────────────────────────────────────────────────

def load_json(file_path):
    """Load a JSON file and return the parsed object."""
    with open(file_path, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_json(data, file_path):
    """Write data to a JSON file with pretty formatting."""
    with open(file_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# ─── State Management ─────────────────────────────────────────────────────────

def load_state():
    """Load state.json, returning a safe default if missing or corrupt."""
    try:
        return load_json(STATE_FILE)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"started": {}, "finished": [], "current_subject": None}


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
    Called before every LLM invocation so the state reflects
    which block and which agent is currently active.
    """
    state_data = load_state()
    state_data['started'] = {
        'subject_string': subject_string,
        'subject_name': subject_name,
        'total_blocks': total_blocks,
        'total_groups': total_groups,
        'current_block_id_number': current_block_id_number,
        'current_group_index': current_group_index,
        'current_group_block_count': current_group_block_count,
        'current_block_index_in_the_grouped': current_block_index_in_the_grouped,
        'current_worker_Agent': current_worker_agent
    }
    save_json(state_data, STATE_FILE)


# ─── Prompt Assembly ──────────────────────────────────────────────────────────

def load_prompt_template():
    """Load the main-prompt.json skeleton (the 4-dictionary list)."""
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





# ─── Main Orchestration Loop ─────────────────────────────────────────────────

def run_group(group, group_index, variables):
    """
    Process a single group of blocks.

    Accepts:
      - group: list of block dicts
      - group_index: index of this group (0-based)
      - variables: dict from main.py
    """
    # ── Extract variables from the dict ──
    subject_string = variables['subject_string']
    subject_name = variables['subject_name']
    euee_examination_rules_for_subject = variables['euee-rules']
    table_of_contents = variables['chapters']

    total_blocks = sum(len(g) for g in variables['groups_of_blocks'])
    total_groups = len(variables['groups_of_blocks'])

    # ── Load the prompt template ──
    prompt = load_prompt_template()

    # Index 1: inject subject-level data (once per subject)
    inject_subject_data(
        prompt,
        subject_string,
        subject_name,
        euee_examination_rules_for_subject,
        table_of_contents
    )

    current_group_number = group_index + 1
    group_block_count = len(group)

    print(f"\n+-- Group {current_group_number}/{total_groups} "
          f"({group_block_count} blocks) ----------------------")

    # Index 2: inject this group's blocks (once per group)
    inject_target_blocks(prompt, group)

    for block_index, block in enumerate(group):
        current_block_index_in_grouped = block_index + 1
        block_id = block.get('block-id_number', block_index)
        block_source = block.get('source', 'unknown')

        print(f"|")
        print(f"|-- Block {current_block_index_in_grouped}/{group_block_count} "
              f"(ID: {block_id}, Source: {block_source})")

        # --- BRAINSTORM ---
        update_state(
            subject_string, subject_name, total_blocks, total_groups,
            block_id, current_group_number, group_block_count,
            current_block_index_in_grouped, "BRAINSTORM"
        )
        print(f"|   |-- [BRAINSTORM] processing...")
        out_brainstorm = run_brainstorm(prompt, block_id)
        print(f"|   '-- [BRAINSTORM] done.")

        # --- GENERATE QUESTIONS ---
        update_state(
            subject_string, subject_name, total_blocks, total_groups,
            block_id, current_group_number, group_block_count,
            current_block_index_in_grouped, "GENERATE QUESTIONS"
        )
        print(f"|   |-- [GENERATE QUESTIONS] processing...")
        out_generate = run_generate(prompt, out_brainstorm)
        print(f"|   '-- [GENERATE QUESTIONS] done.")

        # --- ANSWER WITH EXPLANATION ---
        update_state(
            subject_string, subject_name, total_blocks, total_groups,
            block_id, current_group_number, group_block_count,
            current_block_index_in_grouped, "ANSWER WITH EXPLANATION"
        )
        print(f"|   |-- [ANSWER WITH EXPLANATION] processing...")
        out_answer = run_answer(prompt, out_generate)
        print(f"|   '-- [ANSWER WITH EXPLANATION] done.")

        # --- FINAL POLISH ---
        update_state(
            subject_string, subject_name, total_blocks, total_groups,
            block_id, current_group_number, group_block_count,
            current_block_index_in_grouped, "FINAL POLISH"
        )
        print(f"|   |-- [FINAL POLISH] processing...")
        final_output = run_polish(prompt, out_answer)
        print(f"|   '-- [FINAL POLISH] done.")

    print(f"'-- Group {current_group_number} complete.\\n")