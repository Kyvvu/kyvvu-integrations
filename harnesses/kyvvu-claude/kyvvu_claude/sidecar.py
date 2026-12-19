"""What is left of the retired resident sidecar: the AF_UNIX path limit.

The per-session ``kyvvu-serve`` binds one Unix socket per session
(:mod:`kyvvu_claude.serve_process`), and the kernel caps ``sun_path`` at this
many bytes including the terminating NUL (~104 on macOS, ~108 on Linux);
binding a longer path fails with ``OSError``. The spawn path uses the limit
to turn that failure into a clear refusal instead of a serve that never
answers.
"""

from __future__ import annotations

#: The AF_UNIX path length limit in bytes, terminator included.
_AF_UNIX_PATH_MAX = 104
