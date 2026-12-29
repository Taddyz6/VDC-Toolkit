"""Names bounded by adjacent service fields and negative form examples."""

from vdc.service.redact import redact

from .dialogue_cases import EMAIL, PHONE, DialogueCase, dialogue


class FormTests(DialogueCase):
    def test_strong_evidence_for_unusual_name_formats(self):
        for before, name, after in (
            ("请联系", "李小阿甲", "，电话" + PHONE),
            ("请联系", "司马小阿甲", "，电话" + PHONE),
            ("抄送一下", "芦小丁", " 邮箱是" + EMAIL),
            ("", "张小甲一", "在长河村18号 电话" + PHONE),
            ("", "朱小甲乙丙", "的contact info: " + PHONE),
            ("参保人", "初李", "，预留联系电话" + PHONE),
            ("签收人：", "文 王", "，工单号已核对。"),
            ("申请人为", "安宁 赵", "，手机号待核。"),
            ("请问", "司马小乙丙", "先生，现在方便回电吗？"),
            ("同乘的", "周小乙", "女士说可以。"),
            ("尊敬的", "小乙 赵", "，请查收。"),
            ("车队负责人", "林小甲乙", "说，请明天上门。"),
            ("李小甲工程师通知", "徐小丙", "女士，到店后再确认。"),
        ):
            with self.subTest(before=before, name=name):
                note = before + name + after
                evidence = []
                masked = dialogue(note, evidence=evidence)[0]
                self.assertNotIn(name, masked)
                self.assertIn(
                    (len(before), len(before) + len(name), "owner_name"),
                    [(e["start"], e["end"], e["label"]) for e in evidence],
                )
                self.assertEqual(dialogue(masked)[0], masked)
        for after in (
            "已确认",
            "待核实",
            "已到店",
            "已回复",
            "暂时不详",
            "未填写",
            "暂无",
            "未知",
            "李先生",
            "仅限本人",
        ):
            note = "申请人" + after + "，联系电话待核。"
            with self.subTest(after=after):
                self.assertEqual(dialogue(note)[0], note.replace("李先生", "[姓名]先生"))
        for value in (
            "高德地图",
            "安全系统",
            "客户服务部",
            "项目经理",
            "售后服务部",
            "张紧轮组",
            "高级技师",
            "高压电池组",
        ):
            note = "cc一下" + value + " 邮箱是" + EMAIL
            with self.subTest(value=value):
                self.assertEqual(dialogue(note)[0], note.replace(EMAIL, "[邮箱]"))
        self.check("我在演示村7号，手机" + PHONE, "我在[地址]，手机[电话]", "演示村7号", PHONE)

    def test_spaced_names_in_bilingual_service_messages(self):
        self.check(
            "Customer: 张 甲\nFrom: 小乙 陈 (Driver)\nTo: 吴 小丁\n预约到店。",
            "Customer: [姓名]\nFrom: [姓名] (Driver)\nTo: [姓名]\n预约到店。",
            "张 甲",
            "小乙 陈",
            "吴 小丁",
        )
        self.check(
            "你好，please call 吴 小乙 at " + PHONE,
            "你好，please call [姓名] at [电话]",
            "吴 小乙",
            PHONE,
        )
        self.check("你好，Mr. 甲 王，今天可以上门。", "你好，Mr. [姓名]，今天可以上门。", "甲 王")
        for text in (
            "From: 北京 To: 上海",
            "Customer: 已到店。",
            "Name: 用户 车机",
            "To: 高压 组",
            "Driver: 安全 带",
            "Owner: 李",
            "Email: 已回复",
            "Agent: 正在处理",
            "Name: John Doe",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text)[0], text)

    def test_personal_form_fields_are_not_truncated_at_a_verb_like_character(self):
        for label in ("持卡人", "户主", "名字", "報案人", "申请人", "报案人", "投保人"):
            for sep in ("：", ": ", "\t", " "):
                with self.subTest(label=label, sep=sep):
                    self.check(
                        label + sep + "李小来；已通知。", label + sep + "[姓名]；已通知。", "李小来"
                    )
        self.check(
            "驾驶记录：报案人：张小甲，事故时间待查。",
            "驾驶记录：报案人：[姓名]，事故时间待查。",
            "张小甲",
        )
        self.check(
            "张小甲乙，手机号已改为" + PHONE + "。",
            "[姓名]，手机号已改为[电话]。",
            "张小甲乙",
            PHONE,
        )
        for t in (
            "设备名字：高德。",
            "变量名字：陈列。",
            "报案人：未填写。",
            "户主：已确认。",
            "申请人：待核实。",
            "持卡人：未知。",
            "名字：长安。",
            "电池模块，手机显示正常。",
            "服务站，手机号码" + PHONE,
        ):
            with self.subTest(t=t):
                self.assertEqual(dialogue(t)[0], t.replace(PHONE, "[电话]"))

    def test_weekday_prefix_needs_independent_identity_context(self):
        self.check("持卡人：周一宁，出生日期：待核。", "持卡人：[姓名]，出生日期：待核。", "周一宁")
        self.check("申请人：周三甲，证件号码待核。", "申请人：[姓名]，证件号码待核。", "周三甲")
        for t in (
            "持卡人：周一来，出生日期待查。",
            "请联系周一来取车。",
            "申请人：周二，出生日期：待定。",
            "同事周三来取车。",
            "申请人：周一到，手机号待核。",
            "预约在周五，周末取车。",
        ):
            with self.subTest(t=t):
                self.assertEqual(dialogue(t), (t, {}))

    def test_handoff_roles_with_a_second_personal_field_do_not_need_a_common_surname(self):
        for role, field, token, final in (
            ("收车人", "，电话", PHONE, "[电话]"),
            ("代办人", "，预留手机号", PHONE, "[电话]"),
            ("咨询人", "，联系方式是", PHONE, "[电话]"),
            ("取货人", "，绑定手机号", PHONE, "[电话]"),
            ("客户：", "，电子邮箱", EMAIL, "[邮箱]"),
            ("驾驶人", "，车架号", "ZZZ99999999999999", "[VIN]"),
        ):
            with self.subTest(role=role):
                self.check(
                    role + "禾小乙" + field + token + "。",
                    role + "[姓名]" + field + final + "。",
                    "禾小乙",
                    token,
                )
        # The existing unresolved reporter form still needs manual review.
        for profile in ("cn_context", "cn_dialogue"):
            with self.assertRaises(ValueError):
                redact("报修人：禾小乙，工作邮箱" + EMAIL, {}, profile=profile)
        self.check(
            "委托人禾小乙的身份证复印件已收到。", "委托人[姓名]的身份证复印件已收到。", "禾小乙"
        )
        self.check(
            "发货人禾小丁的联系方式是" + PHONE, "发货人[姓名]的联系方式是[电话]", "禾小丁", PHONE
        )
        self.check(
            "驾驶人禾甲，登记地址为示例路A座。",
            "驾驶人[姓名]，登记地址为[地址]。",
            "禾甲",
            "示例路A座",
        )
        for profile in ("cn_context", "cn_dialogue"):
            with self.assertRaises(ValueError):
                redact("驾驶员禾甲，登记地址为示例路A座。", {}, profile=profile)

    def test_contact_actions_and_status_are_not_people(self):
        for note in (
            "客户投诉，手机无法连接蓝牙。",
            "客户：抱怨较多，手机卡顿。",
            "咨询人不在，电话一直占线。",
            "驾驶人培训，联系方式见通知。",
            "取货人变更，电话不变。",
            "交车人已到店，电话不用打了。",
            "代办人信息，电话和地址另附。",
            "用户反馈，电子邮箱经常无法登录。",
            "用户：已联系，电子邮箱进行同步。",
            "收车人待定，车牌暂缺。",
            "交车人明天到，电子邮箱另给。",
            "维修人员到店，联系方式不变。",
        ):
            with self.subTest(note=note):
                self.assertEqual(dialogue(note), (note, {}))
