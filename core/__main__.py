"""Run the bot without the GUI: python -m core."""
from __future__ import annotations
import asyncio
import logging
import multiprocessing as mp
import sys
from . import ConfigError, Settings, attach_log_handler, load_env_values, make_file_handler, run_bot

def main() -> int:
    mp.freeze_support()
    settings = Settings.from_values(load_env_values())
    if settings.missing():
        sys.exit("Заполните в .env: " + ", ".join(settings.missing()))
    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    attach_log_handler(stream)
    file_handler = make_file_handler(settings)
    if file_handler is not None:
        attach_log_handler(file_handler)
    try:
        asyncio.run(run_bot(settings))
    except KeyboardInterrupt:
        print("BOT DOWN")
    except ConfigError as exc:
        sys.exit(str(exc))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
