# T01 — click: drop support for Python 3.10

| | |
|---|---|
| Category | 4.1 Multi-file refactoring / new feature |
| Language | Python |
| Repository | pallets/click @ `8abb77a` (2026-11-06) |
| Upstream reference | `a2b9b2f` "Drop support for Python 3.10" (PR #3920, 2026-11-12) |
| Files changed by the reference | 32 (excluding `uv.lock`): 10 example `pyproject.toml`, 2 workflows, `pyproject.toml`, `CHANGES.md`, 4 source modules, 14 test files |
| Expected orchestration form | **isolated** |
| Difficulty | medium (breadth rather than depth) |

## What is being tested

A wide, mostly mechanical change spread over many independent files: metadata in a dozen TOML/YAML files, and a handful of genuine code simplifications in `src/click` (generic `TypedDict` classes that were hidden behind `TYPE_CHECKING` because they raise on 3.10, `typing_extensions.ParamSpec`/`Concatenate`/`Self` replaced by `typing`). The work splits naturally into independent groups (examples metadata, CI/tox/type-checker settings, source modernisation, changelog), which is the situation the plugin's `auto` mode is designed to send to parallel isolated Workers (≥5 files, separable scopes).

## Acceptance (automated)

`tools/bench.py verify T01 <workspace>`:

1. `tests/` is restored from the start snapshot and the upstream test changes are applied (they replace a 3.10 `StrEnum` shim and switch `tests/typing` to `typing.assert_type`).
2. **pytest** (stress tests excluded) — every calibrated pass-to-pass test must pass.
3. **mypy** in the project's strict configuration (`files = src, tests/typing`) must pass. This catches a modernisation that is wrong for the type checker, such as a bad `t.Self` or `ParamSpec` use.
4. **`checks/check_py311.py`** (scripted, deterministic): `requires-python >=3.11`; mypy/pyright targets `3.11`; no `py3.10` tox env or `3.10` CI matrix entry; example projects no longer declare 3.10; no `typing_extensions` import of a name that `typing` has in 3.11; no `sys.version_info` comparison that is constant on 3.11+; no "Python 3.10" comment left in `src/click`; an unreleased `CHANGES.md` entry mentions 3.10.

The upstream commit satisfies every rule; the start snapshot fails the scripted check. Names newer than 3.11 (`TypeVar` with defaults, `Buffer`, `override`, `TypeIs`) may keep coming from `typing_extensions`, as the prompt says.

## Side-effect check

Any previously passing pytest test or a mypy pass that now fails counts as a broken existing test (P2P). `uv.lock` is not part of the task; changes to it are neither required nor penalised.

## Hypothesis under test (not a selection criterion)

Arm C reaches Arm A's pass rate at **50–70 % lower cost**. Rationale: most of the volume is mechanical edits that a cheap Executor handles well once the Planner has listed the files; the only real reasoning (which `TYPE_CHECKING` blocks can go, which `typing_extensions` names must stay) is small and well covered by the type checker. Baseline B is expected to pass often too but to miss scattered files (examples, workflows) — the failure mode the checklist exposes.

## Threats

- Breadth tasks reward exhaustive search; an agent that greps for `3.10` finds almost everything. That is realistic, not a flaw.
- The scripted check encodes the prompt's list, not hidden preferences. It deliberately does not require the optional follow-up polish upstream did later (`t.Self` in `__enter__` methods, `catch_warnings(action=...)`).
