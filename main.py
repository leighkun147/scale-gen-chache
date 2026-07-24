import json
import os
import orchestrator
import telegram_bot

def load_json(file_path):
    """Load JSON file. Returns None if file is empty or doesn't exist."""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            if not content:
                return None
            return json.loads(content)
    except FileNotFoundError:
        return None

def save_json(data, file_path):
    """Save data to JSON file."""
    with open(file_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def load_state(state_file):
    """Load the orchestration state from disk."""
    state_data = load_json(state_file)
    if isinstance(state_data, dict):
        return state_data
    return {}

def save_state(state_file, state_data):
    """Persist the orchestration state to disk."""
    save_json(state_data, state_file)

def ensure_state_sections(state_data):
    """Ensure the expected top-level state sections exist."""
    if not isinstance(state_data.get('started'), dict):
        state_data['started'] = {}
    if not isinstance(state_data.get('finished'), list):
        state_data['finished'] = []
    return state_data

def resolve_subject_string(state_data, list_of_files):
    """Resolve the subject currently being processed.

    Returns None when every subject in list_of_files is finished (pipeline done).
    Prefer an in-progress subject over picking a new one.
    """
    finished = set(state_data.get('finished', []))

    current_subject = state_data.get('current_subject')
    if isinstance(current_subject, str) and current_subject:
        if current_subject not in finished:
            return current_subject

    # Check if started has a subject in progress (flat schema)
    started = state_data.get('started', {})
    if isinstance(started, dict) and started.get('subject_string'):
        in_progress = started['subject_string']
        if in_progress not in finished:
            return in_progress

    # Fall back to first unfinished subject in list_of_files
    for subject_string in list_of_files:
        if subject_string not in finished:
            return subject_string

    # All subjects finished — do NOT restart list_of_files[0]
    return None

def initialize_subject_start(state_file, subject_string, subject_name):
    """Set the subject identity in state.json → started (flat schema).

    If the same subject is already in progress, preserve completed_block_ids
    so mid-subject resume does not reprocess finished blocks.
    """
    state_data = ensure_state_sections(load_state(state_file))
    previous = state_data.get('started') if isinstance(state_data.get('started'), dict) else {}

    completed = []
    if previous.get('subject_string') == subject_string:
        completed = previous.get('completed_block_ids') or []
        if not isinstance(completed, list):
            completed = []

    state_data['current_subject'] = subject_string
    state_data['started'] = {
        'subject_string': subject_string,
        'subject_name': subject_name,
        'completed_block_ids': list(completed),
    }
    save_state(state_file, state_data)

def mark_subject_finished(state_file, subject_string):
    """Store the processed subject in state.json under finished and clear started."""
    state_data = ensure_state_sections(load_state(state_file))
    finished = state_data['finished']

    if subject_string not in finished:
        finished.append(subject_string)

    state_data['finished'] = finished
    state_data['started'] = {}  # Clear — this subject is done
    state_data['current_subject'] = None
    save_json(state_data, state_file)

def count_text_characters(value):
    """Count characters in strings contained in a nested value."""
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(count_text_characters(item) for item in value.values())
    if isinstance(value, list):
        return sum(count_text_characters(item) for item in value)
    return 0

def calculate_block_character_count(block):
    """Count the textual characters inside a block without splitting it."""
    return count_text_characters(block)

def group_blocks_by_character_limit(blocks, char_limit=80000):
    """
    Group blocks into sequential lists so each group stays within char_limit.
    Blocks are kept intact, so a single block may form a one-item group.
    """
    groups = []
    current_group = []
    current_size = 0

    for block in blocks:
        block_size = calculate_block_character_count(block)

        if current_group and current_size + block_size > char_limit:
            groups.append(current_group)
            current_group = []
            current_size = 0

        current_group.append(block)
        current_size += block_size

    if current_group:
        groups.append(current_group)

    return groups

def extract_subject(subject_string):
    """
    Extract subject name from subject_string and capitalize it.
    Example: "biology_09" → "Biology"
    """
    subject_part = subject_string.split('_')[0]  # Get part before underscore
    return subject_part.capitalize()

def initialize_variables():
    """
    Initialize blocks, calibration_rules, chapters, and rules based on state.json.
    If state.json is empty, get the first item from list_of_files.json.
    """
    # Path definitions
    state_file = 'state.json'
    list_of_files_path = 'data/input/list_of_files.json'
    master_atomic_path = 'data/input/master_atomic.json'
    calibration_rules_path = 'config/calibration-rules.json'
    chapters_path = 'config/chapters.json'
    master_rules_path = 'config/master-rules.json'
    
    # Load state.json and list_of_files.json
    state_data = load_state(state_file)
    list_of_files = load_json(list_of_files_path) or []

    # Resolve the subject we are currently processing
    state_data = ensure_state_sections(state_data)
    subject_string = resolve_subject_string(state_data, list_of_files)

    if not subject_string:
        raise ValueError('No subject could be resolved from state.json or list_of_files.json')
    
    # Extract subject name for master_rules lookup (e.g., "biology_09" → "Biology")
    subject_name = extract_subject(subject_string)
    
    # Load all required data
    master_atomic = load_json(master_atomic_path)
    calibration_rules = load_json(calibration_rules_path)
    chapters = load_json(chapters_path)
    master_rules = load_json(master_rules_path)
    
    # Filter blocks from master_atomic.json for the current subject
    grade_part = subject_string.split('_')[1]
    subject_part = subject_string.split('_')[0]
    source_prefix = f"G{grade_part}_{subject_part.capitalize()}.md"
    blocks = [block for block in master_atomic if block.get('source', '') == source_prefix]

    # Split the blocks into context-safe groups without breaking a block
    groups_of_blocks = group_blocks_by_character_limit(blocks, char_limit=80000)
    
    # Get chapters for the current subject
    chapters_data = chapters.get(subject_string, {})
    
    # Get rules for the current subject from EUEE_Universal_Generation_Framework
    rules = master_rules.get('EUEE_Universal_Generation_Framework', {}).get(subject_name, {})
    
    return {
        'subject_string': subject_string,
        'subject_name': subject_name,
        'groups_of_blocks': groups_of_blocks,
        'calibration_rules': calibration_rules,
        'chapters': chapters_data,
        'euee-rules': rules
    }

def main():
    """Main function — continuously processes subjects until all are finished."""
    state_file = 'state.json'

    # Start Telegram command listener (/stats, /status, /blocks, …)
    if telegram_bot.start_listener():
        print("Telegram bot listener started (@scalegen300k_bot).")
    else:
        print("Telegram bot disabled — set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")

    while True:
        try:
            variables = initialize_variables()
        except ValueError:
            # Reached when no more subjects are left to process
            print(f"\n{'='*60}")
            print(f"PIPELINE COMPLETE")
            print(f"All subjects in list_of_files.json have been processed.")
            print(f"{'='*60}\n")
            telegram_bot.notify_pipeline_complete()
            break
        except Exception as e:
            print(f"Error initializing variables: {e}")
            telegram_bot.notify_error("initialize_variables", str(e))
            raise

        subject_string = variables['subject_string']
        subject_name = variables['subject_name']
        groups_of_blocks = variables['groups_of_blocks']

        # Set subject identity in state.json (main.py's responsibility)
        initialize_subject_start(state_file, subject_string, subject_name)

        total_blocks = sum(len(g) for g in groups_of_blocks)
        total_groups = len(groups_of_blocks)

        print(f"\n{'='*60}")
        print(f"STARTING SUBJECT: {subject_string} ({subject_name})")
        print(f"Blocks: {total_blocks}")
        print(f"Groups: {total_groups}")
        print(f"{'='*60}\n")

        telegram_bot.notify_pipeline_started(subject_string, total_blocks, total_groups)

        # Iterate through the groups and hand off to orchestrator
        for group_index, group in enumerate(groups_of_blocks):
            orchestrator.run_group(group, group_index, variables)

        # Mark subject as finished after orchestrator completes all groups
        mark_subject_finished(state_file, subject_string)
        telegram_bot.notify_subject_finished(subject_string)
        print(f"\nSubject '{subject_string}' finished and state updated. Moving to next...\n")

if __name__ == '__main__':
    variables = main()
