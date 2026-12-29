"""Short forms of address in space-delimited Chinese exchanges.

A nickname need not start with a family name. Use the clause on both
sides of the token. Never learn identities from other lines or jobs.
"""

import re

from . import speakers
from .context import NAME_BOUNDARIES, original_span

# Leading space or Chinese sentence boundary; keep the trailing separator
# available for the next mention. The caller already folded full-width text.
_WORD = re.compile(rf"(?:{NAME_BOUNDARIES})(?P<name>[\u3400-\u9fff]{{2,3}})(?=$|[ \t;:!?,。\n、])")
_NON_NAMES = """
    系统 设备 车机 车灯 用户 账户 帐号 账号 密码 这边 那边 现场
    同步 进度 消息 建议 结果 报告 原因 需求 程序 软件 测试 检修
    模块 流程 日志 维修 车身 新车 状态 方案 数据 文档 新版 旧版
    版本 手机 应用 蓝牙 厂商 紧急 对方 客人 乘员 处理 出现 目前
    这里 这次 那个 上次 之后 之前 刚才 现在 刚刚 确实 也是 还有
    已经 只有 只能 谁来 那里 这周 上周 下周 本月 上月 下月 上午
    下午 晚上 白天 中午 早上 昨天 后天 昨晚 今天 大家 所有 有人
    一起 人员 客户 对接人 负责人 销售 专员 伙伴 员工 助手 供应商 工程师
    门市 老师 我们 他们 她们 小组 班长 领导 行政 前台 后台 主管
    物流 运营 工单 同行 车间 技术 技术员 开发 产品 我是 他说 她说
    我说 我会 我想 我给 是我 那是 有没 需要 请问 这位 各位 位置
    看看 负责 我的 你的 本人 别人 对接 时候 直接 说明 申请人 应聘者
    经理 顾问 组长 班组 故障 单号 文件 提示 工厂 反馈 工作 通知
    维修单 安保 名单 跟进 任务 情况 记录 运行 操作 表单 项目 工位
    故障码 车主 名称 设计 确认 预约 会议 引擎 驾驶 一线 车型 温度
    团队 编号 屏幕 方向 电机 轮胎 电池 通讯 监控 平台 空调 助理
    诊断 仪表 维修站 导航 这是 上面 上线 唤醒词 收件人 客诉 来自 送车
    工具 服务 常见 机器 车载 车内 异常 警告 浏览器 开发者 系统组
    大家好 大家早 各位好 各位早 你们好 你好 您好 早安 晚安 早上好 上午好
    中午好 下午好 晚上好 同事们 朋友们 车友们
    客服 售后 业务组 维修组 业务 人工 调度 师傅 工人 同事 当班 值班
    后续 继续 尽快 及时 立即 尽早 尽量 单独 加急 稍后 重点 相关 专人
"""
_TERM = frozenset(_NON_NAMES.split())
_TIME = re.compile(r"^(?:[这那上本下每]周|周[一二三四五六日天末]|星期|[昨今明后前][天日早晚晨])")
# Strong person actions following a sentence-initial or isolated speaker.
_SPEAKS = re.compile(
    r"说(?!明|法|话|书|服)|问(?!题|卷|答|候|诊|号)|表示|来电|告诉|打来|帮忙|建议|回复|回说|"
    r"反映|反馈|抱怨|担心|传(?:了)?讯息|会接手|要我|要求|负责|签收|"
    r"(?:又|刚刚?|刚才|昨天|上礼拜)(?:问|说|在|回|来|打|发|推了|传)|"
    r"(?:在群组|在群里|在工作群)(?:说|问)|(?:这|下|上)周(?:会|要|把|开始|负责)"
)
_CONTACT = re.compile(r"(?:问|联络|联系|转达|通知|麻烦|请找|交给|转交给|找)(?:一下)?$")
_PARTNER = re.compile(r"(?:跟|与|和|找|请|感谢|叫|同事|交给|转给|交接给|发给|汇报给)$")
_SHARED = re.compile(
    r"讨论|联系|沟通|一起|商量|核对|确认|协商|对过|查了|处理|之前|上次|先前|昨天|"
    r"说|查一下|帮忙|再看|负责|接手|开会|聊|谈|合作|约|协助|同步|签收"
)
_CLAIM = re.compile(r"(?:是|由|成员|负责人|接手人|提交人|联系人|对接人)$")
_TASK = re.compile(
    r"负责|完成|处理|跟进|整理|设计|写的|建议|主导|发的|把|从|从前|之前|昨天|上次|上个?月|这周"
)
_REQUEST = re.compile(r"(?:问|确认|看|查|核对)一下$")
_REFERENCE = re.compile(r"[那这][个组支张份条]|昨天|上次|之前|有没有|的[ \tA-Za-z]")
_IN_PROGRESS = re.compile(
    r"也(?:是|加进)|还在用|正在处理|在(?:查|收集|排查|跟进|整理)|"
    r"已经(?:写|跟|在|确认|处理)|之前遇过|加了一个|是从|给我[的了]"
)


