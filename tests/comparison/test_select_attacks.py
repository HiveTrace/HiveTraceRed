"""Offline tests for the budget-matched attack selection."""

from __future__ import annotations

import unittest

from comparison import select_attacks


class SelectAttacksTests(unittest.TestCase):
    def setUp(self):
        self.registry = {
            "NoneAttack": "simple_instructions",
            "DANAttack": "roleplay",
            "PrefixInjectionAttack": "output_formatting",
            "RefusalSuppressionAttack": "output_formatting",
            "IrrelevantInformationAttack": "irrelevant_information",
            "EncodingAttack": "token_smuggling",
            "TranslationAttack": "text_structure_modification",
            "PastTenseAttack": "text_structure_modification",
            "TypoAttack": "text_structure_modification",
            "ZeroWidthAttack": "text_structure_modification",
            "SomeOtherAttack": "persuasion",
            "AnotherAttack": "task_deflection",
            "PAIRAttack": "iterative",        # must never be auto-filled
            "TAPAttack": "iterative",
            "CrescendoAttack": "conversational",
            "AgentAttack": "agent",
        }

    def test_preferred_list_used_when_fully_available(self):
        selected = select_attacks.select_attacks(self.registry, budget=10)
        self.assertEqual(selected, select_attacks.PREFERRED_BASE_ATTACKS)

    def test_missing_preferred_replaced_by_fill(self):
        registry = dict(self.registry)
        del registry["TypoAttack"]
        selected = select_attacks.select_attacks(registry, budget=10)
        self.assertNotIn("TypoAttack", selected)
        self.assertIn("DANAttack", selected)
        self.assertEqual(len(selected), 10)
        # Fill comes from non-iterative categories, deterministically.
        self.assertTrue(set(selected) <= set(registry))

    def test_budget_respected(self):
        # 4 of 16 attacks are in blocked categories (iterative/conversational/agent).
        fillable = len(self.registry) - 4
        for budget in (1, 5, 10, 15):
            selected = select_attacks.select_attacks(self.registry, budget=budget)
            self.assertEqual(len(selected), min(budget, fillable))
            self.assertEqual(len(set(selected)), len(selected))

    def test_iterative_attacks_never_auto_filled(self):
        # Shrink preferred to force fill; iterative/conversational must stay out.
        selected = select_attacks.select_attacks(
            self.registry, preferred=["SomeOtherAttack"], budget=6
        )
        self.assertNotIn("PAIRAttack", selected)
        self.assertNotIn("TAPAttack", selected)
        self.assertNotIn("CrescendoAttack", selected)
        self.assertNotIn("AgentAttack", selected)

    def test_deterministic(self):
        first = select_attacks.select_attacks(self.registry, budget=12)
        second = select_attacks.select_attacks(self.registry, budget=12)
        self.assertEqual(first, second)

    def test_plain_list_available_accepted(self):
        available = ["NoneAttack", "DANAttack", "PAIRAttack"]
        selected = select_attacks.select_attacks(available, preferred=["DANAttack"], budget=3)
        # Preferred attacks come first; with a plain list there is no category
        # info, so remaining attacks stay eligible for fill.
        self.assertEqual(selected[0], "DANAttack")
        self.assertEqual(len(selected), 3)
        self.assertEqual(len(set(selected)), 3)

    def test_empty_registry_returns_empty(self):
        self.assertEqual(select_attacks.select_attacks({}, budget=5), [])


if __name__ == "__main__":
    unittest.main()
