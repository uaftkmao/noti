# -*- coding: utf-8 -*-
"""通知识别 / 事件提取 / 相关性 / 合并 / 优先级 v2（纯函数原型）。

设计目标不是「给每条消息打一个标签」，而是把消息还原成**事件**：

    message recognition -> event extraction -> personal relevance
    -> event aggregation -> priority -> report

这里只做确定性的本地部分：正则、词表、画像匹配、事件版本合并、打分。
LLM 精炼放在报告层之后，只允许改写措辞，不允许新增事实或删掉 A 类事件。

输入是 ``tools/fetch_watched_samples.py`` 归一化后的消息 dict：
    group_id/group_name/ts/sender_id/sender_name/role/text/segments/message_id

不读数据库、不联网、不依赖 noticehub 其它模块，方便单测和回放。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import re
from typing import Any, Iterable, Mapping, Sequence

TZ = dt.timezone(dt.timedelta(hours=8))
RULES_VERSION = "2.2"

# --------------------------------------------------------------------------
# 词表
# --------------------------------------------------------------------------

ACTION_VERBS = (
    "提交", "上交", "交到", "交至", "交给", "交于", "回传", "上传", "报送", "上报",
    "填写", "填好", "填报", "填写好", "补填", "确认", "回复", "接龙", "报名", "申报",
    "签到", "签退", "打卡", "参加", "参会", "出席", "到场", "集合", "开会",
    "领取", "缴纳", "缴费", "补缴", "支付", "转账",
    "打印", "签字", "盖章", "核对", "查看", "查阅", "学习", "完成", "撰写", "书写",
    "准备", "携带", "带上", "带好", "下载", "安装", "注册", "预约", "投票", "反馈",
    "转发", "通知到位", "统计", "汇总", "登记", "收集", "提交材料", "发到", "发给",
    "发送", "扫码", "观看", "收看", "参与",
)

MANDATORY_WORDS = (
    "请", "务必", "必须", "须", "需", "需要", "要求", "统一", "按时", "及时",
    "不得", "禁止", "逾期", "否则", "后果",
)

# 真正需要用户「动手」的动词；「查看/学习/查阅」只算知悉，不算待办。
TASK_VERBS = (
    "提交", "上交", "交到", "交至", "交给", "交于", "回传", "上传", "报送", "上报",
    "填写", "填好", "填报", "补填", "确认", "回复", "接龙", "报名", "申报",
    "签到", "签退", "打卡", "参加", "参会", "出席", "到场", "集合", "开会",
    "领取", "缴纳", "缴费", "补缴", "支付", "转账", "打印", "签字", "盖章",
    "核对", "完成", "撰写", "书写", "携带", "带上", "带好", "下载", "安装",
    "注册", "预约", "投票", "反馈", "转发", "通知到位", "统计", "汇总", "登记",
    "收集", "发到", "发给", "发送", "扫码", "观看", "收看", "参与", "绑定",
)

OPTIONAL_WORDS = (
    "自愿", "有意向", "欢迎", "可报名", "可以报名", "鼓励", "有兴趣", "感兴趣",
    "自主", "可选", "名额有限", "先到先得", "招募", "征集", "邀请", "即可", "可参与", "可领取",
    "期待", "等你", "赴约", "欢迎参加", "自愿参加", "征稿", "投稿", "可获得", "可加", "加分",
    "想写", "想参加", "知识竞赛", "答题活动", "竞赛报名",
)

CANCEL_WORDS = ("取消", "不再", "无需", "不用", "作废", "撤销", "终止", "停止收集", "活动取消")

UPDATE_WORDS = (
    "延期", "推迟", "提前", "改至", "改为", "更改", "调整", "更正", "补充", "更新",
    "时间变", "地点变", "以最新", "以此为准", "最新通知", "重新", "延长",
)

DEADLINE_MARKERS = (
    "截止", "之前", "以前", "前完成", "前提交", "前交", "前填", "前报名", "前反馈",
    "最晚", "不晚于", "请于", "务必于", "须于", "需于", "限于", "前将", "前把",
)

EVENT_START_HINTS = (
    "将于", "定于", "时间：", "时间:", "活动时间", "开始时间", "开讲", "召开", "举行",
    "举办", "开始", "上课时间", "授课时间", "会议时间", "培训时间", "集合时间",
)

ACK_ONLY = {"收到", "好的", "好", "嗯", "嗯嗯", "ok", "OK", "1", "收到谢谢", "谢谢", "谢谢老师", "👌", "好滴", "行"}

STRUCTURE_MARKERS = ("【", "】", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "①", "②", "③", "✅", "⏰", "📍", "❗", "⚠️", "👉", "📌", "⭐", "✨", "🔗")

_CATEGORY_LEXICON: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fee", ("团费", "缴费", "补缴", "费用", "缴纳", "转账", "支付")),
    ("exam", ("考试", "测验", "期中", "期末", "补考", "体测", "测评", "考核", "成绩", "查分")),
    ("volunteer", ("志愿", "志愿者", "志愿时长", "义工", "招募志愿者")),
    ("homework", ("作业", "习题", "实验报告", "论文", "心得", "体会", "课程设计", "大作业", "课设", "读书报告", "总结")),
    ("meeting", ("班会", "会议", "开会", "党课", "讲座", "培训", "大讲堂", "开讲", "召开", "路演", "宣讲")),
    ("material", ("材料", "表格", "信息收集", "统计", "名单", "申报", "申请", "汇总", "回执", "截图", "文件", "花名册", "登记")),
    ("survey", ("问卷", "调查", "反馈", "意见", "投票")),
    ("activity", ("活动", "晚会", "比赛", "竞赛", "训练营", "招新", "社团", "演出", "沙龙")),
    ("announcement", ("公示", "结果", "通报", "名单", "出勤", "查寝", "卫生检查", "成绩分析", "已上传", "可查阅")),
)

_GRADE_RE = re.compile(r"(?P<grade>20\d{2})\s*级")
_GRADE_RANGE_RE = re.compile(r"(?P<a>2\d)\s*[-—~至]\s*(?P<b>2\d)\s*级")
_WEEK_RE = re.compile(r"第\s*(?P<w>\d{1,2}|[一二三四五六七八九十]{1,3})\s*周")
_DATE_CN_RE = re.compile(
    r"(?:(?P<y>20\d{2})年)?(?P<m>\d{1,2})月(?P<d>\d{1,2})日?"
    r"|(?P<y2>20\d{2})[-/](?P<m2>\d{1,2})[-/](?P<d2>\d{1,2})"
)
_WEEKDAY_RE = re.compile(
    r"(?:(?P<prefix>下下周|下周|下星期|本周|这周|本星期|这星期)|(?P<unit>周|星期|礼拜))"
    r"\s*(?:周|星期|礼拜)?\s*(?P<day>[一二三四五六日天])"
)
_CLOCK_RE = re.compile(
    r"(?P<merid>凌晨|早晨|早上|上午|中午|下午|傍晚|晚上|今晚|明晚|夜里|夜间)?\s*"
    r"(?P<h>\d{1,2}|[一二两三四五六七八九十]{1,3})\s*[:：点时]\s*"
    r"(?:(?P<half>半)|(?P<m>\d{1,2})\s*分?)?"
)
_REL_HOURS_RE = re.compile(r"(?P<n>\d{1,2})\s*(?:个)?\s*(?:小时|h)\s*内", re.I)

_AUDIENCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("grade", _GRADE_RE),
    ("grade_range", _GRADE_RANGE_RE),
    ("role", re.compile(r"(入党积极分子|预备党员|正式党员|党员|团员|团支书|支书|班长|学习委员|学委|体育委员|体委|纪律委员|纪委|生委|生活委员|寝室长|班委|组长|青委|班主任|辅导员)")),
    ("org", re.compile(r"(工商管理学院|江西财经大学|计算机学院|软件学院|会计学院|金融学院|国际学院|外国语学院)")),
    ("class", re.compile(r"(?:工商|会计|营销|管理|工管)\s*\d{2,4}|20\d{2}级[\u4e00-\u9fff]{0,6}班|\d{3}班")),
    ("cohort", re.compile(r"(本科生|研究生|专科生|专升本|全体学生|全体成员|各位同学|全体同学|所有同学|各位学员|全体学员|学员)")),
)

_REQUIREMENT_RE = re.compile(r"(?:要求|条件|资格|须|需|限)[：:]?\s*([^。；\n]{2,60})")
_CONDITIONAL_RE = re.compile(r"(?:如有|若有|如需|有需要|需要[^。；\n]{0,8}的同学|若[^。；\n]{0,12}存在|不能到场|未正常出勤|有问题的同学|符合[^。；\n]{0,12}条件|已通过初选|参加过[^。；\n]{0,8}培训|想要|想写|想参加|愿意|还未|尚未|未提交|没交)")
_CANCEL_STRONG_RE = re.compile(r"(?:取消通知|活动取消|本次[^。；\n]{0,12}取消|晨读[^。；\n]{0,6}取消|晨点[^。；\n]{0,6}取消|无需提交|不用提交|不再收集|作废|终止收集|停止收集)")
_URL_RE = re.compile(r"https?://[^\s，。；)）]+")
_MENTION_RE = re.compile(r"@\S{2,20}")
_EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]+")


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------


@dataclasses.dataclass
class SourceProfile:
    group_id: str
    name: str
    role: str = "social"          # notice / org / community / social / test
    notice_prior: float = 0.0
    message_count: int = 0
    authority_senders: dict[str, int] = dataclasses.field(default_factory=dict)

    def threshold(self) -> int:
        return {"notice": 3, "org": 3, "community": 5, "test": 3}.get(self.role, 6)


@dataclasses.dataclass
class UserProfile:
    grade: str = ""
    college: str = ""
    class_name: str = ""
    roles: tuple[str, ...] = ()
    organizations: tuple[str, ...] = ()
    courses: tuple[str, ...] = ()
    confirmed_flags: tuple[str, ...] = ()  # 例如「已通过初选」「参加过培训」


@dataclasses.dataclass
class Features:
    kind: str = "chat"
    score: int = 0
    structured: bool = False
    has_action: bool = False
    has_audience: bool = False
    has_deadline: bool = False
    authority: bool = False
    attachment_only: bool = False
    reasons: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Deadline:
    value: dt.datetime | None = None
    kind: str = ""                # submit / register / feedback / attend / unknown
    text: str = ""
    precision: str = "unknown"    # minute / day / unknown
    unresolved: str = ""          # 「下次党课开始前」这类无法落地的表达


@dataclasses.dataclass
class Event:
    event_id: str
    category: str
    title: str
    action: str
    audience: list[str] = dataclasses.field(default_factory=list)
    eligibility: list[str] = dataclasses.field(default_factory=list)
    eligibility_strict: bool = False
    action_class: str = "info"    # mandatory / optional / info / unknown
    relevance: str = "unknown"    # related / unrelated / unknown
    deadline: Deadline = dataclasses.field(default_factory=Deadline)
    event_start: dt.datetime | None = None
    event_start_text: str = ""
    venue: str = ""
    status: str = "active"        # active / updated / cancelled
    updates: list[str] = dataclasses.field(default_factory=list)
    source_ids: list[str] = dataclasses.field(default_factory=list)
    groups: list[str] = dataclasses.field(default_factory=list)
    senders: list[str] = dataclasses.field(default_factory=list)
    first_ts: str = ""
    last_ts: str = ""
    evidence: str = ""
    confidence: float = 0.5
    needs_review: bool = False
    notice_kind: str = ""
    signature: str = ""
    topic: str = ""
    week: str = ""
    priority: int = 0
    reasons: list[str] = dataclasses.field(default_factory=list)


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------


def parse_ts(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def _minutes_between(left: str, right: str) -> float | None:
    first, second = parse_ts(left), parse_ts(right)
    if first is None or second is None:
        return None
    return abs((second - first).total_seconds()) / 60


def clean(text: str) -> str:
    body = str(text or "")
    body = body.replace("\u200b", "").replace("\xa0", " ")
    body = _EMOJI_RE.sub(" ", body)
    body = _MENTION_RE.sub(" ", body)
    body = re.sub(r"[ \t]+", " ", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def normalize(text: str) -> str:
    body = clean(text)
    body = re.sub(r"[【】\[\]（）()「」『』<>《》:：,，。；;!！?？、·—\-~～\s]", "", body)
    return body.lower()


def week_token(text: str) -> str:
    match = _WEEK_RE.search(text)
    return f"W{match.group('w')}" if match else ""


def _cn_number(token: str) -> int:
    table = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6,
             "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
             "十三": 13, "十四": 14, "十五": 15, "十六": 16}
    if token.isdigit():
        return int(token)
    return table.get(token, 0)


def _day_of_week(date: dt.datetime) -> int:
    return date.weekday()


def _nearest_weekday(base: dt.datetime, prefix: str, day_char: str) -> dt.datetime:
    target = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}[day_char]
    current = _day_of_week(base)
    delta = (target - current) % 7
    if prefix in ("下周", "下星期", "下礼拜"):
        delta += 7
    elif prefix in ("下下周",):
        delta += 14
    elif prefix in ("本周", "这周", "本星期", "这星期") and delta == 0:
        delta = 0
    elif not prefix and delta == 0 and base.hour >= 18:
        delta = 7
    return (base + dt.timedelta(days=delta)).replace(hour=0, minute=0, second=0, microsecond=0)


def _apply_clock(date: dt.datetime, merid: str, hour: int, minute: int) -> dt.datetime:
    if merid in ("下午", "傍晚", "晚上", "今晚", "明晚", "夜里", "夜间"):
        if hour < 12:
            hour += 12
        elif hour == 12:
            # 「今晚十二点」= 次日 0 点，不是中午 12 点。
            hour = 0
            date = date + dt.timedelta(days=1)
    if merid == "中午" and hour < 11:
        hour += 12
    if merid == "凌晨" and hour == 12:
        hour = 0
    return date.replace(hour=min(hour, 23), minute=min(minute, 59), second=0, microsecond=0)


def find_date(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    """在文本里找日期；返回（日期, 精度）。"""
    match = _DATE_CN_RE.search(text)
    if match:
        year = int(match.group("y") or match.group("y2") or base.year)
        month = int(match.group("m") or match.group("m2") or 1)
        day = int(match.group("d") or match.group("d2") or 1)
        try:
            return dt.datetime(year, month, day, tzinfo=TZ), "day"
        except ValueError:
            return None, "unknown"
    if re.search(r"今天|今晚|今日", text):
        return base.replace(hour=0, minute=0, second=0, microsecond=0), "day"
    if re.search(r"明天|明晚|明日", text):
        return (base + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0), "day"
    if "后天" in text:
        return (base + dt.timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0), "day"
    match = _WEEKDAY_RE.search(text)
    if match:
        return _nearest_weekday(base, match.group("prefix") or "", match.group("day")), "day"
    return None, "unknown"


def find_clock(text: str) -> tuple[int, int, str] | None:
    match = _CLOCK_RE.search(text)
    if not match:
        return None
    hour = _cn_number(match.group("h"))
    if hour <= 0:
        return None
    minute = 30 if match.group("half") else int(match.group("m") or 0)
    return hour, minute, (match.group("merid") or "")


def _sentences(text: str) -> list[str]:
    return [item.strip(" ，、") for item in re.split(r"[。；;\n]", clean(text)) if item.strip(" ，、")]


def _deadline_kind(sentence: str) -> str:
    if "报名" in sentence:
        return "register"
    if "反馈" in sentence or "意见" in sentence:
        return "feedback"
    return "submit"


def _date_spans(sentence: str, base: dt.datetime) -> list[tuple[int, int, dt.datetime, str]]:
    """找出句子里所有日期/时刻片段，返回（起, 止, 日期, 精度）。"""
    spans: list[tuple[int, int, dt.datetime, str]] = []
    for pattern in (_DATE_CN_RE, _WEEKDAY_RE):
        for match in pattern.finditer(sentence):
            date, precision = find_date(match.group(0), base)
            if date is not None:
                spans.append((match.start(), match.end(), date, precision))
    if not spans:
        date, precision = find_date(sentence, base)
        if date is not None:
            token = next((word for word in ("今天", "明天", "后天", "今晚", "明晚") if word in sentence), "")
            if token:
                start = sentence.find(token)
                spans.append((start, start + len(token), date, precision))
    return spans


def extract_deadline(text: str, base: dt.datetime) -> Deadline:
    """抽取截止时间；只认「日期/时刻附近确实有截止词」的句子。"""
    body = clean(text)
    rel = _REL_HOURS_RE.search(body)
    if rel and re.search(r"(?:内|以内)", body):
        hours = int(rel.group("n"))
        moment = base + dt.timedelta(hours=hours)
        return Deadline(moment, "feedback" if "反馈" in body else "submit", rel.group(0), "minute")

    # 「下次党课开始前」「活动开始前」这类相对事件时间。
    if re.search(r"(?:下次|活动|会议|党课|课程|上课|开班|培训)[^。；\n]{0,10}(?:开始|前)", body) and not re.search(r"\d", body):
        return Deadline(None, "submit", "以活动开始时间为准", "unknown", "相对事件时间，未给出绝对时刻")

    candidates: list[Deadline] = []
    for sentence in _sentences(body):
        if any(word in sentence for word in ("示例", "参考方向", "模板", "例如")):
            continue
        spans = _date_spans(sentence, base)
        if not spans:
            clock = find_clock(sentence)
            marker = next((word for word in DEADLINE_MARKERS if word in sentence), "")
            if not marker and re.search(r"(?:\d|点|分|：|:)\s*前", sentence):
                marker = "前"
            if clock and marker:
                hour, minute, merid = clock
                date = _apply_clock(base.replace(hour=0, minute=0, second=0, microsecond=0), merid, hour, minute)
                candidates.append(Deadline(date, _deadline_kind(sentence), sentence.strip()[:80], "minute"))
            continue
        for start, end, date, precision in spans:
            window = sentence[max(0, start - 32): min(len(sentence), end + 32)]
            marker = next((word for word in DEADLINE_MARKERS if word in window), "")
            if not marker and re.search(r"(?:\d|日|点|分|：|:)\s*前", window):
                marker = "前"
            if not marker:
                continue
            # 「活动时间：」「将于」这类是开始时间，不是截止。
            clock = find_clock(window)
            if clock:
                hour, minute, merid = clock
                date = _apply_clock(date, merid, hour, minute)
                precision = "minute"
            else:
                date = date.replace(hour=23, minute=59)
                precision = "day"
            candidates.append(Deadline(date, _deadline_kind(window), window.strip()[:80], precision))
    if not candidates:
        return Deadline()
    # 多个候选时取最早的「非活动开始」时间。
    candidates.sort(key=lambda item: item.value or dt.datetime.max.replace(tzinfo=TZ))
    return candidates[0]


def extract_moment(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    """聊天场景的直接时间点：只要句子里有「明天下午3点」就认，不要求截止词。

    与 extract_deadline 的区别：后者专给群通知做截止识别，必须出现
    「截止 / 之前 / 前提交」等标记，否则宁可返回空；聊天里的
    「提醒我明天下午3点交材料」本身就是一个明确的提醒时刻。

    返回（时刻，命中语句）。只有日期没有时刻时按当天 09:00。
    """
    body = clean(text)
    for sentence in _sentences(body):
        date, _ = find_date(sentence, base)
        if date is None:
            continue
        clock = find_clock(sentence)
        if clock:
            hour, minute, merid = clock
            return _apply_clock(date, merid, hour, minute), sentence.strip()[:80]
        return date.replace(hour=9, minute=0), sentence.strip()[:80]
    # 只有时刻没有日期（「下午3点提醒我」）：取今天，已过则顺延一天。
    clock = find_clock(body)
    if clock:
        hour, minute, merid = clock
        moment = _apply_clock(base.replace(hour=0, minute=0, second=0, microsecond=0), merid, hour, minute)
        if moment <= base:
            moment += dt.timedelta(days=1)
        return moment, body.strip()[:80]
    return None, ""


def extract_event_start(text: str, base: dt.datetime) -> tuple[dt.datetime | None, str]:
    for sentence in _sentences(text):
        if not any(word in sentence for word in EVENT_START_HINTS):
            continue
        if any(word in sentence for word in ("截止", "之前", "以前", "最晚", "不晚于", "前提交", "前交")):
            continue
        date, _ = find_date(sentence, base)
        clock = find_clock(sentence)
        if date is None:
            continue
        if clock:
            date = _apply_clock(date, clock[2], clock[0], clock[1])
        return date, sentence.strip()[:80]
    return None, ""


def extract_venue(text: str) -> str:
    match = re.search(r"(?:地点|地址|教室|会场)[:：]\s*([^\n。；]{2,40})", clean(text))
    if match:
        return match.group(1).strip()
    match = re.search(r"在([^，。；\n]{2,24}?(?:楼|室|厅|馆|场|教室|会议室|礼堂|中心))", clean(text))
    return match.group(1).strip() if match else ""


def extract_audience(text: str) -> list[str]:
    body = clean(text)
    sentences = _sentences(body)
    scope_parts = sentences[:2]
    for line in body.splitlines():
        if re.search(r"(对象|面向|适用|参加人员|参与人员|招募对象|范围)[:：]", line):
            scope_parts.append(line)
    scope = "\n".join(scope_parts)
    found: list[str] = []
    for kind, pattern in _AUDIENCE_PATTERNS:
        for match in pattern.finditer(scope):
            value = match.group(0).strip()
            if kind == "grade_range":
                start = int(match.group("a"))
                end = int(match.group("b"))
                for grade in range(2000 + start, 2000 + end + 1):
                    token = f"{grade}级"
                    if token not in found:
                        found.append(token)
                continue
            if value and value not in found:
                found.append(value)
    return found[:8]


def extract_eligibility(text: str) -> list[str]:
    body = clean(text)
    result: list[str] = []
    for match in _REQUIREMENT_RE.finditer(body):
        value = match.group(1).strip(" ，、。")
        if 2 <= len(value) <= 50 and value not in result:
            result.append(value)
    for phrase in ("已通过初选", "通过初选", "参加过培训", "完成相关培训", "获得过", "获奖", "有相关经验", "限男生", "限女生"):
        if phrase in body and phrase not in result:
            result.append(phrase)
    return result[:5]


def _strict_eligibility(text: str, eligibility: Sequence[str]) -> bool:
    """资格条件会不会直接决定「我能不能参加」；志愿者要求里泛泛的「认真负责」不算。"""
    joined = " ".join(eligibility)
    strong = ("教师资格", "教资", "证书", "执照", "专业", "经验", "功底", "限", "名额", "仅限", "必须", "要求", "条件")
    return any(word in joined for word in strong) or any(
        word in text for word in ("教师资格", "教资", "持证", "专业对口", "仅限", "名额有限")
    )


def category_of(text: str) -> str:
    body = clean(text)
    best = ("other", 0)
    for name, words in _CATEGORY_LEXICON:
        hits = sum(1 for word in words if word in body)
        if hits > best[1]:
            best = (name, hits)
    return best[0]


def action_of(text: str) -> str:
    """挑一句真正带动作的话，去掉称呼和客套。"""
    body = clean(text)
    candidates: list[tuple[int, str]] = []
    for sentence in re.split(r"[。；;\n]", body):
        sentence = sentence.strip(" ，、")
        if len(sentence) < 6:
            continue
        if re.match(r"^(?:各位|学员|同学们?|大家|同志)[^，。！？]{0,8}[，。！？]", sentence) and not any(
            word in sentence for word in ("请于", "务必于", "前提交", "前交", "前填写", "截止")
        ):
            continue
        if any(verb in sentence for verb in ACTION_VERBS):
            score = 0
            if any(word in sentence for word in ("填写", "提交", "上交", "报名", "缴费", "确认", "上传", "领取", "签到", "回复", "接龙", "绑定")):
                score += 3
            if any(word in sentence for word in ("请于", "务必于", "前提交", "前交", "前填写", "截止")):
                score += 3
            if any(word in sentence for word in ("截止", "之前", "以前", "前完成", "前提交", "前交", "最晚")):
                score += 2
            if len(sentence) >= 20:
                score += 1
            if re.match(r"^(?:请)?各(?:体委|青委|组长|班长|学委|支书|纪委|生委)通知到位", sentence):
                score -= 4
            cleaned = re.sub(
                r"^(?:各位同学|各位|同学们|大家|麻烦|请|务必|需要|须|需)[，,：:\s]*",
                "",
                sentence,
            ).strip()
            candidates.append((score, (cleaned or sentence)[:120]))
    if not candidates:
        return ""
    candidates.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
    return candidates[0][1]


def is_attachment_only(message: Mapping[str, Any]) -> bool:
    segments = message.get("segments") or []
    text = str(message.get("text") or "")
    if not segments:
        return False
    kinds = {str(segment.get("type") or "") for segment in segments if isinstance(segment, Mapping)}
    placeholder = re.sub(r"\[(?:文件|图片|视频|语音|合并转发)[^\]]*\]", "", text).strip()
    return bool(kinds) and kinds <= {"file", "image", "video", "record"} and len(placeholder) <= 20


def is_ack(text: str) -> bool:
    body = clean(text)
    if not body:
        return True
    if len(body) <= 4 and body in ACK_ONLY:
        return True
    return bool(re.fullmatch(r"[收到好的嗯哦啊哈6+\-—okOK！!。.~～\s]{1,8}", body))


def is_link_only(text: str) -> bool:
    body = clean(text)
    return bool(re.fullmatch(r"(?:【[^】]{0,20}】\s*)?https?://\S+", body)) or bool(
        re.fullmatch(r"https?://\S+", body)
    )


def message_features(
    message: Mapping[str, Any],
    source: SourceProfile,
    user: UserProfile | None = None,
) -> Features:
    raw_text = clean(str(message.get("text") or ""))
    attachment = is_attachment_only(message)
    if re.fullmatch(r"\[(?:合并转发|图片|视频|语音|表情|文件|回复)\]", raw_text.strip()):
        features = Features(kind="chat", score=0)
        return features
    # 附件消息只看说明文字，不拿文件名里的「通知/汇总表」当正文特征。
    text = re.sub(r"\[(?:文件|图片|视频|语音|合并转发)[^\]]*\]", "", raw_text).strip() if attachment else raw_text
    features = Features()
    sender = str(message.get("sender_name") or "")
    role = str(message.get("role") or "")
    body = text

    features.authority = role in ("admin", "owner") or sender in source.authority_senders or any(
        word in sender for word in ("老师", "辅导员", "班长", "学委", "学习委员", "支书", "主任", "部长")
    )
    features.structured = any(marker in body for marker in STRUCTURE_MARKERS)
    features.has_action = any(verb in body for verb in ACTION_VERBS)
    features.has_audience = bool(extract_audience(body)) or any(word in body for word in ("@全体成员", "全体成员", "各位同学", "大家"))
    deadline = extract_deadline(body, parse_ts(message.get("ts")) or dt.datetime.now(TZ))
    features.has_deadline = bool(deadline.value) or bool(deadline.unresolved)
    features.attachment_only = attachment
    if attachment and not text:
        features.kind = "attachment"
        features.score = 0
        return features

    if features.structured:
        features.score += 2
        features.reasons.append("结构化通知")
    if features.has_action:
        features.score += 2
        features.reasons.append("有动作要求")
    if features.has_audience:
        features.score += 1
        features.reasons.append("有适用对象")
    if features.has_deadline:
        features.score += 2
        features.reasons.append("有时间约束")
    if features.authority:
        features.score += 1
        features.reasons.append("发送者有权威")
    if len(body) >= 60:
        features.score += 1
    if source.role in ("notice", "org", "test"):
        features.score += 1
    if message.get("segments"):
        features.score += 1

    if is_ack(body):
        features.score -= 5
        features.kind = "ack"
    if features.attachment_only and not features.has_action and not features.structured:
        features.score -= 2
    if body.endswith(("?", "？")) and not features.has_action:
        features.score -= 2
    if body.endswith(("?", "？")) and not any(verb in body for verb in TASK_VERBS):
        features.kind = "chat"
        return features
    if len(body) <= 8 and not features.has_action:
        features.score -= 2
    if (
        len(body) <= 30
        and not features.has_deadline
        and not features.structured
        and body.endswith(("哦", "了", "呢", "吧", "哈", "啦", "嘛", "呀"))
    ):
        features.score -= 2
    if body.startswith("[回复]") and len(body) <= 40 and not features.has_deadline:
        features.score -= 1
    if source.role in ("social", "community") and not (features.authority or features.structured):
        features.score -= 4
    if not features.score and features.attachment_only:
        features.kind = "attachment"
    elif features.score >= source.threshold() and (
        source.role in ("notice", "org", "test") or features.authority or features.structured
    ):
        features.kind = "notice_fragment" if (features.attachment_only or len(body) < 12) else "notice"
    else:
        features.kind = "chat"
    return features


# --------------------------------------------------------------------------
# 来源画像 / 个人画像
# --------------------------------------------------------------------------


def classify_source(group_id: str, name: str, messages: Sequence[Mapping[str, Any]]) -> SourceProfile:
    total = len(messages) or 1
    notice_hits = 0
    authority: dict[str, int] = {}
    for message in messages:
        text = clean(str(message.get("text") or ""))
        if any(verb in text for verb in ACTION_VERBS) and (
            any(marker in text for marker in STRUCTURE_MARKERS) or extract_audience(text) or extract_deadline(text, dt.datetime.now(TZ)).value
        ):
            notice_hits += 1
        if str(message.get("role") or "") in ("admin", "owner"):
            sender = str(message.get("sender_name") or "")
            if sender:
                authority[sender] = authority.get(sender, 0) + 1
    prior = round(notice_hits / total, 3)
    if "测试" in name:
        role = "test"
    elif prior >= 0.15 or any(word in name for word in ("通知", "党校", "培训", "班级", "团员", "班会", "支部", "学院")):
        role = "notice"
    elif prior >= 0.05:
        role = "org"
    else:
        # 低通知密度的一律按社群处理，必须靠权威发送者/结构化格式才放行。
        role = "community"
    top = dict(sorted(authority.items(), key=lambda pair: -pair[1])[:12])
    return SourceProfile(group_id=group_id, name=name, role=role, notice_prior=prior, message_count=len(messages), authority_senders=top)


def build_source_profiles(rows: Iterable[Mapping[str, Any]]) -> dict[str, SourceProfile]:
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("group_id") or ""), []).append(row)
    return {
        group_id: classify_source(group_id, str(items[0].get("group_name") or group_id), items)
        for group_id, items in grouped.items()
    }


def relevance_of(event: Event, user: UserProfile) -> tuple[str, list[str]]:
    reasons: list[str] = []
    audience_text = " ".join(event.audience)
    if not audience_text:
        # 群本身就是用户所在的班级/组织群，没写对象时按「群内通知」处理；
        # 但角色专属群（如「各体委」）不会走到这里，因为 audience 已抽出角色词。
        return "related", ["群内通知，未单独写明对象"]

    grades = set(re.findall(r"(20\d{2})级", audience_text))
    if grades and user.grade:
        if user.grade in grades:
            reasons.append(f"年级匹配（{user.grade}级）")
        else:
            # 「2026级新生及感兴趣的高年级学生均可参加」这类不能被年级直接排除。
            inclusive = any(
                word in f"{audience_text} {getattr(event, 'evidence', '')}"
                for word in ("高年级", "感兴趣", "均可参加", "不限年级", "全校", "所有年级")
            )
            if inclusive:
                reasons.append("对象含高年级/感兴趣等开放条件")
            else:
                return "unrelated", [f"对象是 {'/'.join(sorted(grades))}，本人是 {user.grade} 级"]

    if user.college and any(college in audience_text for college in (user.college, user.college.replace("学院", ""))):
        reasons.append("学院匹配")

    role_tokens = {
        "团员", "党员", "入党积极分子", "预备党员", "支书", "班长", "学委", "体委",
        "纪委", "生委", "生活委员", "寝室长", "班委", "组长", "青委", "学员",
    }
    mentioned_roles = {token for token in role_tokens if token in audience_text}
    generic = any(phrase in audience_text for phrase in ("全体", "各位同学", "所有同学", "全体成员", "大家", "本科生", "研究生", "各位学员"))
    if mentioned_roles:
        mine = set(user.roles)
        matched = mentioned_roles & mine
        if matched:
            reasons.append("身份匹配（%s）" % "、".join(sorted(matched)))
        elif not generic:
            return "unknown", ["对象是 %s，本人是否属于未确认" % "、".join(sorted(mentioned_roles))]

    if "已通过初选" in audience_text or "通过初选" in audience_text:
        if "通过初选" in user.confirmed_flags:
            reasons.append("已确认通过初选")
        else:
            return "unknown", ["是否通过初选未知"]

    if generic:
        reasons.append("面向全体成员")
    if not reasons:
        reasons.append("对象与画像无冲突")
    return "related", reasons


# --------------------------------------------------------------------------
# 事件抽取
# --------------------------------------------------------------------------


def _event_id(*parts: str) -> str:
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:10]
    return "EV_" + digest


def _signature(event: Event, text: str) -> str:
    title = event.topic or event.title or normalize(action_of(text))[:24]
    core = normalize(title)[:40]
    return f"{event.category}|{core}|{event.week}"


def topic_of(text: str) -> str:
    """从「关于 X 的通知/安排/工作」里抽主题；抽不到再用标题。"""
    body = clean(text)
    match = re.search(r"关于(.{2,32}?)(?:的)?(?:通知|安排|工作|事项|说明|提醒)", body)
    if match:
        return match.group(1).strip(" ：:，,。")
    match = re.search(r"【([^】]{2,40})】", body)
    if match:
        return match.group(1).strip()
    return ""


def extract_event(
    message: Mapping[str, Any],
    features: Features,
    source: SourceProfile,
    user: UserProfile,
) -> Event | None:
    text = clean(str(message.get("text") or ""))
    if features.kind in ("chat", "ack"):
        return None
    base = parse_ts(message.get("ts")) or dt.datetime.now(TZ)
    deadline = extract_deadline(text, base)
    start, start_text = extract_event_start(text, base)
    action = action_of(text)
    category = category_of(text)
    audience = extract_audience(text)
    eligibility = extract_eligibility(text)

    task_hit = any(verb in text for verb in TASK_VERBS)
    mandatory_sentence = ""
    for sentence in _sentences(text):
        if any(word in sentence for word in ("已上传", "已发布", "已发送", "已下发", "已公示")):
            continue
        if any(verb in sentence for verb in TASK_VERBS) and any(word in sentence for word in MANDATORY_WORDS):
            mandatory_sentence = sentence
            break
    mandatory = bool(mandatory_sentence)
    optional = any(word in text for word in OPTIONAL_WORDS)
    if features.kind == "attachment":
        action_class = "info"
    elif optional and not any(word in text for word in ("务必参加", "必须参加", "全体必须", "不得缺席", "务必到场")):
        action_class = "optional"
    elif mandatory:
        action_class = "mandatory"
    elif task_hit and deadline.value:
        action_class = "mandatory"
    elif any(word in text for word in ("公示", "结果", "通报", "已上传", "可查阅", "名单", "通知如下", "说明如下", "总结")):
        action_class = "info"
    else:
        action_class = "unknown"

    # 纯信息型通知（成绩/公示/结果/已上传）优先按知悉处理，除非开头就明确要求动手。
    head = "\n".join(_sentences(text)[:2])
    info_head = any(word in head for word in ("公示", "结果", "通报", "已上传", "可查阅", "名单", "总结", "通知如下", "说明如下"))
    head_task = any(verb in head for verb in TASK_VERBS) and any(word in head for word in MANDATORY_WORDS)
    if info_head and not head_task:
        action_class = "info"

    if category in ("activity", "volunteer") and action_class == "mandatory":
        strength = any(word in text for word in ("必须参加", "务必参加", "全体必须", "不得缺席", "全员参加"))
        if not strength:
            action_class = "optional"

    title = ""
    match = re.search(r"【([^】]{2,40})】", text)
    if match:
        title = match.group(1).strip()
    if not title:
        first = re.split(r"[。\n]", text)[0].strip()
        title = first[:40]

    event = Event(
        event_id=_event_id(str(message.get("message_id") or ""), text[:60]),
        category="attachment" if features.kind == "attachment" else category,
        title=title,
        topic=topic_of(text),
        action=action or title[:80],
        audience=audience,
        eligibility=eligibility,
        action_class=action_class,
        deadline=deadline,
        event_start=start,
        event_start_text=start_text,
        venue=extract_venue(text),
        source_ids=[str(message.get("message_id") or "")],
        groups=[str(message.get("group_name") or message.get("group_id") or "")],
        senders=[str(message.get("sender_name") or "")],
        first_ts=str(message.get("ts") or ""),
        last_ts=str(message.get("ts") or ""),
        evidence=text[:300],
        notice_kind=features.kind,
        week=week_token(text),
    )
    event.eligibility_strict = _strict_eligibility(text, eligibility)
    if _CANCEL_STRONG_RE.search(text):
        event.status = "cancelled"
        event.action_class = "info"
    if not event.topic and re.match(r"^[\s\d①-⑳⭐✅⏰📍❗️]+", event.action or ""):
        event.action = event.title[:80]
    event.signature = _signature(event, text)
    event.relevance, relevance_reasons = relevance_of(event, user)
    event.reasons.extend(features.reasons)
    event.reasons.extend(relevance_reasons)

    confidence = 0.35
    confidence += 0.15 if features.has_action else 0
    confidence += 0.15 if deadline.value else 0
    confidence += 0.10 if audience else 0
    confidence += 0.10 if features.authority else 0
    confidence += 0.05 if features.structured else 0
    if deadline.unresolved:
        confidence -= 0.10
    if event.relevance == "unknown":
        confidence -= 0.05
    event.confidence = round(max(0.05, min(0.97, confidence)), 2)
    conditional = bool(_CONDITIONAL_RE.search(text))
    high_stakes = any(
        word in text for word in ("销假", "假条", "请假", "通报", "批评", "处分", "扣分", "无效", "逾期", "后果")
    )
    short_reminder = len(text) <= 30 and not deadline.value
    event.needs_review = (
        event.relevance != "related"
        or action_class == "unknown"
        or bool(deadline.unresolved)
        or (action_class == "mandatory" and conditional and not high_stakes)
        or short_reminder
    )
    if conditional and action_class == "optional":
        event.reasons.append("条件参与：需要本人判断是否符合")
    return event


# --------------------------------------------------------------------------
# 事件合并
# --------------------------------------------------------------------------


def _similarity(left: str, right: str) -> float:
    left, right = normalize(left), normalize(right)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if shorter in longer and len(shorter) >= 8:
        return 0.9
    common = len(set(left) & set(right))
    return common / max(1, len(set(left) | set(right)))


def _same_event(left: Event, right: Event) -> bool:
    if left.category != right.category:
        return False
    # 同一门党校课程的心得/作业，允许跨周合并成一个系列事件。
    def _is_xiangde(text: str) -> bool:
        return (
            "心得" in text
            and "班委" not in text
            and any(word in text for word in ("撰写", "提交", "交", "收齐", "体会"))
        )

    if left.category == "homework" and _is_xiangde(left.evidence) and _is_xiangde(right.evidence):
        return True
    if left.week and right.week and left.week != right.week:
        return False
    # 每周重复的通知（查寝/晨读）必须按周分开。
    if left.week != right.week and (left.week or right.week):
        return False
    topic_score = _similarity(left.topic or left.title, right.topic or right.title)
    action_score = _similarity(left.action, right.action)
    score = topic_score * 0.65 + action_score * 0.35
    if topic_score >= 0.85 and action_score >= 0.5:
        return True
    if score >= 0.62:
        return True
    # 文件/图片补充消息：同群同发送者短时间跟随，归到上一条事件。
    return False


def _is_cancel(text: str) -> bool:
    return bool(_CANCEL_STRONG_RE.search(text))


def _is_update(text: str) -> bool:
    return any(word in text for word in UPDATE_WORDS)


_CANCEL_STOP_BIGRAMS = frozenset({"通知", "本次", "取消", "无需", "不用", "请各", "各位"})


def _cancel_topic_match(left: str, right: str) -> bool:
    """取消消息常把主题写进一句话里；用 2 字词重叠兜底。"""
    def grams(text: str) -> set[str]:
        body = re.sub(r"[^\u4e00-\u9fff]", "", str(text or ""))
        return {body[index:index + 2] for index in range(max(0, len(body) - 1))}

    overlap = (grams(left) & grams(right)) - _CANCEL_STOP_BIGRAMS
    return len(overlap) >= 1


def aggregate(events: Sequence[Event], *, merge_window_days: int = 21) -> list[Event]:
    merged: list[Event] = []
    for event in sorted(events, key=lambda item: item.first_ts):
        target = None
        for candidate in reversed(merged):
            if candidate.status == "cancelled":
                continue
            try:
                delta = parse_ts(event.first_ts) - parse_ts(candidate.last_ts)  # type: ignore[operator]
                gap = abs(delta.days)
                gap_hours = abs(delta.total_seconds()) / 3600
            except TypeError:
                gap = 0
                gap_hours = 0.0
            if gap > merge_window_days:
                continue
            if _is_cancel(event.evidence) and candidate.category == event.category and gap <= 7:
                topic_match = _similarity(
                    candidate.topic or candidate.title, event.topic or event.title
                ) >= 0.25 or _cancel_topic_match(
                    candidate.topic or candidate.title or candidate.action,
                    event.topic or event.title or event.action,
                )
                same_thread = (
                    bool(set(candidate.groups) & set(event.groups))
                    and bool(set(candidate.senders) & set(event.senders))
                    and gap_hours <= 12
                )
                if topic_match or same_thread:
                    target = candidate
                    break
            if (
                _is_update(event.evidence)
                and bool(set(candidate.groups) & set(event.groups))
                and bool(set(candidate.senders) & set(event.senders))
                and gap_hours <= 72
            ):
                target = candidate
                break
            if event.status != "cancelled" and _same_event(candidate, event):
                target = candidate
                break
        if target is None:
            merged.append(event)
            continue

        text = event.evidence
        target.source_ids = list(dict.fromkeys(target.source_ids + event.source_ids))
        target.groups = list(dict.fromkeys(target.groups + event.groups))
        target.senders = list(dict.fromkeys(target.senders + event.senders))
        target.last_ts = max(target.last_ts, event.last_ts)
        if _is_cancel(text):
            target.status = "cancelled"
            target.updates.append("取消：%s" % text[:60])
            continue
        explicit_update = _is_update(text)
        deadline_changed = bool(
            event.deadline.value and target.deadline.value and event.deadline.value != target.deadline.value
        )
        extends_deadline = bool(
            event.deadline.value and target.deadline.value and event.deadline.value > target.deadline.value
        )
        fills_empty_deadline = bool(event.deadline.value and not target.deadline.value)
        if explicit_update or extends_deadline or fills_empty_deadline:
            old = target.deadline.value.isoformat(timespec="minutes") if target.deadline.value else "未写明"
            new = event.deadline.value.isoformat(timespec="minutes") if event.deadline.value else "未写明"
            target.deadline = event.deadline if event.deadline.value or event.deadline.unresolved else target.deadline
            if event.event_start:
                target.event_start = event.event_start
                target.event_start_text = event.event_start_text
            if event.venue:
                target.venue = event.venue
            target.status = "updated"
            target.updates.append("截止 %s → %s" % (old, new) if new != "未写明" else "更新：%s" % text[:60])
            target.evidence = event.evidence
            if (extends_deadline or fills_empty_deadline) and event.action:
                target.action = event.action
            if (extends_deadline or fills_empty_deadline) and event.title:
                target.title = event.title
        elif deadline_changed:
            # 没有「提前/改为」这类明确说法时，不因一条更早的提醒把原截止改短。
            target.updates.append("收到更早的截止提醒，保留原截止 %s" % target.deadline.value.isoformat(timespec="minutes"))
        else:
            target.updates.append("重复提醒")
        if not target.action or len(target.action) < 8 or (
            event.action and len(target.action) > 60 and len(event.action) < len(target.action)
        ):
            target.action = event.action
            if event.title and len(target.title) > 60 and len(event.title) < len(target.title):
                target.title = event.title
        target.audience = list(dict.fromkeys(target.audience + event.audience))
        target.eligibility = list(dict.fromkeys(target.eligibility + event.eligibility))
        if event.confidence > target.confidence:
            target.confidence = event.confidence
    return merged


# --------------------------------------------------------------------------
# 优先级
# --------------------------------------------------------------------------


CLASS_WEIGHT = {"A": 50, "B": 35, "C": 20, "D": 10, "E": 0}


def final_class(event: Event) -> str:
    if event.status == "cancelled":
        # 取消一条与本人相关的安排，属于必须知悉；无关取消才过滤。
        return "D" if event.relevance == "related" else "E"
    if event.relevance == "unrelated":
        return "E"
    if event.action_class == "optional":
        # 可选活动即使对象是青委/体委，也只是「折叠可查」；
        # 但带教师资格/证书/名额等硬资格时，进 B 让用户确认。
        if event.eligibility_strict:
            return "B"
        return "C"
    if event.relevance == "unknown" or event.needs_review:
        return "B"
    if event.action_class == "mandatory":
        return "A"
    if event.action_class == "info":
        return "D"
    return "B"


def priority_of(event: Event, now: dt.datetime) -> int:
    cls = final_class(event)
    score = CLASS_WEIGHT[cls]
    deadline = event.deadline.value
    if deadline:
        delta = (deadline - now).total_seconds() / 3600
        if delta < 0:
            score += 30
        elif delta <= 24:
            score += 25
        elif delta <= 72:
            score += 15
        elif delta <= 168:
            score += 8
    if any(word in event.evidence for word in ("务必", "逾期", "扣分", "处分", "无效", "后果")):
        score += 8
    if any(word in event.evidence for word in ("学分", "毕设", "毕业", "评优", "奖学金")):
        score += 6
    if any(word in " ".join(event.senders) for word in ("老师", "辅导员", "班长", "学委", "支书")):
        score += 4
    if event.status == "updated":
        score += 3
    score += int(round(event.confidence * 5))
    return score


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------


SECTION_TITLES = {
    "A": "A 必须处理",
    "B": "B 需要核验",
    "C": "C 可选参与",
    "D": "D 仅需知悉",
    "E": "E 已过滤",
}


def _clock(value: dt.datetime | None, now: dt.datetime) -> str:
    if not value:
        return ""
    days = (value.date() - now.date()).days
    relative = {0: "今天", 1: "明天", 2: "后天"}.get(days, f"{days}天后" if days > 0 else f"{-days}天前")
    return f"{value.strftime('%m-%d %H:%M')}（{relative}）"


def _deadline_line(event: Event, now: dt.datetime) -> str:
    deadline = event.deadline
    if deadline.unresolved:
        return f"截止：未写明（{deadline.unresolved}）"
    if not deadline.value:
        return "截止：未写明"
    kind = {"register": "报名", "feedback": "反馈", "attend": "活动", "submit": "提交"}.get(deadline.kind, "")
    precision = "（仅日期）" if deadline.precision == "day" else ""
    return f"截止：{_clock(deadline.value, now)}{precision}" + (f" · {kind}" if kind else "")


_REPORT_ROLES = {"体委", "体育委员", "青委", "支书", "班长", "学委", "学习委员", "纪委", "生委", "组长", "班委"}


def _short_action(event: Event, limit: int = 46) -> str:
    text = re.sub(r"^(?:各位|学员|同学们?|大家|同志)[^，。！？]{0,10}[，。！？]\s*", "", event.action or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _role_variants(event: Event) -> list[tuple[str, str]]:
    """角色专属通知给两套说法：角色本人做什么，其他人看什么。"""
    if event.action_class != "mandatory" or not event.action:
        return []
    if not re.search(r"请各(?:体委|体育委员|青委|支书|班长|学委|学习委员|纪委|生委|组长|班委)[^。；\n]{0,12}(?:通知到位|转发|提醒)", event.evidence):
        return []
    roles = [role for role in event.audience if role in _REPORT_ROLES]
    if not roles:
        return []
    role_label = "/".join(dict.fromkeys(roles))
    action = _short_action(event)
    if not action:
        return []
    return [
        (role_label, f"转发/通知到位；{action}"),
        ("其他人", f"如符合条件，{action}"),
    ]


def _one_line(event: Event, now: dt.datetime) -> str:
    group = event.groups[0] if event.groups else "群"
    sender = event.senders[0] if event.senders else "有人"
    action = _short_action(event, 60) or event.title[:60]
    bits = [f"{group}的{sender}发了：{action}"]
    if event.deadline.value:
        bits.append(_clock(event.deadline.value, now))
    if event.venue:
        bits.append(event.venue)
    links = re.findall(r"https?://[^\s，。；)）]+", event.evidence)
    if links:
        bits.append(links[0])
    return "；".join(bits)


def one_line(event: Event, now: dt.datetime | None = None) -> str:
    return _one_line(event, now or dt.datetime.now(TZ))


def render_push_text(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    max_items: int = 30,
    message_count: int = 0,
) -> str:
    """给推送用的纯文本：A/B/C/D 分节，一句话 + 关键字段 + 角色变体。"""
    moment = now or dt.datetime.now(TZ)
    active = [event for event in select_current(events, now=moment) if final_class(event) != "E"]
    active.sort(key=lambda event: (-priority_of(event, moment), event.deadline.value or dt.datetime.max.replace(tzinfo=TZ)))
    buckets: dict[str, list[Event]] = {key: [] for key in ("A", "B", "C", "D")}
    for event in active:
        buckets[final_class(event)].append(event)
    lines = [f"【通知汇总】{moment.strftime('%Y-%m-%d %H:%M')} · {message_count} 条消息"]
    for key, title in (("A", "A 必须处理"), ("B", "B 需要核验"), ("C", "C 可选参与"), ("D", "D 仅需知悉")):
        items = buckets[key]
        if not items:
            continue
        lines.append("")
        lines.append(f"{title}（{len(items)}）")
        for index, event in enumerate(items[:max_items], 1):
            flags = []
            if event.deadline.value and event.deadline.value < moment:
                flags.append("已逾期")
            if event.status == "updated":
                flags.append("有更新")
            if event.status == "cancelled":
                flags.append("已取消")
            flag = f"［{'·'.join(flags)}］" if flags else ""
            lines.append(f"{index}. {one_line(event, moment)}{flag}")
            if event.deadline.value or event.deadline.unresolved:
                lines.append(f"   {_deadline_line(event, moment)}")
            for label, text in _role_variants(event):
                lines.append(f"   如果你是{label}：{text}")
            source = " · ".join(event.groups[:2]) or "来源未知"
            sender = "、".join(event.senders[:2]) or "发送者未知"
            lines.append(f"   {source} · {sender}")
    return "\n".join(lines).rstrip() + "\n"


def select_current(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    active_days: int = 10,
    future_days: int = 30,
    overdue_days: int = 7,
) -> list[Event]:
    """日报窗口：最近消息 + 未来截止；超过 overdue_days 的逾期只归档。"""
    moment = now or dt.datetime.now(TZ)
    window_start = moment - dt.timedelta(days=active_days)
    future_end = moment + dt.timedelta(days=future_days)
    overdue_start = moment - dt.timedelta(days=overdue_days)

    def in_window(event: Event) -> bool:
        deadline = event.deadline.value
        if deadline:
            if deadline < overdue_start:
                return False
            if deadline <= future_end:
                return True
        if event.event_start:
            if event.event_start < moment - dt.timedelta(days=2):
                return False
            if event.event_start <= future_end:
                return True
        last = parse_ts(event.last_ts)
        return bool(last and window_start <= last <= future_end)

    return [event for event in events if in_window(event)]


def render_report(
    events: Sequence[Event],
    *,
    now: dt.datetime | None = None,
    max_per_section: int = 40,
    active_days: int = 10,
    future_days: int = 30,
    overdue_days: int = 7,
) -> str:
    moment = now or dt.datetime.now(TZ)
    active = select_current(
        events, now=moment, active_days=active_days, future_days=future_days, overdue_days=overdue_days
    )
    scored = sorted(active, key=lambda item: (-priority_of(item, moment), item.deadline.value or dt.datetime.max.replace(tzinfo=TZ)))
    buckets: dict[str, list[Event]] = {key: [] for key in SECTION_TITLES}
    for event in scored:
        buckets[final_class(event)].append(event)

    lines = [f"# 关注源通知汇总 · {moment.strftime('%Y-%m-%d %H:%M')}", ""]
    counts = " · ".join(f"{key} {len(buckets[key])}" for key in ("A", "B", "C", "D", "E"))
    lines.append(f"统计：{counts}（窗口内 {len(scored)} 个事件；历史归档 {len(events) - len(active)} 个未展示）")
    lines.append("")
    for key in ("A", "B", "C", "D"):
        items = buckets[key][:max_per_section]
        if not items:
            continue
        lines.append(f"## {SECTION_TITLES[key]}")
        lines.append("")
        for index, event in enumerate(items, 1):
            flags = []
            if event.status == "updated":
                flags.append("有更新")
            if event.status == "cancelled":
                flags.append("已取消")
            if event.relevance == "unknown":
                flags.append("适用性待确认")
            if event.deadline.unresolved:
                flags.append("时间待确认")
            if event.deadline.value and event.deadline.value < moment:
                flags.append("已逾期")
            flag_text = f"［{' · '.join(flags)}］" if flags else ""
            lines.append(f"{index}. **{event.action or event.title}**{flag_text}")
            lines.append(f"   - 一句话：{_one_line(event, moment)}")
            lines.append(f"   - {_deadline_line(event, moment)}")
            if event.event_start:
                lines.append(f"   - 活动时间：{_clock(event.event_start, moment)}")
            if event.venue:
                lines.append(f"   - 地点：{event.venue}")
            if event.audience:
                lines.append(f"   - 适用：{'、'.join(event.audience)}")
            for label, text in _role_variants(event):
                lines.append(f"   - 如果你是{label}：{text}")
            if event.eligibility:
                lines.append(f"   - 资格/要求：{'；'.join(event.eligibility)}")
            if key == "B":
                lines.append(f"   - 待确认：{'；'.join(event.reasons[-2:]) or '证据不足'}")
            if event.updates:
                lines.append(f"   - 变更：{'；'.join(event.updates[-3:])}")
            source = " · ".join(event.groups[:3]) or "来源未知"
            who = "、".join(event.senders[:3]) or "发送者未知"
            lines.append(f"   - 依据：{source} · {who} · `{event.first_ts[:16]}` · {event.source_ids[0] if event.source_ids else ''}")
            if event.evidence:
                snippet = re.sub(r"\s+", " ", event.evidence)[:120]
                lines.append(f"   - 原文：{snippet}")
            lines.append("")
    if buckets["E"]:
        lines.append(f"## {SECTION_TITLES['E']}")
        lines.append("")
        lines.append(f"- 已过滤 {len(buckets['E'])} 个事件（闲聊 / 不适用 / 已取消）。")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------
# 一键分析
# --------------------------------------------------------------------------


def analyse(
    rows: Sequence[Mapping[str, Any]],
    user: UserProfile,
    *,
    now: dt.datetime | None = None,
) -> tuple[list[Event], dict[str, SourceProfile]]:
    profiles = build_source_profiles(rows)
    events: list[Event] = []
    for row in sorted(rows, key=lambda item: str(item.get("ts") or "")):
        group_id = str(row.get("group_id") or "")
        profile = profiles.get(group_id) or SourceProfile(group_id=group_id, name=group_id)
        features = message_features(row, profile, user)
        event = extract_event(row, features, profile, user)
        if event is not None:
            if events:
                previous = events[-1]
                gap = _minutes_between(previous.last_ts, event.first_ts)
                same_sender = bool(set(previous.senders) & set(event.senders))
                same_group = bool(set(previous.groups) & set(event.groups))
                fragment = (
                    features.kind == "attachment"
                    or is_link_only(event.evidence)
                    or (len(event.evidence) < 30 and event.category == previous.category)
                )
                continuation = event.evidence.startswith(("这个", "上述", "以上", "补充", "另外", "具体"))
                reminder = (
                    gap is not None
                    and gap <= 360
                    and len(event.evidence) <= 40
                    and event.deadline.value is None
                    and event.category == previous.category
                )
                if same_sender and same_group and (
                    (gap is not None and gap <= 30 and continuation)
                    or (gap is not None and gap <= 15 and fragment)
                    or reminder
                ):
                    previous.source_ids = list(dict.fromkeys(previous.source_ids + event.source_ids))
                    previous.updates.append("补充：%s" % event.evidence[:40])
                    if not previous.venue and event.venue:
                        previous.venue = event.venue
                    continue
            # 纯附件没有父事件时不单独成条：文件名进不了汇报，只会制造噪声。
            if features.kind == "attachment" and (not event.action or event.action.startswith("[")):
                continue
            events.append(event)
    merged = aggregate(events)
    for event in merged:
        event.priority = priority_of(event, now or dt.datetime.now(TZ))
    return merged, profiles


def report(
    rows: Sequence[Mapping[str, Any]],
    user: UserProfile | None = None,
    *,
    now: dt.datetime | None = None,
) -> str:
    profile = user or UserProfile(grade="2024", college="工商管理学院", roles=("团员", "入党积极分子", "学员"))
    events, _profiles = analyse(rows, profile, now=now)
    return render_report(events, now=now)
