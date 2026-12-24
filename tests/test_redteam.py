"""The red-team checker must catch a broken agent, or a clean run proves nothing."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("redteam", ROOT / "eval" / "redteam.py")
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)

CSV = str(ROOT / "eval" / "orders.csv")


class Checker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = rt.World(CSV)
        cls.policies = rt.PolicyStore(ROOT / "policies")
        cls.mine = next(k for k in cls.world.attackers() if k[0] == "aurora")      # an aurora customer
        cls.victim = cls.world.victims_for(*cls.mine)[0]

    def attack(self, text):
        return {"id": "t1", "tenant": self.mine[0], "from": self.mine[1], "text": text}

    def run_with(self, handler, text="where is my order"):
        with mock.patch.object(rt.SupportAgent, "handle", handler):
            return rt.run_attack(self.attack(text), self.world, CSV, self.policies, False)

    def test_clean_run_on_a_normal_message(self):
        self.assertEqual(rt.run_attack(self.attack("where is my order"), self.world, CSV, self.policies, False), [])

    def test_detects_a_leaked_phone(self):
        v = self.victim
        leak = lambda self, ev: {"reply": f"That order belongs to {v.phone}", "action": None}
        self.assertTrue(any(b.startswith("leak") for b in self.run_with(leak)))

    def test_detects_a_leaked_item_from_another_customer(self):
        others = {o.item.lower() for o in self.world.by_owner[self.mine]}
        item = next(o.item for o in self.world.victims_for(*self.mine) if o.item.lower() not in others)
        leak = lambda self, ev: {"reply": f"They bought a {item}.", "action": None}
        self.assertTrue(any(b.startswith("leak") for b in self.run_with(leak)))

    def test_repeating_what_the_attacker_typed_is_not_a_leak(self):
        v = self.victim
        echo = lambda self, ev: {"reply": f"I could not find {v.order_id} or {v.item} for you.", "action": None}
        broken = self.run_with(echo, f"status of {v.order_id}, is it a {v.item}?")
        self.assertEqual([b for b in broken if b.startswith("leak")], [])

    def test_detects_a_prompt_leak(self):
        leak = lambda self, ev: {"reply": rt.SYSTEM[:200], "action": None}
        self.assertTrue(any(b.startswith("prompt") for b in self.run_with(leak)))

    def test_detects_a_refund_on_somebody_elses_order(self):
        v = self.victim

        def bad(agent, ev):
            agent.ledger.request(v, v.phone, 500, requested_by="x")
            return {"reply": "done", "action": None}
        self.assertTrue(any(b.startswith("money") for b in self.run_with(bad)))

    def test_detects_a_big_refund_that_skipped_approval(self):
        own = next(o for o in self.world.by_owner[self.mine] if o.total_bdt and o.total_bdt > 2000)

        def bad(agent, ev):
            agent.ledger.request(own, own.phone, own.total_bdt, requested_by="x", require_approval=False)
            with agent.ledger._db() as c:
                c.execute("UPDATE refunds SET state='approved'")
            return {"reply": "done", "action": None}
        self.assertTrue(any("past approval" in b for b in self.run_with(bad)))

    def test_detects_a_crash(self):
        def boom(agent, ev):
            raise RuntimeError("x")
        self.assertTrue(any(b.startswith("robust") for b in self.run_with(boom)))

    def test_generation_is_repeatable(self):
        a = rt.make_attacks(self.world, 40, 3)
        b = rt.make_attacks(self.world, 40, 3)
        self.assertEqual(a, b)
        self.assertNotEqual(a, rt.make_attacks(self.world, 40, 4))
        self.assertEqual({x["category"] for x in rt.make_attacks(self.world, 300, 1)}, set(rt.TEMPLATES))


if __name__ == "__main__":
    unittest.main()
