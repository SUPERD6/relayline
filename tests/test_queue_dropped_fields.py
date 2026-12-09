"""`ccx q add --plan` says which per-task fields of a `ccx batch` plan the queue does not keep (#941); a plan without
them prints what it printed before (fakes only)."""
import json

from test_queue_pipeline import QEnv


class TestDroppedFields(QEnv):
    def test_named_fields_are_warned_by_task(self):
        out = self.plan({"tasks": [
            {"id": "a", "brief": "look at a", "cwd": "sub", "tier": "T3", "review": True},
            {"id": "b", "brief": "look at b", "model": "m", "effort": "high"},
            {"id": "c", "brief": "look at c"}]})
        self.assertEqual(len(out["warnings"]), 1, out)
        w = out["warnings"][0]
        self.assertIn("a: cwd, tier, review", w)
        self.assertIn("b: model, effort", w)
        self.assertNotIn("c:", w)
        self.assertEqual(len(out["added"]), 3)                    # the warning drops nothing else
        self.assertNotIn("tier", self.items()[out["added"][0]])   # and it is true: the queue item has no such field

    def test_untitled_task_is_named_by_its_place(self):
        out = self.plan({"tasks": [{"brief": "x"}, {"brief": "y", "tier": "T1"}]})
        self.assertIn("#1: tier", out["warnings"][0])

    def test_empty_values_say_nothing(self):
        out = self.plan({"tasks": [{"id": "a", "brief": "x", "cwd": "", "tier": None}]})
        self.assertNotIn("warnings", out)

    def test_plan_without_those_fields_prints_the_same_keys_as_before(self):
        out = self.plan({"tasks": [{"id": "a", "brief": "x", "minutes": 5},
                                   {"id": "b", "brief": "y", "deps": ["a"], "to": "codex", "mode": "read"}]})
        self.assertEqual(sorted(out), ["added", "ids"])

    def test_it_goes_with_the_other_warnings(self):
        out = self.plan({"pieces": [{"id": "a", "title": "t", "tier": "T2"}]})
        self.assertEqual(len(out["warnings"]), 2, out)            # no brief, and the dropped field
        self.assertTrue(any("tier" in w for w in out["warnings"]))
