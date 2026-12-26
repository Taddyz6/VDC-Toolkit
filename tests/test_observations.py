"""Batch evidence must stay distinct from cumulative and legal conclusions."""

import unittest
from fractions import Fraction

from vdc.grading.observations import batch_facts, media_profile, service_profile
from vdc.service.preflight import load_tables


def service(rows, *, extra="", master="ZZZ90000000000001,INT-A"):
    return load_tables(
        {
            "vehicles.csv": ("vin,vehicle_id" + extra + "\n" + master + "\n").encode(),
            "orders.csv": ("order_id,vehicle_id,version,phone,id_card,note\n" + rows).encode(),
            "faults.csv": b"order_id,fault_code,elapsed_seconds\nW1,B01,2\n",
        },
        {},
    )


def asset(kind="video", frames=12, rate="30000/1001"):
    return {
        "frames": frames,
        "width": 960,
        "height": 540,
        **({"fps": rate} if kind == "video" else {}),
        "inventory": {"channels": {kind: 1}, "metadata_entries": 2},
    }


class ObservationTests(unittest.TestCase):
    def test_batch_confirmation_cannot_follow_changed_uploads_or_another_task(self):
        from vdc.grading.automatic import batch_digest, scopes

        p = media_profile("image", [asset("image", 1)])
        sums = {"A001": "a" * 64, "job.json": "x" * 64}
        job = {
            "job_id": "first",
            "auto_grade": {"batch_digest": batch_digest("first", sums, p)},
            "rule_facts": {"scene": "product_test", "item": "test_picture"},
            "inputs": [],
        }
        result = scopes(job, p, {**sums, "job.json": "z" * 64})[0]
        self.assertEqual(result["measured"]["source_images"], 1)
        self.assertNotIn("source_images", job["rule_facts"])
        for other, digests in (
            (job, {**sums, "A001": "b" * 64}),
            ({**job, "job_id": "second"}, sums),
            ({**job, "rule_facts": {**job["rule_facts"], "source_images": 4}}, sums),
        ):
            with self.assertRaises(ValueError):
                scopes(other, p, digests)

    def test_counts_real_values_and_joined_contacts_without_identifiers(self):
        data = service(
            "W1,INT-A,2,19900000001,,\nW2,INT-A,3,,,联系\n",
            extra=",address",
            master="ZZZ90000000000001,INT-A,示例市\nZZZ90000000000002,INT-B,",
        )
        p = service_profile(data, [{"row": 2, "label": "email"}])
        counts = p["metrics"]
        self.assertEqual((counts["valid_vins"], counts["linked_vehicles"]), (2, 1))
        self.assertEqual(counts["linked_orders"], 2)
        self.assertEqual(counts["orders"], 2)
        self.assertEqual(counts["faults"], 1)
        self.assertTrue(counts["personal_signals"])
        labels = {x["key"] for x in p["categories"]}
        self.assertLessEqual(
            {"vin", "vehicle_id", "phone", "address", "note.email", "fault_code"}, labels
        )
        self.assertNotIn("id_card", labels)
        for s in ("ZZZ900", "INT-A", "1990000", "示例市", "linked_person", "outbound_ytd_people"):
            self.assertNotIn(s, str(p))
        self.assertEqual(batch_facts(p), {})

    def test_headers_and_empty_fields_do_not_establish_personal_information(self):
        p = service_profile(service("W1,INT-A,2,,,\n"), [])
        self.assertFalse(p["metrics"]["personal_signals"])
        self.assertEqual(p["metrics"]["linked_orders"], 0)
        self.assertEqual(batch_facts(p), {})

    def test_note_only_personal_information_is_detected_by_origin(self):
        p = service_profile(service("W1,INT-A,2,,,备注\n"), [{"row": 1, "label": "plate"}])
        self.assertTrue(p["metrics"]["personal_signals"])
        self.assertEqual(p["metrics"]["linked_orders"], 1)
        self.assertIn("note.plate", {x["key"] for x in p["categories"]})

    def test_dedup_subject_candidate_only_when_covered_and_well_formed(self):
        identifier = "990000199001010017"
        data = service(f"W1,INT-A,2,,{identifier},\nW2,INT-A,3,,{identifier},\n")
        p = service_profile(data, [])
        self.assertEqual(batch_facts(p), {"domestic_people": 1})
        self.assertNotIn(identifier, str(p))
        self.assertEqual(batch_facts(service_profile(data, [{"row": 1, "label": "id_card"}])), {})
        for v in ("", "bad", identifier[:-1] + "0"):
            data.tables["orders"][1]["id_card"] = v
            self.assertEqual(batch_facts(service_profile(data, [])), {})

    def test_exact_video_duration_does_not_manufacture_images_or_collection_vehicles(self):
        clip = asset()
        clip["inventory"]["channels"].update(audio=1, subtitle=2)
        p = media_profile("video", [clip])
        self.assertEqual(Fraction(p["metrics"]["seconds"]), Fraction(12 * 1001, 30000))
        self.assertEqual(p["metrics"]["frames"], 12)
        self.assertEqual(p["metrics"]["images"], 0)
        self.assertLessEqual(
            {"video", "audio", "subtitle", "metadata"}, {x["key"] for x in p["categories"]}
        )
        candidate = batch_facts(p)
        self.assertEqual(candidate.keys(), {"source_images", "source_real_hours"})
        self.assertAlmostEqual(candidate["source_real_hours"], 12 * 1001 / 30000 / 3600, places=13)
        self.assertEqual(candidate["source_images"], 0)
        self.assertNotIn("domestic_vehicles", str(p))

    def test_image_inventory_counts_files_and_exif_not_coordinates(self):
        image = asset("image", 1)
        image["inventory"]["exif_present"] = True
        p = media_profile("image", [image, image])
        self.assertEqual(batch_facts(p), {"source_images": 2, "source_real_hours": 0})
        self.assertIn("exif", {x["key"] for x in p["categories"]})
        self.assertNotIn("geo_inferred", str(p))
        self.assertNotIn("face_short_px", str(p))

    def test_missing_or_invalid_measurements_cannot_provide_batch_facts(self):
        for kind, entries in (
            ("video", []),
            ("video", [asset(rate="0")]),
            ("video", [asset("image", 1)]),
            ("video", [asset(frames=0)]),
            ("image", [asset()]),
            ("image", [asset("image", 2)]),
        ):
            with self.subTest(kind=kind, entries=entries), self.assertRaises(ValueError):
                media_profile(kind, entries)
