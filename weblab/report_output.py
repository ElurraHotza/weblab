"""Publish complete reports without clearing a caller-supplied directory."""
from __future__ import annotations

import json
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path


class ReportError(ValueError):
    pass


_REPLAY_FILE = re.compile(r"step_\d+_\w+\.png|steps\.json|report\.md|geckodriver\.log|"
                          r"misses\.log|mitm_replay\.log|replay_requests\.jsonl|documents\.json")
_ANALYSIS_FILE = re.compile(r"state_\d+(?:\.png|-dom\.html\.txt)|dissect\.json|index\.html|"
                            r"report\.md|geckodriver\.log")


def _check_directory(path: Path, analysis: bool) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise ReportError(f"输出目录包含链接，请选择独立目录 {path}")
    if not path.exists():
        return
    if not path.is_dir():
        raise ReportError(f"输出路径已被文件占用 {path}")
    entries = list(path.iterdir())
    if not entries:
        return
    # Reports have no manifest. Recognize their structure and refuse
    # to replace a mixed directory even if it contains a valid report.
    index, key = ("dissect.json", "states") if analysis else ("steps.json", "steps")
    for entry in entries:
        if entry.is_symlink() or entry.resolve() != entry:
            raise ReportError(f"输出目录含有链接 {entry}")
        if analysis and entry.name in ("_replay", "_pages_replay") and entry.is_dir():
            _check_replay_files(entry)
            continue
        pattern = _ANALYSIS_FILE if analysis else _REPLAY_FILE
        if not entry.is_file() or not pattern.fullmatch(entry.name):
            raise ReportError(f"输出目录含有其他文件，请另选空目录 {path}")
    try:
        data = json.loads((path / index).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get(key), list) and (path / "report.md").is_file():
            return
    except (OSError, ValueError):
        pass
    raise ReportError(f"无法确认旧报告，请另选空目录 {path}")


def _check_replay_files(path: Path) -> None:
    for entry in path.iterdir():
        if entry.is_symlink() or not entry.is_file() or not _REPLAY_FILE.fullmatch(entry.name):
            raise ReportError(f"回放目录含有其他文件，请另选空目录 {path}")


@contextmanager
def report_output(destination: Path, *, analysis: bool):
    path = destination.expanduser().absolute()
    destination = path.parent.resolve() / path.name
    _check_directory(destination, analysis)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".weblab-", dir=destination.parent) as scratch:
        staging = Path(scratch) / "report"
        staging.mkdir()
        yield staging
        _check_directory(destination, analysis)
        previous = Path(scratch) / "previous"
        if destination.exists():
            destination.rename(previous)
        try:
            staging.rename(destination)
        except OSError:
            if previous.exists():
                try:
                    previous.rename(destination)
                except OSError:
                    # A concurrent writer may now own the destination. Keep the
                    # previous report outside the temporary cleanup directory.
                    backup = Path(scratch).with_suffix(".previous")
                    previous.rename(backup)
                    raise ReportError(f"无法替换报告，旧报告已保存到 {backup}")
            raise
