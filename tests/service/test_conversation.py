"""Independent checks of the second-generation Chinese service-note rules."""

import unittest

from vdc.service.redact import redact


def current(text, **kwargs):
    return redact(text, {}, profile="cn_dialogue_v2", **kwargs)


class ConversationTests(unittest.TestCase):
    def check(self, text, expected, *values):
        evidence = []
        result, counts = current(text, evidence=evidence)
        self.assertEqual(result, expected)
        self.assertEqual([text[e["start"] : e["end"]] for e in evidence], list(values))
        self.assertEqual(sum(counts.values()), len(values))
        self.assertEqual(current(result), (result, {}))

    def test_unambiguous_device_intent_and_alias_are_both_required(self):
        for prefix in ("小度", "欧丽", "歐麗", "奥利"):
            for command in ("请给我煮一杯咖啡", "给我做咖啡。", "请说话！", "请帮忙调低音量"):
                with self.subTest(prefix=prefix, command=command):
                    text = prefix + command
                    self.check(text, text)
        self.check("刘甲请说话！", "[姓名]请说话！", "刘甲")
        self.check("刘甲给我做杯咖啡", "[姓名]给我做杯咖啡", "刘甲")

    def test_candidate_wake_word_in_a_service_message_is_a_person(self):
        for left, right in (
            ("", "请给我回电。"),
            ("", "说话"),
            ("", "说话了。"),
            ("", "请说话，我会记录投诉。"),
            ("同事", "请说话"),
            ("客户", "给我煮咖啡"),
            ("", "请给我发一个短信"),
            ("", "请给我做杯咖啡，稍后取车。"),
            ("技师", "请给我回电"),
            ("工单回访：", "请说话"),
            ("", "请告诉我取车地点。"),
        ):
            with self.subTest(left=left, right=right):
                self.check(left + "欧丽" + right, left + "[姓名]" + right, "欧丽")

    def test_command_cannot_override_same_name_in_source_or_manual_annotation(self):
        text = "欧丽请说话"
        self.assertEqual(
            redact(text, {"欧丽": "owner_name"}, profile="cn_dialogue_v2")[0],
            "[姓名]请说话",
        )
        evidence = []
        self.assertEqual(
            current(text, manual=[(0, 2, "owner_name")], evidence=evidence)[0],
            "[姓名]请说话",
        )
        self.assertEqual(
            evidence, [{"start": 0, "end": 2, "label": "owner_name", "origin": "manual"}]
        )
        self.assertEqual(redact(text, {}, profile="cn_dialogue")[0], "[姓名]请说话")
        with self.assertRaises(ValueError):
            current("欧丽请说话，护照号码ABC1234567")

    def test_service_and_residential_addresses_have_bounded_tails(self):
        for start, place, end in (
            ("取车地点位于", "示例县青石路Ａ座Ｂ座", "，请先联系。"),
            ("取车点是", "青石路B座", "吗？"),
            ("我刚去", "星光路F座", "送配件。"),
            ("办公地点位于", "青石路A座", "，到店前确认。"),
            ("目前住址是", "星光街A座", "所属小区。"),
            ("他的现住址是", "星光街A座", "所属小区。"),
            ("户籍地址是", "青石路B座", "，请核对。"),
            ("登记地址是", "青石路B座", "，请核对。"),
            ("登记住址是", "青石路B座", "，请核对。"),
            ("登记宿舍为", "Ｃ座号楼示例路N座", "单元。"),
            ("寄送地址，单子上写了 ", "星光街A座", " 附近。"),
            ("对应房屋为", "示例街N座D 座号", "，送货已签收。"),
            ("现居住地：是", "示例街C座", "吗？"),
            ("家庭住址", "演示路A座模拟县示例市", "，联系店长。"),
            ("记录上的收址地是", "青石路D座", "，所在城市已确认。"),
            ("联系电话无误，记登住为址", "青石街K座星云县", "。"),
            ("参保地为", "模拟市青石路D座", "，已核对。"),
        ):
            with self.subTest(start=start, place=place):
                self.check(start + place + end, start + "[地址]" + end, place)

    def test_postal_digits_do_not_consume_the_next_contact(self):
        for place in ("青石路S座", "星光街T座k座"):
            for code in ("10000O", "o00001", "01O001", "000001"):
                with self.subTest(code=code):
                    text = "回访住址" + place + code + "，请核对。"
                    got, _ = current(text)
                    self.assertNotIn(code, got)
                    self.assertIn("[地址]", got)
                    self.assertNotIn(place, got)
                    self.assertTrue(got.endswith("，请核对。"))
        self.check(
            "停靠地点位于青石路A座Ｂ座19900000001。",
            "停靠地点位于[地址][电话]。",
            "青石路A座Ｂ座",
            "19900000001",
        )
        self.check(
            "维修地点位于青石路A座qa@example.org。",
            "维修地点位于[地址][邮箱]。",
            "青石路A座",
            "qa@example.org",
        )

    def test_technical_anchors_are_not_customer_destinations(self):
        for message in (
            "设备地址指向回路A座，电压正常。",
            "故障地点位于高速公路B座椅检测点。",
            "诊断地点位于车机线路B座，插针接触不良。",
            "我刚去检查回路N座。",
            "故障记录写了电路D座，未复现。",
            "去测试道路A座椅更换点。",
            "青石路A座附近发生事故。",
            "开过青石路A座公交站。",
            "设备更换地址码，备注只写了插座A座。",
            "住址所在区未填，电源回路C座断电。",
            "我刚去维修厂，检查线路S座送电状态。",
            "办公地点位于服务区，座椅A座连接器坏了。",
        ):
            with self.subTest(message=message):
                self.check(message, message)

    def test_personnel_record_corroborates_both_name_orders(self):
        for role, person, tail in (
            ("巡检人员", "安夏", "，工号QX-04。"),
            ("车辆检查人员", "青禾柳", "，员工编号AX-112。"),
            ("随车人员", "清泉顾", "，联系电话已核实。"),
            ("当班租客", "小溪杨", "，性别不详。"),
            ("资料中缴款人", "明溪张", "，出生日期另附。"),
            ("款缴人", "清溪王", "，性别未登记。"),
            ("询问患者", "清溪杨", "，住号院已核对。"),
            ("客户本人", "青山刘", "，联系电话待确认。"),
            ("本人", "江小甲", "，联系电话已核对。"),
            ("患儿", "安夏林", "，出生日未填。"),
            ("员工全称为", "青溪郑", "，工号为A29。"),
            ("咨询人是", "青溪周", "，身份证号另附。"),
            ("门诊记录：患者", "天蓝林", "，配药员已签收。"),
            ("客户记录：查询人", "青溪杨", "，身份号证未填。"),
            ("承租方为租客", "青溪章", "，身份证号另附。"),
            ("- 团队负责姓人名：", "夏风林", "\n- 负责人联系电话：另附。"),
            ("接车人是员工号QX-94的", "青溪叶", "，工作电话已登记。"),
            ("订单号为WX208，者", "青山郑", "，性别不详。"),
            ("档案照片里有他的", "张甲", "、2000-01-01及编号。"),
            ("乘客", "青叶李", "，M，年龄待填。"),
        ):
            with self.subTest(role=role):
                self.check(role + person + tail, role + "[姓名]" + tail, person)

    def test_an_existing_hold_is_not_overridden_by_a_role_or_noisy_label(self):
        for text in (
            "经办人培训，联系方式另附。",
            "查验记录，经办人：周明远，分机号为527。",
            "驾驶员更换，联系电话需补充。",
            "工单经办人清泉顾，联系电话已核实。",
            "尊敬的车主林甲，您好！",
            "驾驶员青叶李，M，年龄待填。",
        ):
            for profile in ("cn_dialogue", "cn_dialogue_v2"):
                with self.subTest(text=text, profile=profile), self.assertRaises(ValueError):
                    redact(text, {}, profile=profile)

    def test_adjacent_fields_do_not_turn_statuses_and_schedule_words_into_people(self):
        for text in (
            "巡检人员未确认，工号为空。",
            "巡检人员已到店，工号已核对。",
            "缴款人待核实，年龄未知。",
            "维修人员周五到店，工号待定。",
            "维修人员周二下午，工号待定。",
            "巡检人员到齐，联系电话已登记。",
            "随车人员清单，工号见附件。",
            "负责人签收，编号已归档。",
            "接车人同意，电话已记录。",
            "用户分组，工号未填。",
            "客户资料，出生日期缺失。",
            "设备状态正常，编号已登记。",
            "档案照片里有他的车钥匙、2000-01-01以及版本号。",
            "建议检查该车空调系统，车辆编号不变。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_salutations_match_roles_and_independent_right_boundaries(self):
        for head, name, tail in (
            ("尊敬的", "溪林", "2026届毕业生：您好！"),
            ("尊敬的车友", "林甲", "，您好！"),
            ("尊敬的会员", "晴川许", "：您好！"),
            ("亲爱的获奖同学", "芷晴许", "：恭喜您获得本期奖励。"),
            ("同学", "秋叶张", "您好！请查收。"),
            ("亲爱的转学同学学", "文歌陈", "：您好。"),
            ("咨询记录：亲爱的校园卡户用", "晨顾", "：您好。"),
            ("各位2026级新生", "小雨梁", "：您好！"),
            ("各位A7级新生", "青溪许", "：您好！"),
            ("尊敬的V2X组员工", "晓周", "，您好！"),
            ("尊敬的试验中心员工", "晴溪任", "，您的接送班车已安排。"),
            ("尊敬的者患", "竹兰黄", "，您在门诊的登记已确认。"),
            ("尊敬患者", "夏叶朱", "，您已完成登记。"),
            ("有位应聘试车岗位的", "翠章", "先生/女士吗？"),
            ("親愛的員工", "夏葉鄭", "，您好！"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)

    def test_possessives_need_a_specific_subject_or_reservation(self):
        for head, name, tail in (
            ("邮件主题：关于", "芷青杨", "的求职材料。"),
            ("关于", "晓涛王", "的兼职设计岗位申请。"),
            ("关于", "冬陈", "的保养预约确认。"),
            ("通知里写的是“", "娟叶", "的下周三上午十点开庭已调整”。"),
            ("短信上写着“", "月陈", "的明天下午两点交车改为周五”。"),
            ("订单号X9382下的", "明月陈", "的预订已取消。"),
            ("订单号X9382下的", "明月陈", "预的订已取消。"),
            ("交车记录：乘客", "夕阳任", "预订了周五的试驾。"),
            ("租客", "溪杜", "额外租赁停车位。"),
            ("同车的客人", "芷兰唐", "将于明天办理退房。"),
            ("接待的客人", "青溪郁", "于将明天办理入住。"),
            ("提醒员工", "晴云苏", "提交了自己的员工编号。"),
            ("提醒顾客", "安宁阚", "的午餐预订已确认。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)

    def test_no_reversed_surname_guess_without_a_person_cue(self):
        for text in (
            "暖风林已开启，天窗右侧有异响。",
            "外环路负责施工。晴溪任一车道均可通行。",
            "关于变速箱的维修方案。",
            "关于时间表的调整。",
            "关于本周的保养预约。",
            "关于周五上午的试驾预约。",
            "关于明早十点的维修预约。",
            "关于明晨的交车预约。",
            "关于高合的保养预约。",
            "关于哈弗的试驾预约。",
            "关于左前轮的维修预约。",
            "关于丰田的保养预约。",
            "关于下周的试驾安排。",
            "关于今天的预约提醒。",
            "尊敬的员工：您好！",
            "亲爱的各位车友，您好！",
            "亲爱的新同学：您好。",
            "尊敬的维修人员，您好。",
            "同学们您好，车辆已到站。",
            "工单查询：已取消的预订。",
            "客户投诉保养预约失败。",
            "员工名单，您的审批已完成。",
            "车辆编号为AX74，颜色浅蓝，性别未填。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_vehicle_notices_and_staff_handoffs_preserve_local_spelling(self):
        for head, name, tail in (
            ("", "黃清河", "君您好，您的車輛已完成檢修。"),
            ("回訪通知：", "張明川", "君您好，您的車輛已到站。"),
            ("親愛的", "鄭曉雨", "，您的車輛已完成年檢。"),
            ("承辦人 ", "劉曉舟", " 分機 823。"),
            ("查验记录，承办人：", "周明远", "，分机号为527。"),
            ("维修组请假：", "李甲", "（事假半天）"),
            ("班车登记：学生", "陈乙", "这周缺课两次。"),
            ("家長", "張乙", "已繳費。"),
            ("转运记录：病患", "周丙", "於今日上午回診。"),
            ("接车记录：乘客", "赵甲", "今天下午复诊。"),
            ("维护工具的 PR 等", "林甲", " review 完再合。"),
            ("維修記錄 handover 給", "劉甲", "了，他明天值班。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        self.check("出席：許甲、陳乙", "出席：[姓名]、[姓名]", "許甲", "陳乙")
        self.check("記錄：高甲　主席：陳乙", "記錄：[姓名]　主席：[姓名]", "高甲", "陳乙")

    def test_departments_cars_and_status_descriptions_are_not_addressees(self):
        for text in (
            "親愛的客戶，您的車輛已送修。",
            "尊敬的車主您好，請留意保養通知。",
            "君您好，您的車輛已到站。",
            "长安君您好，车辆已到站。",
            "维修部君您好，系统已恢复。",
            "出席：高压组、车队",
            "出席：运营组、安保组",
            "记录：正常 主席：缺席",
            "承办人暂缺，分机号为523。",
            "请假：周五（事假半天）",
            "家长今天已缴费。",
            "学生本周一这周缺课。",
            "等待平台 review 通过。",
            "handover 给车队了，他们稍后回电。",
            "客户查询这周缺课次数。",
            "乘客今天上午回诊。",
            "乘客座椅今天下午复诊。",
        ):
            with self.subTest(text=text):
                self.check(text, text)

    def test_contact_queries_require_a_customer_title_or_a_paired_record(self):
        for head, name, tail in (
            ("您好，请问是", "青禾林", "先生吗？"),
            ("尊敬的", "竹叶高", "女士，您的工单已受理。"),
            ("亲爱的", "亦文朱", "同学：你好！"),
            ("确认一下客户", "青舟柳", "的联系方式。"),
            ("资料：咨询人", "青山张", "，账号已核实。"),
            ("登记入住人", "清雅沈", "，出生日期另附。"),
            ("登记：用户 ", "春溪顾", "，联系邮箱待确认。"),
            ("付款租客", "溪林", "，纳税人识别号另附。"),
            ("授权书：我", "明溪张", "授权银行核对信息。"),
            ("售后回访：你好，我是", "青山丁", "，今年34岁。"),
            ("我预留的账户名是", "小禾李", "，绑定手机号未变。"),
            ("记录：患者", "静顾", "，M，出生日期另附。"),
        ):
            with self.subTest(head=head, name=name):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
        for message in (
            "请问是售后先生吗？",
            "请问是员工本人吗？",
            "请问是保养先生效，还是维修先生效？",
            "请问是周五先生效吗？",
            "查询客户自己的联系方式。",
            "用户登录，联系邮箱已更新。",
            "咨询人更换，账号需要同步更新。",
            "我同意授权银行查阅文件。",
            "我预留的账户名是公司，绑定手机号未变。",
            "我是销售，今年34岁。",
        ):
            with self.subTest(message=message):
                self.check(message, message)

    def test_repeated_label_characters_stay_outside_the_sensitive_span(self):
        for head, name, tail in (
            ("尊敬的的", "陈晴林", "先生，您好！"),
            ("您好，请问是是", "亦文朱", "女士吗？"),
            ("接诊患者者", "清溪林", "，M，出生日期另附。"),
            ("客人人", "晴舟柳", "的账号未变。"),
            ("顾客名姓", "溪林", "，出生日期另附。"),
            ("各位本期新生生", "溪周", "：您好！"),
            ("交接给员工号EX782的的", "溪周", "，联系电话已核实。"),
            ("预约号WX87下的", "陈晴", "的预预订已取消。"),
            ("我是男", "秦甲乙", "，今年24岁。"),
        ):
            with self.subTest(head=head):
                self.check(head + name + tail, head + "[姓名]" + tail, name)
