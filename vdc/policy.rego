package vdc

import rego.v1

# 数据项、条文分组与阈值只从同包 criteria.json 读取。
family := f if {
	some f in data.vdc_catalog.families
	input.scene == f.scene
	is_string(f.items[input.item])
}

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

# A false prerequisite excludes exactly this group. A missing prerequisite
# does not hide a known negative, and cannot turn a signal into a hit.
gate(f) := check(f.gate, true) if f.gate

else := true

criterion(f, name) := {"value": value, "missing": sort(gaps)} if {
	test := data.vdc_catalog.tests[name]
	values := {key: check(key, expected) | some key, expected in test[2]}
	body := combine(test[1], {v | some v in values})
	guard := gate(f)
	value := combine("all", {guard, body})
	body_gaps := {key | value == null; body == null; some key, v in values; v == null}
	guard_gaps := {f.gate | value == null; guard == null}
	gaps := body_gaps | guard_gaps
}

state(hits, missing) := "hit" if count(hits) > 0

else := "unknown" if count(missing) > 0

else := "clear_for_tested_rules"

assessment := {"decision": result, "checks": checks} if {
	f := family
	checks := {id: criterion(f, name) | some id, name in f.rules}
	count(checks) == count(f.rules)
	count(checks) > 0
	hits := {id | some id, outcome in checks; outcome.value == true}
	missing := {key | some outcome in checks; some key in outcome.missing}
	result := {"state": state(hits, missing), "hits": sort(hits), "missing": sort(missing)}
} else := {"decision": {"state": "unknown", "hits": [], "missing": ["scene_item_review"]}, "checks": {}}

decision := assessment.decision
