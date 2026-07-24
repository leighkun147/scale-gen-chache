"""
tester.py
─────────────────────────────────────────────────────────────────────────────
Pipeline test switch.

• Starts the ScaleGen pipeline autonomously in a background thread.
• Auto-kills it after 60 seconds (configurable via RUN_DURATION_SECONDS).
• Logs everything — API calls, validation gates, saves, errors — to:
    output/log.txt   (persistent, appended across runs)
• Also streams logs to the console in real time.
• Validates DEEPSEEK_API_KEY from .env before starting.

Usage:
    python3 tester.py            # runs for 60 seconds then stops
    RUN_DURATION=120 python3 tester.py   # override duration (env var)
"""

import os
import sys
import time
import logging
import threading
from datetime import datetime
from dotenv import load_dotenv

# ── Load .env from the project root ──────────────────────────────────────────
_ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_ROOT, ".env"), override=True)

# ── Config ───────────────────────────────────────────────────────────────────
RUN_DURATION_SECONDS = int(os.getenv("RUN_DURATION", 40))
LOG_FILE = os.path.join(_ROOT, "output", "log.txt")
os.makedirs(os.path.join(_ROOT, "output"), exist_ok=True)

# ── Logging Setup ─────────────────────────────────────────────────────────────
def setup_logging():
    """
    Configure the 'pipeline' logger to write to both:
      • output/log.txt  (append mode, full DEBUG detail)
      • stdout          (INFO and above, human-readable)
    """
    fmt = "%(asctime)s | %(levelname)-8s | %(message)s"
    datefmt = "%Y-%m-%d %H:%M:%S"

    logger = logging.getLogger("pipeline")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    # File handler — full detail
    fh = logging.FileHandler(LOG_FILE, mode="a", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
    logger.addHandler(fh)

    # Console handler — INFO and above
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
    logger.addHandler(ch)

    return logger


# ── API Key Validation ────────────────────────────────────────────────────────
def validate_api_key(logger):
    """Check DEEPSEEK_API_KEY is present and looks valid."""
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        logger.critical("✗  DEEPSEEK_API_KEY is MISSING from .env — cannot start pipeline.")
        return False
    if not key.startswith("sk-"):
        logger.warning(f"⚠  DEEPSEEK_API_KEY does not start with 'sk-'. Value: {key[:8]}*** — proceeding anyway.")
    else:
        logger.info(f"✓  DEEPSEEK_API_KEY loaded: {key[:8]}{'*' * (len(key)-8)}")
    return True


# ── Pipeline Thread ───────────────────────────────────────────────────────────
_stop_event = threading.Event()


def pipeline_worker(logger):
    """
    Runs main.initialize_variables() + orchestrator.run_group() in a loop,
    respecting _stop_event so the test switch can cleanly shut it down.
    """
    logger.info("=" * 70)
    logger.info("PIPELINE STARTED (tester.py)")
    logger.info("=" * 70)

    try:
        import main as pipeline_main
        import orchestrator
        import telegram_bot
    except Exception as e:
        logger.critical(f"Failed to import pipeline modules: {e}")
        return

    if telegram_bot.start_listener():
        logger.info("Telegram bot listener started.")
    else:
        logger.warning("Telegram bot disabled — missing TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")

    while not _stop_event.is_set():
        try:
            variables = pipeline_main.initialize_variables()
        except ValueError as e:
            logger.info(f"Pipeline complete — no more subjects: {e}")
            telegram_bot.notify_pipeline_complete()
            break
        except Exception as e:
            logger.error(f"initialize_variables() error: {e}", exc_info=True)
            telegram_bot.notify_error("initialize_variables", str(e))
            break

        subject_string  = variables['subject_string']
        subject_name    = variables['subject_name']
        groups_of_blocks = variables['groups_of_blocks']
        total_blocks = sum(len(g) for g in groups_of_blocks)
        total_groups = len(groups_of_blocks)

        logger.info(f"SUBJECT START: {subject_string} ({subject_name})")
        logger.info(f"  Blocks : {total_blocks}")
        logger.info(f"  Groups : {total_groups}")

        pipeline_main.initialize_subject_start('state.json', subject_string, subject_name)
        telegram_bot.notify_pipeline_started(subject_string, total_blocks, total_groups)

        for group_index, group in enumerate(groups_of_blocks):
            if _stop_event.is_set():
                logger.info("Stop signal received — halting after current group boundary.")
                break
            orchestrator.run_group(group, group_index, variables)

        if not _stop_event.is_set():
            pipeline_main.mark_subject_finished('state.json', subject_string)
            telegram_bot.notify_subject_finished(subject_string)
            logger.info(f"SUBJECT DONE: {subject_string} — moving to next subject.\n")

    logger.info("=" * 70)
    logger.info("PIPELINE STOPPED")
    logger.info("=" * 70)


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    logger = setup_logging()

    # Separator for a new test run
    logger.info("")
    logger.info(f"{'─'*70}")
    logger.info(f"  NEW TEST RUN  —  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info(f"  Duration: {RUN_DURATION_SECONDS}s")
    logger.info(f"{'─'*70}")

    # 1. Validate API key
    if not validate_api_key(logger):
        sys.exit(1)

    # 2. Spin up pipeline in background thread
    worker = threading.Thread(target=pipeline_worker, args=(logger,), daemon=True)
    worker.start()
    logger.info(f"Pipeline thread started. Running for {RUN_DURATION_SECONDS}s...")

    # 3. Count down
    try:
        for remaining in range(RUN_DURATION_SECONDS, 0, -1):
            if not worker.is_alive():
                logger.info("Pipeline thread finished early.")
                break
            if remaining % 10 == 0 or remaining <= 5:
                logger.info(f"  ⏱  {remaining}s remaining...")
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt — stopping pipeline early...")

    # 4. Signal stop and wait for thread to finish cleanly
    logger.info("Sending stop signal to pipeline...")
    _stop_event.set()
    worker.join(timeout=30)

    if worker.is_alive():
        logger.warning("Pipeline thread did not exit within 30s — forcing exit.")
    else:
        logger.info("Pipeline thread exited cleanly.")

    logger.info(f"Test run complete. Full log saved to: {LOG_FILE}")


if __name__ == "__main__":
    main()
