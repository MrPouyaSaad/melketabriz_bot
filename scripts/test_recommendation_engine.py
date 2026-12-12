"""Unit tests for the deterministic pyramid recommendation engine (rec-v2)."""
import unittest

from core.recommendation import (PYRAMID_STAGES, build_taste_profile, cycle_fingerprint,
                                   listing_similarity, needs_fit, next_stage,
                                   score_candidates, select_batch, select_stage,
                                   stage_target, top_similarity)


def card(code, area="ولیعصر", price=5_000_000_000, space=100, rooms=2, floor=2,
         units=2, build="نوساز", doc="سند تک‌برگ", images=("a.jpg",), unverified=()):
    return {"code": str(code), "title": f"خانه {code}", "area_name": area, "price": price,
            "space": space, "rooms": rooms, "floor": floor, "units_per_floor": units,
            "build_type": build, "doc_type": doc, "images": list(images),
            "unverified": list(unverified)}


NEEDS = {"budget_min": 3_000_000_000, "budget_max": 8_000_000_000,
         "area_min": 80, "area_max": 150, "area_names": ["ولیعصر", "یاغچیان"]}


def codes(batch):
    return [str(item["code"]) for item in batch]


class RecommendationEngineTests(unittest.TestCase):
    def test_initial_batch_uses_needs_and_never_shown(self):
        pool = [card(1), card(2, price=7_500_000_000, space=145), card(3, area="یاغچیان"),
                card(4, price=50_000_000_000, space=400), card(5, price=4_900_000_000, space=95)]
        batch = select_batch(pool, [], NEEDS, shown_ids=["2"])
        self.assertEqual(len(batch), 3)
        self.assertNotIn("2", codes(batch))
        self.assertNotIn("4", codes(batch))  # far outside needs loses the first slots

    def test_like_changes_ranking_of_next_batch(self):
        liked = card(1, area="ولیعصر", price=5_000_000_000, space=100, rooms=2)
        similar = card(2, area="ولیعصر", price=5_300_000_000, space=105, rooms=2)
        needs_best = card(3, area="یاغچیان", price=5_500_000_000, space=115, rooms=4, floor=5,
                          build="قدیمی", doc="قولنامه‌ای")
        other = card(4, area="یاغچیان", price=3_100_000_000, space=82, rooms=1, floor=1)
        before = select_batch([similar, needs_best, other], [], NEEDS, shown_ids=["1"])
        self.assertEqual(codes(before)[0], "3")  # needs-centered card first initially
        after = select_batch([similar, needs_best, other], [liked], NEEDS, shown_ids=["1"])
        self.assertIn("2", codes(after)[:2])  # similar-to-liked rises into exploit slots

    def test_shown_never_repeated_across_batches(self):
        pool = [card(i, price=4_000_000_000 + i * 100_000_000, space=90 + i) for i in range(1, 10)]
        liked = [pool[0]]
        first = select_batch(pool, [], NEEDS, shown_ids=[])
        second = select_batch(pool, liked, NEEDS, shown_ids=codes(first))
        third = select_batch(pool, liked, NEEDS, shown_ids=codes(first) + codes(second))
        seen = codes(first) + codes(second) + codes(third)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(third), 3)
        self.assertEqual(select_batch(pool, liked, NEEDS, shown_ids=seen), [])

    def test_multi_like_preserves_both_patterns(self):
        like_a = card(1, area="ولیعصر", price=5_000_000_000, space=100, rooms=2)
        like_b = card(2, area="یاغچیان", price=3_200_000_000, space=85, rooms=1, floor=1)
        near_a = card(3, area="ولیعصر", price=5_200_000_000, space=102, rooms=2)
        near_b = card(4, area="یاغچیان", price=3_300_000_000, space=88, rooms=1, floor=1)
        far = card(5, area="منظریه", price=7_900_000_000, space=149, rooms=5, floor=6)
        batch = select_batch([near_a, near_b, far], [like_a, like_b], NEEDS, shown_ids=["1", "2"])
        self.assertEqual(set(codes(batch)[:2]), {"3", "4"})  # both clusters in exploit slots

    def test_unlike_removes_taste_effect(self):
        liked = card(1)
        similar = card(2, price=5_100_000_000, space=101)
        needs_best = card(3, price=5_500_000_000, space=115, area="یاغچیان")
        pool = [similar, needs_best]
        with_like = codes(select_batch(pool, [liked], NEEDS, shown_ids=["1"]))
        without_like = codes(select_batch(pool, [], NEEDS, shown_ids=["1"]))
        self.assertEqual(with_like[0], "2")
        self.assertNotEqual(without_like[0], "2")
        scores_with = {item["code"]: item for item in score_candidates(pool, [liked], NEEDS)}
        scores_without = {item["code"]: item for item in score_candidates(pool, [], NEEDS)}
        self.assertIsNone(scores_without["2"]["similarity"])
        self.assertGreater(scores_with["2"]["similarity"], 0.9)

    def test_explore_slot_is_relevant_but_different(self):
        liked = card(1, area="ولیعصر", price=5_000_000_000, space=100, rooms=2)
        exploit_a = card(2, area="ولیعصر", price=5_100_000_000, space=101, rooms=2)
        exploit_b = card(3, area="ولیعصر", price=4_900_000_000, space=99, rooms=2)
        explore = card(4, area="یاغچیان", price=6_500_000_000, space=130, rooms=3, floor=4)
        bad_fit = card(5, area="منظریه", price=40_000_000_000, space=500, rooms=6)
        batch = select_batch([exploit_a, exploit_b, explore, bad_fit], [liked], NEEDS, shown_ids=["1"])
        self.assertEqual(codes(batch)[2], "4")

    def test_less_than_three_and_empty_pool(self):
        self.assertEqual(len(select_batch([card(1), card(2)], [], NEEDS, [])), 2)
        self.assertEqual(select_batch([], [], NEEDS, []), [])
        self.assertEqual(select_batch([card(1)], [], NEEDS, ["1"]), [])

    def test_duplicate_candidate_codes_deduped(self):
        batch = select_batch([card(1), card(1), card(2), card(3)], [], NEEDS, [])
        self.assertEqual(codes(batch), ["1", "2", "3"])

    def test_missing_features_are_neutral_not_invented(self):
        sparse = {"code": "9", "title": "بدون مشخصات"}
        rich = card(10)
        self.assertIsNone(listing_similarity(sparse, rich))
        self.assertEqual(needs_fit(sparse, NEEDS), 0.5)
        scored = score_candidates([sparse, rich], [rich], NEEDS)
        by_code = {item["code"]: item for item in scored}
        self.assertIsNone(by_code["9"]["similarity"])
        self.assertEqual(by_code["10"]["similarity"], 1.0)

    def test_taste_profile_derives_from_real_likes(self):
        liked = [card(1, area="ولیعصر", price=4_000_000_000, space=100),
                 card(2, area="ولیعصر", price=6_000_000_000, space=120),
                 card(3, area="یاغچیان", price=5_000_000_000, space=110)]
        profile = build_taste_profile(liked, ["3", "1", "2"], ["1", "2", "3", "4"],
                                      [{"n": 1, "codes": ["1", "2", "3"]}],
                                      [{"type": "like", "code": "1", "at": 1.0}], 123.0)
        self.assertEqual(profile["algo_version"], "rec-v2")
        self.assertEqual(profile["liked_codes"], ["1", "2", "3"])
        self.assertEqual(profile["derived"]["areas"], {"ولیعصر": 2, "یاغچیان": 1})
        self.assertEqual(profile["derived"]["price_median"], 5_000_000_000)
        self.assertEqual(profile["derived"]["space_median"], 110)

    def test_cycle_fingerprint_tracks_filter_changes(self):
        base = dict(NEEDS)
        self.assertEqual(cycle_fingerprint(base), cycle_fingerprint(dict(base)))
        changed = dict(base, budget_max=9_000_000_000)
        self.assertNotEqual(cycle_fingerprint(base), cycle_fingerprint(changed))
        reordered = dict(base, area_names=["یاغچیان", "ولیعصر"])
        self.assertEqual(cycle_fingerprint(base), cycle_fingerprint(reordered))

    def test_pyramid_stage_targets_and_order(self):
        self.assertEqual(PYRAMID_STAGES, ("discovery", "refinement", "precision", "final"))
        self.assertEqual([stage_target(stage) for stage in PYRAMID_STAGES], [6, 4, 2, 2])
        self.assertEqual(next_stage("discovery"), "refinement")
        self.assertEqual(next_stage("refinement"), "precision")
        self.assertEqual(next_stage("precision"), "final")
        self.assertIsNone(next_stage("final"))
        self.assertEqual(next_stage("unknown-stage"), "discovery")

    def test_discovery_returns_six_without_repeats(self):
        pool = [card(i, price=4_000_000_000 + i * 150_000_000, space=85 + i * 3,
                     area="ولیعصر" if i % 2 else "یاغچیان") for i in range(1, 13)]
        batch = select_stage(pool, [], NEEDS, shown_ids=["3"], stage="discovery")
        self.assertEqual(len(batch), 6)
        self.assertEqual(len(set(codes(batch))), 6)
        self.assertNotIn("3", codes(batch))

    def test_refinement_returns_four_with_explore_slot(self):
        liked = card(1, area="ولیعصر", price=5_000_000_000, space=100, rooms=2)
        pool = [
            card(2, area="ولیعصر", price=5_100_000_000, space=101, rooms=2),
            card(3, area="ولیعصر", price=4_900_000_000, space=99, rooms=2),
            card(4, area="یاغچیان", price=6_500_000_000, space=130, rooms=3, floor=4),
            card(5, area="ولیعصر", price=4_800_000_000, space=98, rooms=2),
            card(6, area="ولیعصر", price=5_200_000_000, space=102, rooms=2),
        ]
        batch = select_stage(pool, [liked], NEEDS, shown_ids=["1"], stage="refinement")
        self.assertEqual(len(batch), 4)
        self.assertEqual(len(set(codes(batch))), 4)
        self.assertTrue({"2", "3"}.issubset(set(codes(batch))))
        self.assertEqual(codes(batch)[3], "4")  # bounded exploration pick stays relevant

    def test_precision_and_final_pick_pure_top_two(self):
        liked = card(1, area="ولیعصر", price=5_000_000_000, space=100, rooms=2)
        best = card(2, area="ولیعصر", price=5_050_000_000, space=100, rooms=2)
        second = card(3, area="ولیعصر", price=5_400_000_000, space=108, rooms=2)
        needs_only = card(4, area="یاغچیان", price=5_500_000_000, space=115, rooms=4, floor=5)
        pool = [needs_only, second, best]
        for stage in ("precision", "final"):
            batch = select_stage(pool, [liked], NEEDS, shown_ids=["1"], stage=stage)
            self.assertEqual(codes(batch), ["2", "3"], stage)

    def test_pyramid_never_repeats_across_stages(self):
        pool = [card(i, price=3_500_000_000 + i * 200_000_000, space=82 + i * 2,
                     rooms=1 + (i % 4), area="ولیعصر" if i % 3 else "یاغچیان")
                for i in range(1, 25)]
        shown, sizes = [], []
        liked = []
        for stage in PYRAMID_STAGES:
            batch = select_stage(pool, liked, NEEDS, shown_ids=shown, stage=stage)
            sizes.append(len(batch))
            shown += codes(batch)
            if not liked and batch:
                liked = [batch[0]]
        self.assertEqual(sizes, [6, 4, 2, 2])
        self.assertEqual(len(shown), len(set(shown)))
        extra = select_stage(pool, liked, NEEDS, shown_ids=shown, stage="final")
        self.assertEqual(len(extra), 2)
        self.assertTrue(set(codes(extra)).isdisjoint(set(shown)))

    def test_small_pool_truncates_stage_batches(self):
        pool = [card(1), card(2), card(3)]
        self.assertEqual(len(select_stage(pool, [], NEEDS, [], "discovery")), 3)
        self.assertEqual(len(select_stage(pool, [], NEEDS, [], "final")), 2)

    def test_top_similarity_helper(self):
        liked = card(1, price=5_000_000_000, space=100)
        near = card(2, price=5_050_000_000, space=101)
        far = card(3, price=12_000_000_000, space=300, rooms=6)
        self.assertGreater(top_similarity([far, near], [liked]), 0.85)
        self.assertIsNone(top_similarity([near], []))
        self.assertIsNone(top_similarity([], [liked]))


if __name__ == "__main__":
    unittest.main()
