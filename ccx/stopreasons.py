"""Why a run stopped, when the reason says nothing about the work. One small module that the web UI (ui), the
ability table (ability) and anything else can share without importing the UI (#1527)."""

# a run that ended for one of these reasons says nothing about whether the work (or a note it carried) was right
NOT_WRONG = {"env", "quota", "capacity", "user_stopped", "over_budget", "max_usd", "policy", "needs_write", "timeout", "no_answer",
             "check_baseline_failed", "main_moved", "changed_outside"}