_ASSIGN = re.compile(
    r"(?:\b(?:assignee|reviewer|owner)|受理人|跟进人|承办人|对接人)[ :=]{0,3}"
    r"(?:填(?:写)?|设为|设成|设给|是|为)?$",
    re.IGNORECASE | re.ASCII,
)
_HANDLED = re.compile(r"(?:[上这前]次|[上下本这]周|负责|昨天|今天|当时|之前)$")
_PERSONAL = re.compile(r"(?:修|改|提交|发|经手|登记|处理|接|开)的[那这]|说[他她]|在跟进")
_WORK_ITEM = re.compile(r"(?:工单|任务|故障单|票|派单|转|交)给$")
_DELEGATE = re.compile(r"(?:请|麻烦|让|交给|转给|交接给|安排|派给)$")
_APPROVER = re.compile(r"(?:担?任|当)[ \t]?(?:reviewer\b|审核人|复核人)", re.IGNORECASE | re.ASCII)


def _in_context(left, right):
    if _SPEAKS.match(right):
        return True
    if right.startswith(("跟进", "核实")) and _DELEGATE.search(left):
        return True
    if _CONTACT.search(left):
        return not right or right[0] in ",;。!?" or _SHARED.match(right) or _REFERENCE.match(right)
    if _SHARED.match(right) and _PARTNER.search(left):
        return True
    if _TASK.match(right) and _CLAIM.search(left):
        return True
    if _REFERENCE.match(right) and _REQUEST.search(left):
        return True
    if not left or left[-1] in ",;:。!?\n-":
        return _IN_PROGRESS.match(right)
    if _PERSONAL.match(right) and _HANDLED.search(left):
        return True
    if right.startswith(("追", "处理", "跟进", "核实")) and _WORK_ITEM.search(left):
        return True
    if (not right or right[0] in ",;。!?") and _ASSIGN.search(left):
        return True
    if left.endswith("里") and right.startswith(("已经在跟进", "说他", "说她")):
        return True
    return left.endswith(("加", "请", "选")) and _APPROVER.match(right)


# Chinese teams may use a Latin given name. Never infer it from case
# alone, an account handle, a filename, or a bare "Key: value" pair.
_LATIN_WORD = r"[A-Z][a-zà-öø-ÿ]{1,15}"
_LATIN_NAME = re.compile(
    rf"(?P<name>{_LATIN_WORD}(?: {_LATIN_WORD})?)"
    r"(?=$|[ \t,;!?:。\n])"
)
_SOFTWARE_WORDS = """
    Admin App Application Assistant Audio Chat Client Cloud Customer Data Default Deploy
    Device Driver Engine Error Firmware Help Info Input Log Mail Message Name Network
    Office Order Output Platform Product Project Release Request Server Service Status
    Support System Test User Version Warning Web Worker Team Desk Manager Bot Ticket
    Amazon Alexa Android Apple Auto Baidu Bluetooth Chrome Docker Edge Excel Firefox
    Git Google Huawei Java Jira Linux Mac Microsoft Nginx Oracle Outlook Python Redis
    Siri Slack Tesla Toyota Ubuntu WeChat Windows Word Teams Maps Sentry Snowflake
"""
_NON_PERSON = frozenset(_SOFTWARE_WORDS.split())
_CONVERSATION = re.compile(
    r"(?:刚刚?|上次|昨天|之前|刚才)?(?:说(?!明|话|法)|告诉我|来电|表示|建议|提过|要求|"
    r"补充说|回复了?客户|反馈说)|(?:已经|正在)(?:回[复覆]客户|联系车主|安排取车)|"
    r"收到通知|也帮忙|也加进|已经回报过"
)
_PERSON_REQUEST = re.compile(r"(?:请|麻烦|在等|交给|转给|交接给|委托|请找|派给)$")
_PERSON_TASK = re.compile(r"接手|帮忙|跟进|处理|协助|核实|留意|接下来|补测|看一下")
_REPORT = re.compile(r"(?:回报给|汇报给|交接给|通知给)$")


def _latin_context(left, right):
    if _CONVERSATION.match(right):
        return True
    if left.endswith(("嗨", "欸")) and right.startswith((",你", ",您", ",上次你")):
        return True
    if _PERSON_TASK.match(right) and _PERSON_REQUEST.search(left):
        return True
    if right.startswith(("讨论", "沟通", "商量", "开会", "核对")) and _PARTNER.search(left):
        return True
    if left.endswith(("问一下", "确认一下")) and right.startswith(("那个", "那边", "昨天", "之前")):
        return True
    return _REPORT.search(left) and (not right or right[0] in "了,。;!?")


def mentions(view):
    if not view.isascii():
        for m in _LATIN_NAME.finditer(view):
            a, b = m.span("name")
            if a and view[a - 1] not in " \t,;!?:。\n嗨欸":
                continue
            left = view[max(0, a - 12) : a].rstrip(" \t")
            right = view[b : b + 16].lstrip(" \t")
            if _latin_context(left, right) and _NON_PERSON.isdisjoint(m["name"].split()):
                yield a, b, "owner_name", "dialogue.short_name"
    for match in _WORD.finditer(" " + view):
        a, b = original_span(match, "name")
        if not ((a and view[a - 1] in " \t") or (b < len(view) and view[b] in " \t")):
            continue
        left = view[max(0, a - 18) : a].rstrip(" \t")
        right = view[b : b + 14].lstrip(" \t")
        name = match["name"]
        if not _in_context(left, right):
            continue
        if (
            name in _TERM
            or _TIME.search(name)
            or not speakers.possible(name)
            or speakers.record_status(name)
        ):
            continue
        yield a, b, "owner_name", "dialogue.short_name"
