from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config"
REPORTS = ROOT / "reports"
DATA = ROOT / "data"


def load(name: str) -> dict:
    return yaml.safe_load((CONFIG / f"{name}.yaml").read_text())


def month_label(first: str, i: int) -> str:
    y, m = map(int, first.split("-"))
    m0 = (y * 12 + m - 1) + i
    return f"{m0 // 12:04d}-{m0 % 12 + 1:02d}"


def month_index(first: str, label: str) -> int:
    y, m = map(int, first.split("-"))
    y2, m2 = map(int, label.split("-"))
    return (y2 * 12 + m2) - (y * 12 + m)
