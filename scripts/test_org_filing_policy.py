import json
import unittest

from core.org_filing_policy import decide


class FilingPolicyTests(unittest.TestCase):
    def test_pagination_and_market_branch_replay(self):
        state = {"search:1": {"items": [], "pagination": {"has_more": True}}}
        self.assertEqual(decide("a", "ولیعصر", state)["key"], "search:2")
        state["search:2"] = {"items": [], "pagination": {"has_more": False}}
        resumed = decide("a", "ولیعصر", json.loads(json.dumps(state)))
        self.assertEqual(resumed["request_role"], "MARKET_RESEARCH_MANAGER")
        state["market"] = {}
        self.assertEqual(decide("a", "ولیعصر", state)["decision"], "insufficient")

    def test_verified_candidates_only_and_quality_can_outweigh_price(self):
        rows = [{"code": str(100 + index), "area": "ولیعصر", "is_published": True,
                 "is_rental": False, "ptype": "آپارتمان", "space": 100,
                 "price_per_meter": 100 + index, "link": f"/properties/{100 + index}"}
                for index in range(12)]
        rows[-1]["amenities"] = {"parking": True, "elevator": True, "warehouse": True}
        state = {"search:1": {"items": rows, "pagination": {"has_more": False}}}
        seen = []
        for _ in range(25):
            decision = decide("a", "ولیعصر", state)
            if "decision" in decision:
                break
            seen.append(decision["tool"])
            code = decision["arguments"]["code"]
            state[decision["key"]] = (
                {"data": next(row for row in rows if row["code"] == code)}
                if decision["tool"] == "get_property"
                else {"gallery": [] if code == "100" else ["image"]})
        self.assertEqual(decision["decision"], "review")
        self.assertEqual(len(decision["ranked"]), 10)
        self.assertEqual(decision["ranked"][0]["code"], "111")
        self.assertNotIn("100", [row["code"] for row in decision["ranked"]])
        self.assertIn("get_property_gallery", seen)
