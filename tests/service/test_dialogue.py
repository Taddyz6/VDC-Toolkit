"""Chinese conversational redaction regression; generated data only."""

import unittest

from vdc.service.redact import redact

PHONE = "19900000001"
EMAIL = "qa@example.org"


def dialogue(text, **kwargs):
    return redact(text, {}, profile="cn_dialogue", **kwargs)


class DialogueTests(unittest.TestCase):
    def check(self, text, expected, *terms):
        evidence = []
        result, counts = dialogue(text, evidence=evidence)
        self.assertEqual(result, expected)
        self.assertEqual([text[e["start"] : e["end"]] for e in evidence], list(terms))
        self.assertEqual(sum(counts.values()), len(terms))
        self.assertEqual(dialogue(expected), (expected, {}))

    def test_contact_languages_and_offsets(self):
        for left, right in [
            ("📞 pls contact ", " phone:"),
            ("Help me REACH ", " at "),
            ("请 CC 一下", " 邮箱是"),
            ("转发时请抄送给", "，邮件地址："),
            ("", "的contact info: "),
            ("请通知", "，电话是"),
            ("💬 ", " 的 CONTACT details："),
        ]:
            mail = "邮箱" in right or "邮件" in right
            value, token = (EMAIL, "[邮箱]") if mail else (PHONE, "[电话]")
            with self.subTest(left=left):
                self.check(
                    left + "陈小甲" + right + value + "。",
                    left + "[姓名]" + right + token + "。",
                    "陈小甲",
                    value,
                )

    def test_reverse_contact_and_multiple_speakers(self):
        self.check(f"发到{EMAIL} 是李小甲的，谢谢", "发到[邮箱] 是[姓名]的，谢谢", EMAIL, "李小甲")
        for suffix in ("…", "～", "！", "？", "！谢谢"):
            self.check(
                f"寄给{EMAIL} 是陈乙的{suffix}", f"寄给[邮箱] 是[姓名]的{suffix}", EMAIL, "陈乙"
            )
        self.check(f"cc一下陈乙邮箱是{EMAIL}", "cc一下[姓名]邮箱是[邮箱]", "陈乙", EMAIL)
        self.check(f"{PHONE}属于欧阳小乙。", "[电话]属于[姓名]。", PHONE, "欧阳小乙")
        self.check(
            f"cc一下董乙 邮箱是{EMAIL}。请联系周小丁，电话{PHONE}。",
            "cc一下[姓名] 邮箱是[邮箱]。请联系[姓名]，电话[电话]。",
            "董乙",
            EMAIL,
            "周小丁",
            PHONE,
        )

    def test_other_introductions_and_follow_up_requests(self):
        self.check(
            f"您好，我是陈小甲，想约保养。麻烦抄送魏乙的邮箱{EMAIL}。",
            "您好，我是[姓名]，想约保养。麻烦抄送[姓名]的邮箱[邮箱]。",
            "陈小甲",
            "魏乙",
            EMAIL,
        )
        self.check(
            "李小甲女士，新的送车点在模拟镇北村三组17号。",
            "[姓名]女士，新的送车点在[地址]。",
            "李小甲",
            "模拟镇北村三组17号",
        )
        self.check("我家住北村A栋302室。", "我家住[地址]。", "北村A栋302室")
        self.check("请回访客户许小甲先生。", "请回访客户[姓名]先生。", "许小甲")
        self.check(
            "收件人魏乙，住在北村9号，电话" + PHONE,
            "收件人[姓名]，住在[地址]，电话[电话]",
            "魏乙",
            "北村9号",
            PHONE,
        )

    def test_contact_is_not_truncated_by_refining_address(self):
        text = "送车点：示例村17号 电话" + PHONE
        self.assertEqual(
            redact(text, {text[4:]: "address"}, profile="cn_dialogue")[0], "送车点：[地址]"
        )
        self.assertEqual(dialogue(text + "另有说明")[0], "送车点：[地址]")
        self.assertEqual(
            dialogue(text + "，电话" + PHONE)[0], "送车点：[地址] 电话[电话]，电话[电话]"
        )

    def test_delivery_and_joint_evidence(self):
        for prefix in ("快递寄到", "外卖送到", "地址", "请送至", "收货地址：", "送车点："):
            with self.subTest(prefix=prefix):
                self.check(
                    prefix + "示例镇东村１７号 电话" + PHONE,
                    prefix + "[地址] 电话[电话]",
                    "示例镇东村１７号",
                    PHONE,
                )
        self.check(
            "🤔 罗小甲在示例镇北村七号 电话" + PHONE,
            "🤔 [姓名]在[地址] 电话[电话]",
            "罗小甲",
            "示例镇北村七号",
            PHONE,
        )
        self.check(
            "请寄到示例村31号，王小甲 " + PHONE,
            "请寄到[地址]，[姓名] [电话]",
            "示例村31号",
            "王小甲",
            PHONE,
        )
        self.check("请送到示例花园3号楼2单元201室。", "请送到[地址]。", "示例花园3号楼2单元201室")
        self.check("收件地址为示范村10号附2号。", "收件地址为[地址]。", "示范村10号附2号")

    def test_unrelated_words_do_not_become_names_or_personal_addresses(self):
        for subject in (
            "高压",
            "长安",
            "方向盘",
            "高德",
            "蓝牙",
            "周五",
            "长城",
            "吉利",
            "江淮",
            "安全",
            "林肯",
            "金龙",
            "高频",
            "宋代",
            "车机",
        ):
            for prefix, suffix in (
                ("cc一下", " 邮箱是"),
                ("please contact ", " at "),
                ("", "的contact info: "),
            ):
                text = prefix + subject + suffix + EMAIL
                with self.subTest(subject=subject, prefix=prefix):
                    self.assertEqual(dialogue(text)[0], text.replace(EMAIL, "[邮箱]"))
        for text in (
            "车机报错，DTC P0420，10 秒后重启",
            "导航显示北村3号线入口。",
            "请送到北村1号工位。",
            "请联系售后。",
            "我是维修站，现在可以进场。",
            "我是高压，别接错线了。",
            "我是周五，另外一组周六。",
            "我是林肯，配置不同。",
            "我是客服，正在处理。",
            "我是高德，定位测试已完成。",
            "导航指向星光村3号出口。",
            "请送到星光村公交站。",
            "挪车点在模拟村3号车道。",
            "cc一下高德 邮箱是空的",
            "测试车在测试村6号车道，等待中。",
            "我是高压系统的诊断程序。",
            "cc一下张小甲，车辆测试结束。下一通电话" + PHONE,
        ):
            self.assertEqual(dialogue(text)[0], text.replace(PHONE, "[电话]"))

    def test_old_tasks_priority_manual_edits_and_holds(self):
        text = "cc一下陈小甲 邮箱是" + EMAIL
        self.assertIn("陈小甲", redact(text, {}, profile="cn_context")[0])
        e = []
        self.assertEqual(
            dialogue(text, manual=[(4, 7, "owner_name")], evidence=e)[0],
            "cc一下[姓名] 邮箱是[邮箱]",
        )
        self.assertEqual(e[0]["origin"], "manual")
        for bad in ([(4, 6, "owner_name")], [(4, 7, "address")]):
            with self.assertRaises(ValueError):
                dialogue(text, manual=bad)
        for note in (
            "请回访车主许小甲先生。",
            "收件人魏乙，住在北村9号。",
            "请送到示例小区3号楼2单元201室。",
            "居住地示例省新城市中区测试路15号3栋2室",
            "我叫示例甲，故障已复现。",
            "送修人待核人，" + PHONE,
            "联系 user @ example.invalid",
            "护照号码 E12345678",
            "银行卡号：0000000000",
            text + "\u200b",
        ):
            with self.subTest(note=note), self.assertRaises(ValueError):
                dialogue(note)
