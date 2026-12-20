"""Headless service launcher with automatic bot restart: python service.py."""
from core.service import run_headless

if __name__ == "__main__":
    raise SystemExit(run_headless())
