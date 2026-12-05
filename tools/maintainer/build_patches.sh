#!/usr/bin/env bash
# Regenerate every task's pre/hidden/reference patch from the upstream repositories.
# Maintainers only: the shipped patches were produced with this script.
#
# Usage: tools/maintainer/build_patches.sh <dir-with-clones>
#   where <dir-with-clones> contains full clones named click, ky and commander.js.
set -euo pipefail
UP="${1:?path to directory containing click/, ky/ and commander.js/ clones}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
T="$ROOT/tasks"

d() {  # d <repo> <from> <to> <out> <pathspec...>
  local repo="$1" from="$2" to="$3" out="$4"; shift 4
  mkdir -p "$(dirname "$out")"
  git -C "$UP/$repo" diff --no-color --binary --full-index "$from" "$to" -- "$@" > "$out"
  if [ ! -s "$out" ]; then echo "EMPTY PATCH: $out" >&2; exit 1; fi
  echo "$(wc -l < "$out" | tr -d ' ') lines  ${out#$ROOT/}"
}

# T01 click: drop Python 3.10 (upstream a2b9b2f, snapshot 8abb77a)
d click 8abb77a8432e03ed14a95f972b44f905279415a7 a2b9b2f29580aa253fdbc210718f047a1e98b916 \
  "$T/T01-click-drop-py310/hidden/tests.patch" tests
d click 8abb77a8432e03ed14a95f972b44f905279415a7 a2b9b2f29580aa253fdbc210718f047a1e98b916 \
  "$T/T01-click-drop-py310/reference/solution.patch" . ':!tests' ':!uv.lock'

# T02 ky: beforeRetry may change per-attempt options (upstream 242c327, snapshot d9ddb03)
d ky d9ddb03b444cbb6c10601003ede9269f3885a665 242c32728a4be7eacfa08bca1ae0b209444f83d1 \
  "$T/T02-ky-before-retry-options/hidden/tests.patch" test test-d ':!test/browser.ts'
d ky d9ddb03b444cbb6c10601003ede9269f3885a665 242c32728a4be7eacfa08bca1ae0b209444f83d1 \
  "$T/T02-ky-before-retry-options/reference/solution.patch" source readme.md

# T03 commander: repeated parse() calls (upstream 49423a2, snapshot 497c11d)
d commander.js 497c11d83065567a3b2840bc0800d30e6ab4ed33 49423a288b6561190461bf91231a18085e60dad4 \
  "$T/T03-commander-parse-state/hidden/tests.patch" tests typings/index.test-d.ts
d commander.js 497c11d83065567a3b2840bc0800d30e6ab4ed33 49423a288b6561190461bf91231a18085e60dad4 \
  "$T/T03-commander-parse-state/reference/solution.patch" lib typings/index.d.ts Readme.md

# T04 click: short help stops at abbreviations (upstream f67c2bb, snapshot 6d5bac5)
d click 6d5bac5c712195cbfa9666ba0ecbf0573cdea356 f67c2bb6c2f055c1c7a57cd46c3697fc26a7742e \
  "$T/T04-click-short-help/setup/pre.patch" tests
d click 6d5bac5c712195cbfa9666ba0ecbf0573cdea356 f67c2bb6c2f055c1c7a57cd46c3697fc26a7742e \
  "$T/T04-click-short-help/reference/solution.patch" src CHANGES.md

# T05 ky: extending an object retry with a number (upstream ee3dec1, snapshot 0655b9d)
d ky 0655b9d581869ff3ac0e2ecae432b605c2f45199 ee3dec1ac01db18a6ea245109d2f616433b25660 \
  "$T/T05-ky-retry-extend/setup/pre.patch" test
d ky 0655b9d581869ff3ac0e2ecae432b605c2f45199 ee3dec1ac01db18a6ea245109d2f616433b25660 \
  "$T/T05-ky-retry-extend/reference/solution.patch" source

# T06 click: styled usage prefix wraps early (upstream d946074, snapshot fc6c7c4)
d click fc6c7c47edd6110b6bd5a1a5297b2035214b0cd1 d946074a8fd4bd743dcde12e08e1561f062a2a68 \
  "$T/T06-click-styled-usage-wrap/setup/pre.patch" tests
d click fc6c7c47edd6110b6bd5a1a5297b2035214b0cd1 d946074a8fd4bd743dcde12e08e1561f062a2a68 \
  "$T/T06-click-styled-usage-wrap/reference/solution.patch" src CHANGES.rst

# T07 ky readme and T08 commander naming have no upstream patches (polish tasks).

# T09 click: deprecate parameter names Click 9.0 will refuse (upstream b90faad, snapshot a59f7c6)
d click a59f7c624fb7272e37d97921047dab8bf3ff0675 b90faad1788bc030bb3320938f07c9189f42d7d0 \
  "$T/T09-click-param-name-deprecation/hidden/tests.patch" tests
d click a59f7c624fb7272e37d97921047dab8bf3ff0675 b90faad1788bc030bb3320938f07c9189f42d7d0 \
  "$T/T09-click-param-name-deprecation/reference/solution.patch" src CHANGES.md docs

# T10 ky: maxResponseSize option (upstream 0d59458, snapshot 071a9b9)
d ky 071a9b97d3d149a576c91e0b92532f11aab456c5 0d59458a0a58e1c3d7c6db0ab17ed5c7cd671e47 \
  "$T/T10-ky-max-response-size/hidden/tests.patch" test test-d ':!test/browser.ts'
d ky 071a9b97d3d149a576c91e0b92532f11aab456c5 0d59458a0a58e1c3d7c6db0ab17ed5c7cd671e47 \
  "$T/T10-ky-max-response-size/reference/solution.patch" source readme.md
