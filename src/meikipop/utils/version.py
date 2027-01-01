# meikipop/utils/version.py
"""Which commit of meikipop this is, to tell builds apart that have the same version number."""
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]


def read_commit(root: Path) -> str:
    """Like 'a254234, 2026-12-31'. Empty if the folder is not a git repository."""
    if not (root / '.git').exists():  # an installed copy can be inside of another repository
        return ''

    def git(*arguments):
        return subprocess.run(['git', *arguments], cwd=root, check=True, capture_output=True, text=True, timeout=5,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.strip()
    try:
        commit = git('log', '-1', '--format=%h, %cs')
        return commit + (', changed' if git('status', '--porcelain', '--untracked-files=no') else '')
    except (OSError, subprocess.SubprocessError):
        return ''


@lru_cache(maxsize=1)
def commit() -> str:
    if getattr(sys, 'frozen', False):
        try:
            from meikipop._build import COMMIT  # build.py writes this file
            return COMMIT
        except ImportError:
            return ''
    return read_commit(_ROOT)
