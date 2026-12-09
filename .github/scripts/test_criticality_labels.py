#!/usr/bin/env python3
"""Criticality rename (William, 9 Dec 2026): label aliases and rules-file keys.

Run:  python3 -m unittest discover -s .github/scripts -p 'test_*.py' -v
"""
import os
import tempfile
import unittest

import risk_tier as rt

HERE = os.path.dirname(os.path.abspath(__file__))


def pr(*labels):
    return {"labels": [{"name": l} for l in labels]}


class CriticalityNames(unittest.TestCase):
    def test_internal_levels_map_to_three_names(self):
        self.assertEqual([rt.criticality_of(t) for t in (0, 1, 2, 3)], ["low", "low", "mid", "high"])

    def test_display_keeps_old_tier_in_brackets(self):
        self.assertEqual(rt.tier_name(0), "Low (T0)")
        self.assertEqual(rt.tier_name(1), "Low (T1)")
        self.assertEqual(rt.tier_name(2), "Mid (T2)")
        self.assertEqual(rt.tier_name(3), "High (T3)")


class LabelAliases(unittest.TestCase):
    def test_old_labels_escalate_exactly_as_before(self):
        self.assertEqual(rt.label_escalation(pr("tier:0")), 0)
        self.assertEqual(rt.label_escalation(pr("tier:1")), 1)
        self.assertEqual(rt.label_escalation(pr("tier:2")), 2)
        self.assertEqual(rt.label_escalation(pr("tier:3")), 3)

    def test_criticality_labels_escalate(self):
        self.assertEqual(rt.label_escalation(pr("criticality:mid")), 2)
        self.assertEqual(rt.label_escalation(pr("criticality:high")), 3)

    def test_criticality_low_never_escalates_old_t0(self):
        self.assertEqual(rt.label_escalation(pr("criticality:low")), 0)

    def test_highest_label_wins(self):
        self.assertEqual(rt.label_escalation(pr("criticality:low", "tier:2")), 2)
        self.assertEqual(rt.label_escalation(pr("tier:1", "criticality:high")), 3)

    def test_no_label(self):
        self.assertIsNone(rt.label_escalation(pr()))
        self.assertIsNone(rt.label_escalation(pr("verified")))

    def test_ceiling_for_drift(self):
        # criticality:low alone covers old T0 and T1: not drift for a T1 path.
        self.assertEqual(rt.label_ceiling(pr("criticality:low")), 1)
        # an exact old label wins over the ambiguous criticality label
        self.assertEqual(rt.label_ceiling(pr("criticality:low", "tier:0")), 0)
        self.assertEqual(rt.label_ceiling(pr("criticality:mid")), 2)
        self.assertIsNone(rt.label_ceiling(pr("verified")))


class BlockingLabels(unittest.TestCase):
    def base(self, *labels):
        return {
            "number": 7, "state": "open", "draft": False, "user": {"login": "divineforge"},
            "labels": [{"name": l} for l in labels],
            "base": {"ref": "main", "repo": {"full_name": "o/r", "default_branch": "main"}},
            "head": {"sha": "a" * 40, "repo": {"full_name": "o/r"}},
        }

    def test_mid_and_high_block_automerge(self):
        self.assertIsNotNone(rt.merge_blocker(self.base("criticality:mid"), "o/r"))
        self.assertIsNotNone(rt.merge_blocker(self.base("criticality:high"), "o/r"))

    def test_low_does_not_block_by_itself(self):
        self.assertIsNone(rt.merge_blocker(self.base("criticality:low"), "o/r"))
        self.assertIsNone(rt.merge_blocker(self.base("criticality:low", "tier:0"), "o/r"))

    def test_old_tier1_still_blocks(self):
        self.assertIsNotNone(rt.merge_blocker(self.base("criticality:low", "tier:1"), "o/r"))


class SyncLabels(unittest.TestCase):
    def calls(self, labels, level):
        out = []
        rt.sync_labels(7, pr(*labels), level, gh_call=lambda *a: out.append(a))
        return [(a[5], a[6]) for a in out]  # (--add-label/--remove-label, name)

    def test_adds_both_new_and_old_labels(self):
        self.assertEqual(self.calls([], 0), [("--add-label", "criticality:low"), ("--add-label", "tier:0")])
        self.assertEqual(self.calls([], 1), [("--add-label", "criticality:low"), ("--add-label", "tier:1")])
        self.assertEqual(self.calls([], 2), [("--add-label", "criticality:mid"), ("--add-label", "tier:2")])
        self.assertEqual(self.calls([], 3), [("--add-label", "criticality:high"), ("--add-label", "tier:3")])

    def test_old_t0_to_t1_swaps_only_old_label(self):
        self.assertEqual(self.calls(["criticality:low", "tier:0"], 1),
                         [("--remove-label", "tier:0"), ("--add-label", "tier:1")])

    def test_escalation_replaces_criticality(self):
        self.assertEqual(self.calls(["criticality:low", "tier:1"], 2),
                         [("--remove-label", "criticality:low"), ("--remove-label", "tier:1"),
                          ("--add-label", "criticality:mid"), ("--add-label", "tier:2")])

    def test_idempotent(self):
        self.assertEqual(self.calls(["criticality:mid", "tier:2"], 2), [])


class RulesFile(unittest.TestCase):
    def load(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
            fh.write(text)
        try:
            return rt.load_rules(fh.name)
        finally:
            os.unlink(fh.name)

    def test_named_and_numeric_keys_are_equivalent(self):
        named = self.load('default_tier: 1\ntiers:\n  high: ["ads.txt"]\n  mid: [".github/**"]\n  low: ["docs/**"]\n')
        numeric = self.load('default_tier: 1\ntiers:\n  3: ["ads.txt"]\n  2: [".github/**"]\n  0: ["docs/**"]\n')
        self.assertEqual(named["tiers"], numeric["tiers"])
        for p, want in (("ads.txt", 3), (".github/x.yml", 2), ("docs/a.md", 0), ("src/a.go", 1)):
            self.assertEqual(rt.file_tier(p, named)[0], want, p)

    def test_unknown_key_fails_closed(self):
        with self.assertRaises(ValueError):
            self.load('tiers:\n  medium: ["x"]\n')

    def test_duplicate_key_fails_closed(self):
        with self.assertRaises(ValueError):
            self.load('tiers:\n  mid: ["x"]\n  2: ["y"]\n')

    def test_repo_uses_criticality_yml_with_named_keys(self):
        path = os.path.join(HERE, "..", "criticality.yml")
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.join(HERE, "..", "risk-tiers.yml")))
        rules = rt.load_rules(path)
        self.assertEqual(sorted(rules["tiers"]), [0, 2, 3])
        self.assertGreaterEqual(rt.file_tier(".github/criticality.yml", rules)[0], 2)


if __name__ == "__main__":
    unittest.main()
