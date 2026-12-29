"""Conversation participants, callbacks and speech acts in service notes."""

from .dialogue_cases import DialogueCase, dialogue


class SpeakerTests(DialogueCase):
    def test_speakers_and_handoffs_without_phone_identifiers(self):
        self.check(
            "服务顾问：谁能接车？\n小陈：我在路上。\n赵小甲：我去。\n小陈：好的。",
            "服务顾问：谁能接车？\n[姓名]：我在路上。\n[姓名]：我去。\n[姓名]：好的。",
            "小陈",
            "赵小甲",
            "小陈",
        )
        for before, name, after in (
            ("随车技师", "王小乙", "已经到了。"),
            ("回访时请联系", "田甲", "，谢谢。"),
            ("刚才跟同事", "佟小甲", "约好取车。"),
            ("这次是我朋友", "阿明", "帮忙送修的。"),
            ("", "李小甲", "说车辆已经到店。"),
            ("昨天和", "欧阳小甲", "一起做了检查。"),
            ("我叫", "小余", " 手机已关机。"),
            ("签收人写的是", "李小丁", "。"),
            ("客服：请问", "丁小乙", "女士，方便通电话吗？"),
            ("请帮忙通知", "小林", "，今晚再来。"),
            ("签收人名字是", "罗小乙", "，请核对。"),
            ("我是", "阿鹏", "，我去取车。"),
            ("您好，这边是", "赵小丁", "工程师。"),
            ("到店问一下", "张", "师傅，谢谢。"),
        ):
            with self.subTest(before=before):
                self.check(before + name + after, before + "[姓名]" + after, name)

    def test_speaker_labels_and_vehicle_language_are_preserved(self):
        for body in (
            "客服：你好。客户：车机黑屏。司机：重启了。",
            "工程师：收到。维修顾问：请明天再来。",
            "高压：正常。电池：低温。故障：冷车异响。",
            "马达：每分钟一千转。方向：正常。方向盘：有异响。",
            "车辆信息：正常。车架号已核验。",
            "上汽：售后回访。长安：诊断。小鹏：新车型上市。",
            "小区：剩余车位不足。小车：暂停通行。明天：暂停营业。",
            "温度：正常，冷却液：补充完毕。",
            "时间：周五，地点：维修站。备注：车辆尚未到店。",
            "速度: 20km/h，CAN: bus off，CPU: idle，USB: OFF。",
            "操作记录：已通知客户，维修技师已联系同事。",
            "我的朋友今天去提车，我的同事明天过去。",
            "请联系售后，和客服一起核查。请联系公司。",
            "请通知我一下，车机显示蓝屏。",
            "我和同事一起去充电。小车说的是小型乘用车。",
            "和小区一起协商增设充电桩。",
            "跟小鹏一起测试高压控制器。",
            "请联系上海服务站。",
            "请联系高德，明早再试。",
            "行驶途中发现车身抖动。我的朋友们说发动机声音异常。",
            "高中同学聚会后，车辆无法启动。",
            "请联系申请人。申请人：我在门口。",
            "张紧力：正常。项目组：等待反馈。",
            "刚才测试包裹已放入后备箱。",
            "康复的过程比较慢，暂不驾驶。",
            "常州去南京，沈阳去大连。",
            "工单已分配给高级工程师。",
            "配置提示：请联系 admin。",
            "请问技师，电话会议什么时候开始？",
            "确认一下这位先生，哪里不方便？",
        ):
            with self.subTest(body=body):
                self.assertEqual(dialogue(body), (body, {}))

    def test_generic_service_terms_are_not_participants(self):
        for term in (
            "高音",
            "安全带",
            "高尔夫",
            "张紧轮",
            "顾客",
            "关门",
            "安装",
            "成功",
            "成员",
            "单元",
            "明晚",
            "高速上",
            "解锁",
        ):
            for message in (f"{term}：我来核实。", f"通知{term}一起处理。", f"请联系{term}。"):
                with self.subTest(term=term):
                    self.assertEqual(dialogue(message), (message, {}))

    def test_service_names_with_delivery_and_car_possession(self):
        for before, name, after in (
            ("这是", "陈小甲", "的车，麻烦取一下。"),
            ("", "李小乙", "的车钥匙在前台。"),
            ("", "王小丙", "住在测试西路。"),
            ("亲爱的", "刘小丁", "，请确认取车时间。"),
            ("尊敬的 ", "郭 小乙", "，您好。"),
            ("签收人（", "张小乙", "先生）已到店。"),
            ("请致电", "赵小乙", "告知维修进度。"),
            ("麻烦联系", "李小丁", "处理这个订单。"),
            ("保单上的名字是", "陈小甲", "，请核对。"),
            ("请安排送修，由", "王小甲", "签收。"),
            ("我朋友", "欧阳甲", "推荐的这家店。"),
            ("我同事", "黄乙", "会过来拿钥匙。"),
            ("登记的取件人是", "冯小甲", "。"),
            ("负责人的名字叫", "郑小甲", "。"),
            ("请问", "曹甲", "的车辆修好了吗？"),
        ):
            with self.subTest(before=before, after=after):
                tail = "住在[地址]。" if after.startswith("住在") else after
                terms = (name, "测试西路") if after.startswith("住在") else (name,)
                self.check(before + name + after, before + "[姓名]" + tail, *terms)

    def test_person_role_and_follow_up_verbs_are_independent_cues(self):
        for before, name, after in (
            ("请给", "陈小甲", "打电话，让他带上钥匙。"),
            ("师傅说多亏", "杨小丁", "帮忙。"),
            ("接车的是我老婆", "唐小甲", "，我还没到。"),
            ("接车人叫", "姜小甲", "，请安排到店。"),
            ("刚才跟同部门的", "谢小丙", "一起出去了。"),
            ("我同事", "唐甲", "刚联系我了。"),
            ("我有个朋友，叫", "赵小乙", " 她会签收。"),
            ("由", "吴小甲", "统计好之后转交。"),
            ("我朋友", "李小乙", "看完视频后表示没问题。"),
            ("联系行政", "杨乙", "，让他确认。"),
            ("取件人是", "王小丁", "，绑定手机待核实。"),
            ("尊敬的先生 ", "样例 赵", "，请确认。"),
        ):
            with self.subTest(before=before, name=name):
                self.check(before + name + after, before + "[姓名]" + after, name)

    def test_diagnostic_keys_are_not_speakers(self):
        for key in (
            "temperature",
            "Voltage",
            "pressure",
            "Battery",
            "Status",
            "location",
            "Action",
            "Model",
            "Brake",
            "Drive",
            "Vin",
            "motor",
            "DTC",
            "回路",
            "水温",
            "方位",
            "高速公路",
            "工况",
            "雷达",
            "里程",
            "油温",
            "车速",
            "空调",
            "气压",
        ):
            for status in ("正常。", "检测到异常，请检修。", "当前需要保养。"):
                with self.subTest(key=key, status=status):
                    note = key + "：" + status
                    self.assertEqual(dialogue(note), (note, {}))
        self.check(
            "Alice：我去接车。Bob: 好的，一会见。",
            "[姓名]：我去接车。[姓名]: 好的，一会见。",
            "Alice",
            "Bob",
        )
        self.check("Alice：你好。请联系James。", "[姓名]：你好。请联系[姓名]。", "Alice", "James")
        self.check("李小甲：正常。", "[姓名]：正常。", "李小甲")
        # An all-letter value can still be a VIN, even next to a status word.
        self.check("ABCDEFXABCDEFGHJK：正常。", "[VIN]：正常。", "ABCDEFXABCDEFGHJK")

    def test_repeated_latin_speaker_needs_evidence_in_the_same_note(self):
        self.check(
            "Alice：门店尚未确认。\nBob：师傅说可以。\nAlice：我马上到。",
            "[姓名]：门店尚未确认。\n[姓名]：师傅说可以。\n[姓名]：我马上到。",
            "Alice",
            "Bob",
            "Alice",
        )
        for note in ("Alice：门店尚未确认。", "Current：异常。\nCurrent：过流。"):
            self.assertEqual(dialogue(note), (note, {}))

    def test_spoken_contact_requests_without_literal_phone_or_email(self):
        for left, name, right in (
            ("请给", "赵小甲", "发一封电子邮件，告知取车时间。"),
            ("收到来自", "陈乙", "的邮件了吗？"),
            ("麻烦帮我回复", "孙小甲", "的最新邮件。"),
            ("刚才电话打给", "李小甲", "。"),
            ("把检查单通过邮件发给", "张小乙", "，谢谢。"),
            ("发送一封电子邮件给", "吴小丙", "。"),
            ("转发这条短信给", "周甲", "。"),
            ("请给", "小明", "发条短信。"),
            ("查询一下", "王小甲", "手机号。"),
            ("", "林小乙", "的电话号码是多少？"),
            ("我有", "许小丁", "的新电子邮件吗？"),
            ("帮我查询", "欧阳小甲", "的联系方式。"),
            ("明天与", "赵小丁", "的预约改到三点。"),
            ("下午和", "阿明", "的会议还开吗？"),
            ("请问", "刘乙", "的生日是哪天？"),
            ("帮忙给", "小李", "打个电话。"),
            ("查一下来自", "曾小甲", "的新邮件。"),
            ("给", "陈新", "发邮件吧。"),
            ("", "林云", "发的消息在哪里？"),
            ("今天与", "黄小甲", "会面。"),
        ):
            with self.subTest(left=left, name=name, right=right):
                self.check(left + name + right, left + "[姓名]" + right, name)
        for t in (
            "请给售后发邮件。",
            "麻烦帮我回复门店的邮件。",
            "请给顾问打个电话。",
            "收到来自长安的最新邮件了吗？",
            "请转发这条短信给客户。",
            "高压系统的联系方式。",
            "高德发的消息在哪里？",
            "明天与同事的会议还开吗？",
            "刚收到来自上汽的邮件。",
            "收到来自系统的消息。",
            "查询一下服务站的手机号。",
            "车辆的邮件配置。",
            "明天和朋友的预约。",
            "收到来自小鹏的新邮件。",
            "回复邮箱地址。",
            "我想查看来自平台的通知。",
            "给公司发邮件，联系服务站。",
            "我想查看今天的邮件。",
            "查询一下手机电量。",
            "查询一下高压的状态。",
            "请给大家发条短信。",
            "查一下维修顾问的电话。",
            "发送电子邮件给客服。",
        ):
            with self.subTest(text=t):
                self.assertEqual(dialogue(t), (t, {}))

    def test_addressee_and_meeting_cues_preserve_devices_and_organizational_names(self):
        for before, name, after in (
            ("请向", "陈乙", "发送一封确认邮件。"),
            ("邮件给", "许小丙", "发送一份维修清单。"),
            ("我今天和", "阿明", "有会议吗？"),
            ("我想查看来自", "张小丁", "最近的回复。"),
            ("查看", "李小甲", "发送的最后一封邮件。"),
            ("请给", "约翰", "发送电子邮件。"),
            ("来自", "杰克", "的电子邮件。"),
            ("", "迈克", "的电话号码是多少？"),
            ("请给", "玛丽", "打个电话。"),
            ("帮我找个时间与", "张小甲", "开会。"),
            ("查看", "李小甲", "的聊天记录。"),
            ("", "罗小甲", "回复我了吗？"),
            ("告诉我", "欧阳小甲", "的号码。"),
            ("麻烦查查", "田小乙", "发给我的邮件。"),
        ):
            with self.subTest(before=before, name=name, after=after):
                self.check(before + name + after, before + "[姓名]" + after, name)
        for text in (
            "请向电机发送控制命令。",
            "给车辆发送维修提醒。",
            "给方向盘发送控制指令。",
            "向用户发送确认函。",
            "回复系统发送的消息。",
            "给后台发送数据。",
            "查看来自特斯拉的邮件。",
            "告诉我客服电话。",
            "收到来自奥迪的邮件了吗？",
            "查看来自别克的消息。",
            "查看来自凯迪拉克的回复。",
            "给小程序发送消息。",
            "给同事发消息。",
            "给平台发送一封邮件。",
            "通知客户今天开会。",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text), (text, {}))

    def test_person_and_payment_labels_are_not_speakers(self):
        for field in ("付款人姓名", "付款人名字", "结算人姓名", "负责人姓名", "退款人姓名"):
            with self.subTest(field=field):
                self.check(field + "：张小甲", field + "：[姓名]", "张小甲")
        for message in (
            "付款状态：已完成",
            "付费金额：暂时未知",
            "安检结果：制动正常",
            "方位说明：正北",
            "车型名称：示例轿车",
        ):
            with self.subTest(message=message):
                self.assertEqual(dialogue(message), (message, {}))
        self.check("付小乙：我来接车。", "[姓名]：我来接车。", "付小乙")
        self.check("付款人：付小乙，已核对。", "付款人：[姓名]，已核对。", "付小乙")

    def test_lists_of_operators_and_alternate_contacts(self):
        for prefix, middle, suffix in (
            ("请联系", "或", "。"),
            ("请联络", " 或者 ", "都可以。"),
            ("随车人员：", "、", "，今天到店。"),
            ("到场人员 ", "和", "。"),
            ("通知", "及", "到店。"),
            ("请交给", "或者", "处理。"),
            ("", "跟", "一组去取车。"),
            ("", "与", "一起试车。"),
            ("参会：", "、", "。"),
        ):
            with self.subTest(prefix=prefix, mid=middle):
                self.check(
                    prefix + "赵小甲" + middle + "周小乙" + suffix,
                    prefix + "[姓名]" + middle + "[姓名]" + suffix,
                    "赵小甲",
                    "周小乙",
                )
        self.check("周末回家时跟李小甲一起取车。", "周末回家时跟[姓名]一起取车。", "李小甲")
        self.check(
            "随车人员：陈小甲、李小乙和欧阳丁，已经到店。",
            "随车人员：[姓名]、[姓名]和[姓名]，已经到店。",
            "陈小甲",
            "李小乙",
            "欧阳丁",
        )

    def test_service_assignments_and_independent_conversation_cues(self):
        for before, after in (
            ("刚刚", "打电话说路上堵车。"),
            ("谢谢", "帮忙取件。"),
            ("收到，是", "签收的。"),
            ("负责开车的是", "。"),
            ("刚交接给", "了，麻烦核对。"),
            ("早班", "，我值晚班。"),
            ("", "你明天能来吗？"),
            ("请把钥匙转交给", "。"),
            ("", "你现在到店了吗？"),
            ("记录人：", "，仅做回访。"),
        ):
            with self.subTest(before=before, after=after):
                self.check(before + "许小甲" + after, before + "[姓名]" + after, "许小甲")
        self.check(
            "记录人：李小甲　主持：陈小乙。", "记录人：[姓名]　主持：[姓名]。", "李小甲", "陈小乙"
        )

    def test_service_action_and_team_names_are_not_an_attendee_list(self):
        for blocked in ("通知车主和乘客。", "通知驾驶员和乘客。", "登记人：许小甲，仅做回访。"):
            with self.assertRaises(ValueError):
                dialogue(blocked)
        for text in (
            "请联系门店或客服。",
            "通知客户和乘客。",
            "随车人员：司机、客户、同事。",
            "请不要再给其他人了。",
            "不能把钥匙给陌生人了。",
            "周末回家时跟同事一起取车。",
            "周末回家时跟朋友一起开车。",
            "这是夏天跟冬天一起统计的结果。",
            "早班高峰，车辆行驶缓慢。",
            "早班正常，晚班待定。",
            "开车的是车辆使用人。",
            "请把钥匙交接给维修站了。",
            "刚才客服打电话说保修已过期。",
            "麻烦转交给同事处理。",
            "请联系平台和门店。",
            "空调与方向盘一起检修。",
            "高温跟异响一组排查。",
            "长安和吉利一起测试。",
            "记录人：暂未确认。",
            "时间和地点另行通知。",
            "上门维修，谢谢师傅帮忙。",
        ):
            with self.subTest(text=text):
                self.assertEqual(dialogue(text), (text, {}))

    def test_traditional_role_cues_and_weak_labels_keep_original_offsets(self):
        self.check(
            "📞 請聯繫陳小甲或鄭小乙，確認維修時間。",
            "📞 請聯繫[姓名]或[姓名]，確認維修時間。",
            "陳小甲",
            "鄭小乙",
        )
        self.check(
            "隨車人員：吳小甲、紀乙。會議記錄人：羅小丙。",
            "隨車人員：[姓名]、[姓名]。會議記錄人：[姓名]。",
            "吳小甲",
            "紀乙",
            "羅小丙",
        )
        self.check("谢谢周小甲先生。", "谢谢[姓名]先生。", "周小甲")
        self.check("谢谢胡乙女士。", "谢谢[姓名]女士。", "胡乙")
        self.check("已处理，感谢陈小乙老师。", "已处理，感谢[姓名]老师。", "陈小乙")
        self.check("剛剛劉甲打來說會遲到。", "剛剛[姓名]打來說會遲到。", "劉甲")
        self.check("剛剛劉小乙打電話說車已到店。", "剛剛[姓名]打電話說車已到店。", "劉小乙")
        self.check("付款人姓名：付小甲。", "付款人姓名：[姓名]。", "付小甲")
        for msg in (
            "謝謝您幫忙查詢。",
            "谢谢您帮忙取车。",
            "謝謝大家幫忙。",
            "安檢結果：煞車正常。",
            "費用狀態：已付。",
            "聯絡人員當班。",
        ):
            with self.subTest(msg=msg):
                self.assertEqual(dialogue(msg), (msg, {}))

    def test_report_headings_and_relationship_terms_do_not_identify_people(self):
        for label in ("周报", "周報", "週報", "月报", "日报", "年報", "关系", "關係", "关系说明"):
            with self.subTest(label=label):
                text = label + "：已填写。"
                self.assertEqual(dialogue(text), (text, {}))
        for role in ("老板", "老闆", "店主", "師傅", "客服"):
            with self.subTest(role=role):
                text = role + "你好，想提前预约保养。"
                self.assertEqual(dialogue(text), (text, {}))
        self.check("周報：聯繫周小甲或關小乙。", "周報：聯繫[姓名]或[姓名]。", "周小甲", "關小乙")
        self.check("周小甲：我在店里。", "[姓名]：我在店里。", "周小甲")
        self.check("关小乙：您好。", "[姓名]：您好。", "关小乙")

    def test_polite_request_starts_after_the_full_addressee(self):
        for before, name, action in (
            ("", "张甲", "给我回电"),
            ("", "刘小乙", "给我发邮件"),
            ("", "小王", "帮忙取车"),
            ("", "赵小明", "说一下车机故障"),
            ("", "周小乙", "帮忙联系维修站"),
            ("技师", "付甲", "帮忙看看"),
            ("", "欧阳小甲", "告诉我取车时间"),
        ):
            with self.subTest(name=name):
                self.check(
                    before + name + "请" + action + "。", before + "[姓名]请" + action + "。", name
                )
        self.check("技師陳乙請幫忙查詢。", "技師[姓名]請幫忙查詢。", "陳乙")
        for msg in (
            "请给我发邮件。",
            "谢谢您请帮忙看一下。",
            "门店请假人员登记。",
            "系统请给我回电。",
        ):
            with self.subTest(msg=msg):
                self.assertEqual(dialogue(msg), (msg, {}))
