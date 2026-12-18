# AGENTS.md

- One step means one spec `docs/specs/NN-<topic>.md` and one commit `feat(step-N): ...`. The spec is the source of truth: update it when the code deviates.
- Don't stage or commit. The developer reviews and stages every file.
- Keep the `Makefile` target names and `.github/workflows/hexlet-check.yml`. The Hexlet autotests depend on them.
- Text the bank's client sees (replies, cards, refusals) is in Russian, because the checks match it. Mark every other Russian-dependent spot with `# I18N: <what changes>` for the later move to English.
- Our code keeps our own style, also next to template code: a name says what a value holds or what a function returns or does (`describe_unreachable_services`, `STATE_ERRORS`), and comments are in English and explain why. Template code keeps its style until QA. A template name that Hexlet's checks import stays as an alias at the bottom of the module, under `# POST-QA:` (see `inference/guided.py`).
- Mark a change postponed until after Hexlet's QA with `# POST-QA: <what changes>` at the spot it applies to.
- After changing dependencies run `make install`: it regenerates `requirements.txt`. Hexlet's checker has no uv: it installs that file with pip and runs the Makefile targets with plain `python`.
