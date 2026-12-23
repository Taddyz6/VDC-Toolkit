package vdc

import rego.v1

# 仅对场景及其对应的数据项判定。完整来源和统计口径见 docs/policy.md。
scene_items := {
	"product_test": {
		"test_picture", "test_point_cloud", "test_video", "test_multimodal",
		"simulation_road", "simulation_environment", "simulation_flow",
		"simulation_synthesis", "simulation_replay", "test_scene_file",
	},
	"perception": {
		"camera_picture", "camera_video", "lidar_points", "radar_objects",
		"time_position", "elevation", "inertial", "navigation_map", "coordinate_vectors",
	},
	"vehicle": {"raw_vin", "pseudonym_vin", "iccid", "imei", "imsi", "msisdn"},
	"domestic_pi": {"personal_info"},
}

# true 表示需要核实的布尔事实，数字表示含本数的下限。
rules := {
	"R1": ["any", {"area": true, "area_inferred": true}],
	"R2": ["all", {"geo_inferred": true}],
	"R3": ["all", {"traffic": true, "prefecture_economy": true, "days": 30}],
	"R4": ["any", {"law": true, "law_inferred": true}],
	"R5": ["all", {"face_short_px": 32}],
	"R6": ["all", {"plate_short_px": 16}],
	"R7": ["all", {"domestic_vehicles": 100000}],
	"R8": ["all", {"source_real_hours": 2000}],
	"R9": ["all", {"source_images": 10000000}],
} if input.scene in {"product_test", "perception"}

rules := {
	"VIN": ["all", {"linked_person": true, "outbound_ytd_people": 1000000, "recoverable": true}],
} if {
	input.scene == "vehicle"
	input.item == "pseudonym_vin"
}

rules := {
	"VIN": ["all", {"linked_person": true, "outbound_ytd_people": 1000000}],
} if {
	input.scene == "vehicle"
	input.item != "pseudonym_vin"
}

# 个人信息主体超过 10 万人，不含 10 万。
rules := {
	"PI": ["all", {"domestic_people": 100001}],
} if input.scene == "domestic_pi"

check(key, expected) := value if {
	expected == true
	value := input[key]
	is_boolean(value)
} else := value >= expected if {
	is_number(expected)
	value := input[key]
	is_number(value)
	value >= 0
} else := null

# “或”遇真即可命中，“且”遇假即可排除。只列出影响判断的缺项。
combine(mode, values) if {
	mode == "any"
	true in values
} else := false if {
	mode == "all"
	false in values
} else := null if null in values

else := mode == "all"

outcome(rule) := combine(rule[0], {check(k, n) | some k, n in rule[1]})

state(hits, missing) := "hit" if count(hits) > 0

else := "unknown" if count(missing) > 0

else := "clear_for_tested_rules"

decision := {"state": state(hits, missing), "hits": sort(hits), "missing": sort(missing)} if {
	input.item in scene_items[input.scene]
	hits := {id | some id, rule in rules; outcome(rule) == true}
	missing := {k |
		some rule in rules
		outcome(rule) == null
		some k, expected in rule[1]
		check(k, expected) == null
	}
} else := {"state": "unknown", "hits": [], "missing": ["scene_item_review"]}
