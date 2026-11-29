from __future__ import annotations

COMMAND_WRITES: dict[str, tuple[str, ...]] = {
    "check": ("tuner:check-run",),
    "close": ("score:phase", "score:position"),
    "effort autonomy": ("score:effort",),
    "idea": ("composer:idea",),
    "place": ("composer:placement",),
    "suite record": ("tuner:check-run",),
    "task land": ("conductor:execution-report", "score:work-item", "tuner:check-run"),
    "task redispatch": ("score:work-item",),
    "verify bind": ("tuner:evidence-binding",),
    "verify unbind": ("tuner:evidence-binding",),
    "wave end": ("score:continuity-question",),
    "wave resolve": ("score:continuity-question", "tuner:check-run"),
    "wave start": ("score:work-item",),
    "workflow amend-check": ("conductor:assignment-amendment", "score:acceptance"),
    "workflow review": ("score:step-review",),
    "workflow start": ("score:run",),
}
