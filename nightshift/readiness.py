"""Decide whether a file is *completely* written / transferred.

A file is ready when ALL of these hold:
  1. its name is not a temp/partial/hidden file (rsync ".x.mkv.AbC", "*.part", ...)
  2. size > 0 and (size, mtime) unchanged for `settle` seconds
     - observed continuously by the watcher, or
     - for one-off runs: mtime older than `settle` AND unchanged during a short probe
  3. no process holds it open for writing
     - Windows: exclusive open (share mode 0) must succeed -> exact
     - Linux:   /proc/*/fd scan for write handles (best effort: sees processes of the
                same user, or all when root; SMB/NFS writers on another host are covered by 2.)
"""

import os
import sys
import threading
import time
from pathlib import Path

TEMP_SUFFIXES = (".part", ".partial", ".tmp", ".temp", ".crdownload", ".filepart", ".!qb", ".download", ".swp")


def is_candidate(p: Path) -> bool:
    n = p.name
    return not n.startswith((".", "~$", "~")) and not n.lower().endswith(TEMP_SUFFIXES)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _INVALID = wintypes.HANDLE(-1).value

    def is_locked(p: Path) -> bool:
        # GENERIC_READ, share mode 0 (exclusive), OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
        h = _k32.CreateFileW(str(p), 0x80000000, 0, None, 3, 0x80, None)
        if h == _INVALID:
            return ctypes.get_last_error() in (32, 33)  # sharing / lock violation
        _k32.CloseHandle(h)
        return False
else:
    def is_locked(p: Path) -> bool:
        target = str(p.resolve())
        proc = Path("/proc")
        if not proc.is_dir():
            return False
        for pid_dir in proc.iterdir():
            if not pid_dir.name.isdigit():
                continue
            try:
                for fd in (pid_dir / "fd").iterdir():
                    try:
                        if os.readlink(fd) != target:
                            continue
                        flags = (pid_dir / "fdinfo" / fd.name).read_text().split("flags:")[1].split()[0]
                        if int(flags, 8) & 0o3:  # O_WRONLY | O_RDWR
                            return True
                    except (OSError, IndexError, ValueError):
                        continue
            except OSError:  # other users' processes -> no permission
                continue
        return False


class ReadyTracker:
    """Remembers (size, mtime) observations across polls."""

    def __init__(self):
        self.obs: dict[str, tuple[tuple[int, int], float]] = {}
        self.lock = threading.Lock()

    def _observe(self, p: Path):
        st = p.stat()
        sig = (st.st_size, st.st_mtime_ns)
        with self.lock:
            prev = self.obs.get(str(p))
            if prev is None or prev[0] != sig:
                self.obs[str(p)] = (sig, time.time())
            return self.obs[str(p)], st, prev is None

    def trust(self, files: list[Path]):
        """Files written by a process that has exited (e.g. the clipper) are complete -> skip settle time."""
        with self.lock:
            for p in files:
                try:
                    st = p.stat()
                except FileNotFoundError:
                    continue
                self.obs[str(p)] = ((st.st_size, st.st_mtime_ns), 0.0)

    def filter(self, files: list[Path], settle: float, probe: float = 0) -> tuple[list[Path], list[Path]]:
        """Return (ready, waiting). probe>0: files seen for the first time get a short re-check."""
        ready, waiting, to_probe = [], [], []
        for p in files:
            if not is_candidate(p):
                continue
            try:
                (sig, since), st, first = self._observe(p)
            except FileNotFoundError:
                continue
            now = time.time()
            if st.st_size == 0:
                waiting.append(p)
            elif now - since >= settle:
                ready.append(p)
            elif probe and (now - st.st_mtime) >= settle:
                to_probe.append(p)
            else:
                waiting.append(p)
        if to_probe:
            time.sleep(probe)
            for p in to_probe:
                try:
                    st = p.stat()
                except FileNotFoundError:
                    continue
                sig = (st.st_size, st.st_mtime_ns)
                (ready if sig == self.obs[str(p)][0] else waiting).append(p)
        final = []
        for p in ready:
            (waiting if is_locked(p) else final).append(p)
        return final, waiting
