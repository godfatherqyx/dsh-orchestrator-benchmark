# Add `Namespace.muted_all()` context manager

Signals in `blinker` support `with signal.muted():`, which temporarily sets `signal.is_muted = True`. However, `Namespace` has no way to temporarily mute all signals belonging to that namespace.

Add a context manager method `muted_all(self)` on `Namespace` in `src/blinker/base.py`:
- Inside `with ns.muted_all():`, all existing signals in `ns` AND any signals newly created via `ns.signal(...)` during the block must be muted (receivers are not called on `send()`).
- Other `Namespace` instances (and `default_namespace` if `ns` is a separate `Namespace`) must **not** be affected.
- Nested `with ns.muted_all():` blocks must work properly: exiting an inner block must keep signals muted until the outermost block exits.
- Exiting via an exception must still cleanly restore signal mute states.
- Signals that were already muted (`is_muted = True`) before entering `ns.muted_all()` must remain muted after `ns.muted_all()` exits.
- Add unit tests for `Namespace.muted_all()`.

---

Work in the repository in the current directory. Leave your final changes in the working tree; you do not need to commit.
Environment: `.venv` is prepared with `pytest`. Run tests with `.venv/bin/python -m pytest -q`.
