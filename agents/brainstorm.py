"""
agents/brainstorm.py — Stage 1: BRAINSTORM
"""
import copy
import logging
from llm_client import call_llm

logger = logging.getLogger("pipeline")


def run_brainstorm(base_prompt, block_id, session_id=None):
    """
    Stage 1 — BRAINSTORM

    Sends the prompt + BRAINSTORM command to DeepSeek.
    The LLM analyzes the Target_blocks list (Index 2) and generates
    as many unique question blueprints as possible for the given block_id.

    Returns : list of blueprint dicts, each containing:
      - block_id                   (str)
      - source_chapter             (str, format: subjectname_grade_chapter_subchapter)
      - question_content_and_target (str)
      - difficulty_level           (int, 1–15)
      - visual                     (bool)
      - visual_location            ("question" | "options" | "explanation" | null)
    """
    prompt = copy.deepcopy(base_prompt)
    prompt.append({
        "BRAINSTORM": {
            "target_block_id": block_id
        }
    })

    logger.info(f"[BRAINSTORM] Calling LLM for block_id={block_id}")
    result = call_llm(prompt, agent_name="BRAINSTORM", session_id=session_id)

    if isinstance(result, list):
        logger.info(f"[BRAINSTORM] Received {len(result)} blueprint(s).")
        return result
    elif isinstance(result, dict):
        # The LLM sometimes wraps the list in a dict, e.g., {"blueprints": [...]}
        for key, value in result.items():
            if isinstance(value, list):
                logger.info(f"[BRAINSTORM] Extracted {len(value)} blueprint(s) from dict key '{key}'.")
                return value
        logger.warning(f"[BRAINSTORM] Expected list, got dict with keys: {list(result.keys())}. Returning [].")
        return []

    logger.warning(f"[BRAINSTORM] Expected list, got {type(result).__name__}. Returning [].")
    return []