# -*- coding: utf-8 -*-
"""云端合成黄金集（阶段 0 度量地基）。

全部样本为合成脱敏消息：群名/人名/课程/金额/验证码均为虚构，不含真实标识。
期望一律按「正确行为」写；现算法达不到的用例标 ``xfail`` 并注明对应盘点
编号（P0-x / P1-x，见 noti-algorithm/AUDIT-2026-12-28.md）或八幡 24 条
边界编号（B1..B24），在 unittest 里以 expectedFailure 运行。修好后由整合方
摘掉 xfail 标记——摘标记前先确认用例确实转绿，不许把错误行为改写成期望。

``CASES`` + ``evaluate_case`` 同时供 noti-algorithm/golden_metrics.py 计算
漏报/误报/分类/时间/合并/一致率基线，两边共用同一套判定，避免口径漂移。
"""

from __future__ import annotations

import datetime as dt
import json
import unittest
from types import SimpleNamespace

from noti.domain import rules_v2 as r

TZ = dt.timezone(dt.timedelta(hours=8))
# 合成用户画像：2024 级、文理学院（虚构）。
USER = r.UserProfile(grade="2024", college="文理学院", class_name="文理241",
                     roles=("团员", "学员"))

NOTICE_GROUP = ("g-notice", "文理241通知群")
COURSE_GROUP = ("g-course", "高数课程群")


def M(text, *, mid="m1", ts="2026-12-28T10:00:00+08:00", group=NOTICE_GROUP,
      sender="学委甲", role="admin"):
    return {
        "group_id": group[0], "group_name": group[1], "text": text, "ts": ts,
        "sender_name": sender, "sender_id": "u-" + sender, "role": role,
        "message_id": mid, "segments": [],
    }


def _case(cid, boundary, title, kind, messages, expect, *, xfail=None,
          now="2026-12-28T12:00:00+08:00", settings=None):
    return {"id": cid, "boundary": boundary, "title": title, "kind": kind,
            "messages": messages, "expect": expect, "xfail": xfail,
            "now": now, "settings": settings or {}}


# ---------------------------------------------------------------------------
# 黄金集用例。kind: batch=analyse 批量 / single=analyse_message 单条 /
# deadline=extract_deadline+extract_event_start / inbox=inbox._classify_row /
# consistency=同批消息收件箱 vs 汇总 bucket 一致 / custom=特殊契约。
# expect.by_source: {message_id: {bucket,class,category,status,deadline,
#   event_start,summary_contains,summary_not_contains}}
# ---------------------------------------------------------------------------
CASES = [
    # ---- B1-B5 去重合并 -------------------------------------------------
    _case("merge_dup_keep_fullest", "B1", "重复通知合并并保留最全信息", "batch",
          [M("请提交高数作业。", mid="d1", ts="2026-12-28T09:00:00+08:00"),
           M("请全体同学于12月30日18:00前提交高数作业至教学楼301，逾期不收。",
             mid="d2", ts="2026-12-28T09:30:00+08:00")],
          {"event_count": 1, "merged": [["d1", "d2"]],
           "by_source": {"d2": {"bucket": "must",
                                "deadline": "2026-12-30T18:00:00+08:00",
                                "summary_contains": ["教学楼301"]}}},
          ),
    _case("merge_forward_chain", "B2", "同一通知转发三群只算一件", "batch",
          [M("请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="f1",
             ts="2026-12-28T09:00:00+08:00"),
           M("请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="f2",
             group=COURSE_GROUP, ts="2026-12-28T09:01:00+08:00"),
           M("请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="f3",
             group=("g-study", "学习委员群"), ts="2026-12-28T09:02:00+08:00")],
          {"event_count": 1, "merged": [["f1", "f2", "f3"]],
           "by_source": {"f1": {"bucket": "must"}}}),
    _case("merge_time_change_overwrites", "B3", "改时间覆盖旧截止并标变更", "batch",
          [M("请全体同学于12月30日18:00前提交高数作业。", mid="t1",
             ts="2026-12-28T09:00:00+08:00"),
           M("高数作业提交时间改到12月31日18:00，请全体同学按新时间提交高数作业。",
             mid="t2", ts="2026-12-28T15:00:00+08:00")],
          {"event_count": 1, "merged": [["t1", "t2"]],
           "by_source": {"t1": {"bucket": "must", "status": "updated",
                                "deadline": "2026-12-31T18:00:00+08:00"}}},
          ),
    _case("merge_cancel_disappears_from_must", "B4", "取消后不再出现在必看", "batch",
          [M("请全体同学于12月30日18:00前提交材料。", mid="x1",
             ts="2026-12-28T09:00:00+08:00"),
           M("通知：本次材料收集取消，无需提交。", mid="x2",
             ts="2026-12-28T15:00:00+08:00")],
          {"event_count": 1, "merged": [["x1", "x2"]],
           "by_source": {"x1": {"bucket": "info", "status": "cancelled"}},
           "render_not_contains": ["A 必须处理"]}),
    _case("merge_same_lecture_diff_dates", "B5", "同名讲座不同日期不误杀", "batch",
          [M("学术讲座将于12月30日19:00在报告厅举办，欢迎参加。", mid="l1",
             ts="2026-12-28T09:00:00+08:00"),
           M("学术讲座将于1月6日19:00在报告厅举办，欢迎参加。", mid="l2",
             ts="2026-12-28T09:05:00+08:00")],
          {"event_count": 2, "separate": [["l1", "l2"]],
           "by_source": {"l1": {"event_start": "2026-12-30T19:00:00+08:00"},
                         "l2": {"event_start": "2027-01-06T19:00:00+08:00"}}},
          ),
    _case("merge_same_homework_diff_weeks", "B5", "同名作业隔周不误杀", "batch",
          [M("请于12月30日前提交本周高数作业。", mid="w1",
             ts="2026-12-28T09:00:00+08:00"),
           M("请于1月13日前提交本周高数作业。", mid="w2",
             ts="2027-01-11T09:00:00+08:00")],
          {"event_count": 2, "separate": [["w1", "w2"]],
           "by_source": {"w1": {"bucket": "must"}, "w2": {"bucket": "must"}}},
          now="2027-01-11T12:00:00+08:00"),
    _case("merge_overwide_gaoshu_english", "B5/P0-5", "高数/英语作业不合并、延期并回高数", "batch",
          [M("请于12月30日前提交高数作业。", mid="a1", ts="2026-12-28T09:00:00+08:00"),
           M("请于12月30日前提交英语作业。", mid="a2", ts="2026-12-28T09:05:00+08:00"),
           M("高数作业延期至1月3日提交。", mid="a3", ts="2026-12-28T09:10:00+08:00")],
          {"event_count": 2, "merged": [["a1", "a3"]], "separate": [["a1", "a2"]],
           "by_source": {"a1": {"bucket": "must",
                                "deadline": "2027-01-03T23:59:00+08:00"},
                         "a2": {"bucket": "must",
                                "deadline": "2026-12-30T23:59:00+08:00"}}},
          ),

    # ---- B6-B10 时间 ----------------------------------------------------
    _case("time_deadline_in_body", "B6", "正文深处截止抽出", "deadline",
          [M("各位同学，本学期课程即将结束，复习资料已上传到群文件，请大家自行下载查看，"
             "如有疑问可在答疑时间咨询。作业请于12月30日20:00前提交到学习平台，逾期系统关闭。")],
          {"deadline": "2026-12-30T20:00:00+08:00"}),
    _case("time_tonight_clock", "B7", "今晚8点换算", "deadline",
          [M("今晚8点前提交作业。")], {"deadline": "2026-12-28T20:00:00+08:00"}),
    _case("time_this_friday", "B7", "本周五跨月换算（周一消息）", "deadline",
          [M("请于本周五前提交作业。")], {"deadline": "2027-01-01T23:59:00+08:00"}),
    _case("time_bare_friday_from_saturday", "B7", "裸周五跨周换算（周六消息）", "deadline",
          [M("请于周五前提交作业。", ts="2026-12-26T10:00:00+08:00")],
          {"deadline": "2027-01-01T23:59:00+08:00"}),
    _case("time_month_end", "B7", "月底换算", "deadline",
          [M("请于月底前提交总结。")], {"deadline": "2026-12-31T23:59:00+08:00"}),
    _case("time_after_holiday_unresolved", "B7", "节后无法落地须标待确认而非静默丢弃", "deadline",
          [M("节后第一天请提交材料。")], {"deadline": None, "unresolved": True}),
    _case("time_tomorrow_cross_month", "B7", "明天跨月换算", "deadline",
          [M("明天18:00前提交作业。", ts="2026-01-31T10:00:00+08:00")],
          {"deadline": "2026-02-01T18:00:00+08:00"}),
    _case("time_next_friday_anchor", "B7/P0-3", "下周五日历周锚点（周六消息）", "deadline",
          [M("请于下周五前提交作业。", ts="2026-12-26T10:00:00+08:00")],
          {"deadline": "2027-01-01T23:59:00+08:00"}),
    _case("time_next_monday_anchor", "B7/P0-3", "下周一日历周锚点（周六消息）", "deadline",
          [M("请于下周一前提交作业。", ts="2026-12-26T10:00:00+08:00")],
          {"deadline": "2026-12-28T23:59:00+08:00"}),
    _case("time_cross_year_jan5", "B7/P0-3", "无年份日期跨年滚动 1月5日", "deadline",
          [M("请于1月5日前提交材料。", ts="2026-12-26T10:00:00+08:00")],
          {"deadline": "2027-01-05T23:59:00+08:00"}),
    _case("time_cross_year_exam_start", "B7/P0-3", "跨年考试活动时间滚动", "deadline",
          [M("期末考试定于1月8日上午9点举行，请提前到场。", ts="2026-12-26T10:00:00+08:00")],
          {"event_start": "2027-01-08T09:00:00+08:00"}),
    _case("time_multi_deadline_main", "B8/P0-3", "多截止主截止取最近未来（报名）", "deadline",
          [M("报名截止12月30日，材料请于1月10日前提交。", ts="2026-12-26T10:00:00+08:00")],
          {"deadline": "2026-12-30T23:59:00+08:00"}),
    _case("time_multi_deadline_secondary_kept", "B8/P0-3", "多截止次要时间点保留在事件载荷", "batch",
          [M("报名截止12月30日，材料请于1月10日前提交。", mid="md1",
             ts="2026-12-26T10:00:00+08:00")],
          {"by_source": {"md1": {"bucket": "must"}},
           "payload_contains": ["2027-01-10"]}),
    _case("time_multi_same_month_main", "B8", "同月多截止取最早", "deadline",
          [M("报名截止12月29日，材料请于12月30日前提交。")],
          {"deadline": "2026-12-29T23:59:00+08:00"}),
    _case("time_event_and_deadline_separate", "B8", "活动时间与报名截止不串", "deadline",
          [M("讲座12月30日19:00在报告厅举办，请于12月29日前报名参加。")],
          {"deadline": "2026-12-29T23:59:00+08:00",
           "event_start": "2026-12-30T19:00:00+08:00"}),
    _case("time_relative_day_keeps_clock", "B8/P0-3", "相对日活动时间保留钟点", "deadline",
          [M("明天下午2点在报告厅举办讲座，请准时参加。")],
          {"event_start": "2026-12-29T14:00:00+08:00"}),
    _case("time_half_past_cn", "B9", "下午三点半换算", "deadline",
          [M("请于下午三点半前提交作业。")], {"deadline": "2026-12-28T15:30:00+08:00"}),
    _case("time_cn_minutes", "B9/P0-3", "中文分钟三点四十五分", "deadline",
          [M("请于下午三点四十五分前提交作业。")],
          {"deadline": "2026-12-28T15:45:00+08:00"}),
    _case("time_twenty_cn", "B9/P0-3", "二十点换算", "deadline",
          [M("请于二十点前提交作业。")], {"deadline": "2026-12-28T20:00:00+08:00"}),
    _case("time_date_only_end_of_day", "B9", "只有日期按当日末", "deadline",
          [M("请于12月30日前提交作业。")], {"deadline": "2026-12-30T23:59:00+08:00"}),
    _case("time_noon", "B9", "中午12点不误转", "deadline",
          [M("请于明天中午12点前提交作业。")], {"deadline": "2026-12-29T12:00:00+08:00"}),
    _case("time_three_days_cn", "B9/P0-3", "三天内相对期限", "deadline",
          [M("请于三天内提交材料。")], {"deadline": "2026-12-31T10:00:00+08:00"}),
    _case("time_two_hours_cn", "B9/P0-3", "两小时内相对期限", "deadline",
          [M("请于两小时内反馈。")], {"deadline": "2026-12-28T12:00:00+08:00"}),
    _case("time_thirty_minutes", "B9", "30分钟内相对期限", "deadline",
          [M("请于30分钟内反馈确认。")], {"deadline": "2026-12-28T10:30:00+08:00"}),
    _case("time_day31_small_month", "B9/P0-3", "小月31号顺延", "deadline",
          [M("请于31号前提交材料。", ts="2026-04-28T10:00:00+08:00")],
          {"deadline": "2026-05-01T23:59:00+08:00"}),
    _case("time_minute99_rejected", "B9/P0-3", "分钟99不静默钳制", "deadline",
          [M("请于12月30日18:99前提交作业。")], {"deadline": None}),
    _case("time_explicit_past_year_kept", "B9/P0-3", "显式旧年份不擅自改今年", "deadline",
          [M("请于2025年12月30日前提交材料。")],
          {"deadline": "2025-12-30T23:59:00+08:00"}),
    _case("time_expired_deprioritized", "B10", "过期一周排在今天截止之后", "batch",
          [M("请于12月20日前提交英语作业。", mid="overdue",
             ts="2026-12-18T09:00:00+08:00"),
           M("请于今天18:00前提交高数作业。", mid="today",
             ts="2026-12-28T09:00:00+08:00")],
          {"priority_order": ["today", "overdue"],
           "by_source": {"today": {"bucket": "must"}, "overdue": {"bucket": "must"}}},
          now="2026-12-28T10:00:00+08:00"),
    _case("time_expired_archived", "B10", "逾期超7天归档不进当前窗口", "custom",
          [M("请于12月20日前提交英语作业。", mid="overdue",
             ts="2026-12-18T09:00:00+08:00"),
           M("请于今天18:00前提交高数作业。", mid="today",
             ts="2026-12-28T09:00:00+08:00")],
          {"check": "select_current_excludes_overdue"},
          now="2026-12-28T10:00:00+08:00"),

    # ---- B11-B15 分类 ---------------------------------------------------
    _case("classify_notice_among_chat", "B11", "闲聊夹真通知捞出、闲聊不建事件", "batch",
          [M("哈哈哈昨晚那场球太绝了", mid="chat1", sender="同学乙", role="member",
             ts="2026-12-28T09:00:00+08:00"),
           M("谁有充电器借我一下", mid="chat2", sender="同学丙", role="member",
             ts="2026-12-28T09:01:00+08:00"),
           M("请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="n1",
             ts="2026-12-28T09:02:00+08:00"),
           M("收到收到", mid="chat3", sender="同学乙", role="member",
             ts="2026-12-28T09:03:00+08:00")],
          {"event_count": 1, "no_event_for": ["chat1", "chat2", "chat3"],
           "by_source": {"n1": {"bucket": "must"}}}),
    _case("classify_pure_chat_no_event", "B11", "通知群纯闲聊不建事件", "single",
          [M("今晚食堂的麻辣烫真好吃哈哈哈", sender="同学乙", role="member")],
          {"no_event": True}),
    _case("classify_ack_no_event", "B11", "收到回复不建事件", "single",
          [M("收到，谢谢老师！", sender="同学乙", role="member")],
          {"no_event": True}),
    _case("classify_question_with_action_verb", "B11", "带动作词的提问不是通知", "single",
          [M("作业交错了能重新提交吗？", sender="同学乙", role="member")],
          {"no_event": True, "allow_filtered": True}),
    _case("classify_course_group_inbox", "B11/P0-1", "课程群作业收件箱不降级", "single",
          [M("各位同学请于12月30日前提交高数作业，逾期不收。", group=COURSE_GROUP)],
          {"bucket": "must", "deadline": "2026-12-30T23:59:00+08:00"},
),
    _case("classify_emoji_group_name", "B11/P0-1", "纯emoji群名不决定定性", "single",
          [M("各位同学请于12月30日前提交高数作业，逾期不收。",
             group=("g-emoji", "🌸🌸🌸"))],
          {"bucket": "must"},
),
    _case("classify_digit_group_name", "B11/P0-1", "纯数字群名不决定定性", "single",
          [M("各位同学请于12月30日前提交高数作业，逾期不收。",
             group=("g-digit", "20240241"))],
          {"bucket": "must"},
),
    _case("consistency_course_group", "B11/P0-1", "收件箱与汇总同输入同bucket（课程群）",
          "consistency",
          [M("各位同学请于12月30日前提交高数作业，逾期不收。", mid=f"c{i}",
             group=COURSE_GROUP, ts=f"2026-12-28T09:{i:02d}:00+08:00")
           for i in range(20)],
          {"labels": {"c0": "must"}},
),
    _case("consistency_notice_group", "B11", "收件箱与汇总一致（通知群）", "consistency",
          [M("请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="n1")],
          {"labels": {"n1": "must"}}),
    _case("classify_notice_buried_in_chatty_course_group", "B11/P0-1",
          "闲聊多的课程群里真通知仍必看", "batch",
          [M(f"闲聊第{i}句，今天天气不错哈哈", mid=f"chat{i}", group=COURSE_GROUP,
             sender="同学乙", role="member", ts=f"2026-12-28T09:{i:02d}:00+08:00")
           for i in range(15)]
          + [M("各位同学请于12月30日前提交高数作业，逾期不收。", mid="n1",
               group=COURSE_GROUP, ts="2026-12-28T09:20:00+08:00")],
          {"by_source": {"n1": {"bucket": "must"}}}),
    _case("classify_tomorrow_gaoshu_homework", "B11/P0-6", "明天交高数作业口语短通知", "single",
          [M("明天交高数作业", group=COURSE_GROUP)],
          {"bucket": "must", "deadline": "2026-12-29T23:59:00+08:00"},
),
    _case("classify_optional_word_plus_mandatory_signin", "B13/P0-4",
          "可选词+必须签到进必看", "single",
          [M("欢迎参加讲座，全体同学必须签到，请于12月30日前报名。")],
          {"bucket": "must"},
),
    _case("classify_monitor_stats_list", "B13/P0-4", "班长统计名单是真任务", "single",
          [M("请各班班长统计未交名单并上报，截止12月30日18:00。")],
          {"bucket": "must", "deadline": "2026-12-30T18:00:00+08:00"},
),
    _case("classify_pingjiao_before_scores", "B13/P0-4", "评教未完成无法看成绩是真任务", "single",
          [M("请于12月30日前完成评教，未评教无法查看成绩。")],
          {"bucket": "must", "deadline": "2026-12-30T23:59:00+08:00"},
),
    _case("classify_other_grade_filtered", "B13", "其他年级通知过滤", "single",
          [M("请2025级全体同学于12月30日前提交实习报告。")],
          {"bucket": "filtered"}),
    _case("inbox_other_grade_verdict_noise", "B13/P0-4", "已过滤在收件箱verdict为noise",
          "inbox",
          [M("请2025级全体同学于12月30日前提交实习报告。")],
          {"verdict": "noise", "bucket": "filtered"},
          # 画像须显式配置：未配置时按 P0-2 只判 B 待核验，不判 E 过滤；
          # 本用例测的是「已配置 2024 级时其他年级过滤且 verdict=noise」。
          settings={"self_grade": "2024", "self_college": "文理学院",
                    "self_class_name": "文理241", "self_roles": ("团员",)},
),
    _case("inbox_profile_from_settings", "B13/P0-2", "画像来自配置时其他年级变必看", "inbox",
          [M("请2025级全体同学于12月30日前提交实习报告。")],
          {"verdict": "notice", "bucket": "must"},
          settings={"self_grade": "2025", "self_college": "文理学院",
                    "self_class_name": "文理251", "self_roles": ("团员",)}),
    _case("config_profile_fields_exist", "B13/P0-2", "配置层有用户画像字段", "custom",
          [], {"check": "config_profile_fields"},
),
    _case("bucket_unknown_review_optional_to_b", "B13/P0-4",
          "待核验不被可选吞掉", "custom", [],
          {"check": "final_class_unknown_review", "action_class": "optional"},
),
    _case("bucket_unknown_review_info_to_b", "B13/P0-4",
          "待核验不被知悉吞掉", "custom", [],
          {"check": "final_class_unknown_review", "action_class": "info"},
),
    _case("classify_exam_register_primary", "B12", "考试报名主类别与必看", "single",
          [M("期末考试报名通知：请于12月30日前登录系统报名参加期末考试，未报名者不得参加考试。")],
          {"bucket": "must", "category": "exam"}),
    _case("classify_multi_label", "B12", "跨类通知多标签保留", "batch",
          [M("期末考试报名通知：请于12月30日前登录系统报名参加期末考试，未报名者不得参加考试。",
             mid="ml1")],
          {"by_source": {"ml1": {"bucket": "must"}},
           "categories_include": ["exam"]}),
    _case("classify_employment_lecture_category", "B12", "就业讲座在报告厅不是作业类", "single",
          [M("就业讲座将于12月30日19:00在报告厅举办，欢迎参加。")],
          {"bucket": "optional", "category_in": ["meeting", "activity"]}),
    _case("classify_marketing_urgent_title", "B13", "紧急标题营销不骗进必看/知悉", "single",
          [M("【紧急】限时优惠！考研课程扫码报名立减500元，今天报名还送资料包，名额有限速来抢购！",
             group=("g-ad", "考研交流群"), sender="课程顾问", role="member")],
          {"bucket": "filtered", "allow_no_event": True}),
    _case("classify_real_urgent_notice", "B13", "真紧急通知进必看", "single",
          [M("【紧急通知】请全体同学于今晚20:00前提交高数作业，逾期不收。")],
          {"bucket": "must", "deadline": "2026-12-28T20:00:00+08:00"}),
    _case("classify_verification_code_bucket", "B14", "验证码时效件进必看", "single",
          [M("【示例平台】您的验证码为483920，5分钟内有效，请勿泄露。",
             group=("g-sms", "短信通知"), sender="示例平台", role="member")],
          {"bucket": "must"}),
    _case("classify_verification_code_deadline_summary", "B14",
          "验证码截止与码值进摘要", "single",
          [M("【示例平台】您的验证码为483920，5分钟内有效，请勿泄露。",
             group=("g-sms", "短信通知"), sender="示例平台", role="member")],
          {"bucket": "must", "deadline": "2026-12-28T10:05:00+08:00",
           "summary_contains": ["483920"]}),
    _case("classify_bill_deadline_amount", "B14", "账单重要不急：还款日与金额保留", "single",
          [M("【示例银行】您本期账单应还1280.50元，还款日为1月5日，请按时还款。",
             group=("g-sms", "短信通知"), sender="示例银行", role="member")],
          {"bucket": "must", "deadline": "2027-01-05T23:59:00+08:00",
           "summary_contains": ["1280.50"]}),
    _case("classify_express_not_lost", "B15", "私人快递不被过滤", "single",
          [M("【示例快递】您的包裹已到达菜鸟驿站，取件码8-3-5021，请凭码取件。",
             group=("g-sms", "短信通知"), sender="示例快递", role="member")],
          {"bucket_in": ["must", "info"]}),
    _case("classify_express_code_in_summary", "B15/B16", "取件码进摘要", "single",
          [M("【示例快递】您的包裹已到达菜鸟驿站，取件码8-3-5021，请凭码取件。",
             group=("g-sms", "短信通知"), sender="示例快递", role="member")],
          {"summary_contains": ["8-3-5021"]}),
    _case("classify_approval_work_group", "B15/P0-1", "工作群审批进必看", "single",
          [M("请各位部长于12月30日18:00前审批活动经费申请表并反馈审批结果，逾期将影响活动开展。",
             group=("g-work", "学生会工作群"))],
          {"bucket": "must", "deadline": "2026-12-30T18:00:00+08:00"},
),
    _case("classify_approval_notice_group", "B15", "通知群审批进必看", "single",
          [M("请于12月30日18:00前审批活动经费申请表，逾期将影响活动开展。")],
          {"bucket": "must", "deadline": "2026-12-30T18:00:00+08:00"}),

    # ---- B16-B20 摘要 ---------------------------------------------------
    _case("summary_amount_percent_verbatim", "B16", "金额与百分比原样保留", "batch",
          [M("请于12月30日前缴纳教材费128.50元，逾期将收取5%的滞纳金。", mid="s1")],
          {"by_source": {"s1": {"bucket": "must",
                                "summary_contains": ["128.50", "5%"]}}}),
    _case("summary_code_people_percent", "B16", "人数百分比码原样保留", "batch",
          [M("志愿者招募限30人，报名人数已达60%，请于12月30日前报名，取件码为8-3-5021。",
             mid="s1")],
          {"by_source": {"s1": {"summary_contains": ["30人", "60%", "8-3-5021"]}}}),
    _case("summary_negation_consequence", "B17", "否定条件（未交扣分）不丢", "batch",
          [M("请于12月30日前提交作业，未提交者扣平时分10分；不参加班会的同学须提前请假，不得无故缺席。",
             mid="s1")],
          {"by_source": {"s1": {"bucket": "must",
                                "summary_contains": ["未提交者扣"]}}}),
    _case("summary_negation_second_clause", "B17", "第二否定条件（请假）不丢", "batch",
          [M("请于12月30日前提交作业，未提交者扣平时分10分；不参加班会的同学须提前请假，不得无故缺席。",
             mid="s1")],
          {"by_source": {"s1": {"summary_contains": ["请假", "不得无故缺席"]}}}),
    _case("summary_who_where_to_whom", "B18", "谁负责在哪交给谁齐全", "batch",
          [M("请各班班长于12月30日18:00前将统计名单交到教学楼301办公室，交给辅导员老师。",
             mid="s1")],
          {"by_source": {"s1": {"bucket": "must",
                                "summary_contains": ["班长", "教学楼301", "辅导员"]}}}),
    _case("summary_long_message_five_points", "B19", "长消息五要点齐全", "batch",
          [M("通知：1.请全体同学于12月30日18:00前提交课程论文电子版至学习平台；"
             "2.论文字数不少于3000字，格式须符合附件模板；3.纸质版交到教学楼301办公室；"
             "4.未按时提交者平时分扣10分；5.有疑问请联系学委甲，答疑时间为12月29日14:00。",
             mid="long1")],
          {"by_source": {"long1": {"bucket": "must",
                                   "summary_contains": ["3000字", "纸质版", "扣10分", "答疑"]}}}),
    _case("summary_attachment_hint_inline", "B20", "详见附件提示保留", "batch",
          [M("请于12月30日前按要求提交材料，详细要求见附件《材料提交说明.docx》，请仔细阅读后填写。",
             mid="s1")],
          {"by_source": {"s1": {"bucket": "must",
                                "summary_contains": ["附件", "材料提交说明.docx"]}}}),
    _case("summary_attachment_follow_shown", "B20", "跟随附件文件名出现在推送摘要", "batch",
          [M("请于12月30日前按附件要求提交材料。", mid="at1",
             ts="2026-12-28T09:00:00+08:00"),
           M("[文件:材料提交说明.docx]", mid="at2", ts="2026-12-28T09:01:00+08:00")],
          {"event_count": 1, "merged": [["at1", "at2"]],
           "render_contains": ["材料提交说明.docx"]}),

    # ---- B21-B24 排序 ---------------------------------------------------
    _case("sort_due_within_two_hours_first", "B21", "两小时内截止排最前", "batch",
          [M("请于12月31日前提交课程总结。", mid="later", ts="2026-12-28T09:00:00+08:00"),
           M("请于今天12:00前提交高数作业。", mid="soon", ts="2026-12-28T10:00:00+08:00")],
          {"priority_order": ["soon", "later"],
           "by_source": {"soon": {"bucket": "must"}, "later": {"bucket": "must"}}},
          now="2026-12-28T10:30:00+08:00"),
    _case("sort_must_before_optional_soon", "B21", "必看不被临近可选挤掉", "batch",
          [M("【志愿者招募】现招募5名志愿者，今天18:00截止，欢迎报名。", mid="opt",
             ts="2026-12-28T09:00:00+08:00"),
           M("请于12月31日前提交课程总结。", mid="must", ts="2026-12-28T09:05:00+08:00")],
          {"priority_order": ["must", "opt"],
           "by_source": {"must": {"bucket": "must"}, "opt": {"bucket": "optional"}}},
          now="2026-12-28T10:00:00+08:00"),
    _case("sort_completed_not_reminded", "B22", "已完成事件不再提醒", "custom",
          [], {"check": "completed_not_rendered"}),
    _case("sort_night_quiet_hours", "B23", "夜间非紧急攒到早上（免打扰窗）", "custom",
          [], {"check": "quiet_hours"}),
    _case("merge_time_change_void_old_date", "B3", "改期作废旧日期不污染新截止", "batch",
          [M("请全体同学于12月30日18:00前提交高数作业。", mid="v1",
             ts="2026-12-28T09:00:00+08:00"),
           M("高数作业提交时间改到12月31日18:00，请全体同学按新时间提交，原12月30日的截止作废。",
             mid="v2", ts="2026-12-28T10:00:00+08:00")],
          {"event_count": 1, "merged": [["v1", "v2"]],
           "by_source": {"v1": {"bucket": "must", "status": "updated",
                                "deadline": "2026-12-31T18:00:00+08:00"}}}),
    _case("classify_public_notice_info", "B13", "奖学金公示进了解知悉不丢弃", "single",
          [M("现将本学期奖学金拟获奖名单予以公示，公示期为12月28日至12月30日，如有异议请向学院办公室反映。",
             sender="学院办公室")],
          {"bucket": "info", "deadline": "2026-12-30T23:59:00+08:00"}),
    _case("merge_completed_stops_reminding", "B22", "已全部收齐合并原事项并归已过滤", "batch",
          [M("请全体同学于12月30日18:00前提交高数作业。", mid="done1",
             ts="2026-12-28T09:00:00+08:00"),
           M("高数作业已全部收齐，本次作业收集已完成，大家不用再交了。", mid="done2",
             ts="2026-12-28T10:00:00+08:00")],
          {"event_count": 1, "merged": [["done1", "done2"]],
           "by_source": {"done1": {"bucket": "filtered", "status": "completed"}}}),
    _case("classify_conditional_done_not_completed", "B17", "已完成同学豁免不等于整件事完成", "single",
          [M("请全体同学于12月30日前完成安全教育平台学习。已完成学习的同学无需重复学习，未完成的请抓紧。")],
          {"bucket": "must", "status": "active"}),
    _case("sort_repeated_updates_no_spam", "B24", "多次更新提醒只推一件", "batch",
          [M("请全体同学于12月30日18:00前提交高数作业。", mid="u1",
             ts="2026-12-28T09:00:00+08:00"),
           M("提醒：请全体同学于12月30日18:00前提交高数作业，逾期不收。", mid="u2",
             ts="2026-12-29T09:00:00+08:00"),
           M("再次提醒：高数作业请于12月30日18:00前提交，还没交的同学抓紧。", mid="u3",
             ts="2026-12-30T09:00:00+08:00")],
          {"event_count": 1, "merged": [["u1", "u2", "u3"]],
           "by_source": {"u1": {"bucket": "must"}}},
          now="2026-12-30T10:00:00+08:00"),
    # ---- H1-H12 八幡 3.3 挑刺（2026-12-28，合成样本） -------------------
    _case("h1_express_code_deadline_fidelity", "H1", "取件码与截止保真不被短摘要砍掉", "single",
          [M("快递到驿站，取件码3-2-4815，今晚21:00前领取逾期退回",
             group=("g-sms", "短信通知"), sender="示例快递", role="member")],
          {"bucket": "must", "deadline": "2026-12-28T21:00:00+08:00",
           "summary_contains": ["3-2-4815"]}),
    _case("h2_money_direction_fidelity", "H2", "两笔金额与方向都保留不串位", "single",
          [M("退款1299元原路返回3工作日到账；另有129.90元待支付",
             group=("g-sms", "短信通知"), sender="示例银行", role="member")],
          {"summary_contains": ["退款1299元", "129.90元待支付"]}),
    _case("h3_venue_change_new_only", "H3", "地点变更只认新地点、旧地点勿去", "single",
          [M("评审由A楼301改B楼502，时间不变，勿再去A楼")],
          {"bucket": "must", "venue": "B楼502",
           "summary_contains": ["B楼502", "勿去A楼"]}),
    _case("h4_must_long_folded", "H4", "必看超长折叠、要点与截止保留、不顶走其他必看",
          "custom",
          [M("通知：请全体同学注意以下事项。"
             + "本学期教学安排说明如下，请认真阅读并遵照执行。" * 60
             + "1.请于12月30日18:00前提交课程论文电子版；2.论文不少于3000字；"
               "3.纸质版交到教学楼301；4.未按时提交扣平时分10分；"
               "5.答辩定于1月5日14:00，请提前到场。", mid="long1",
             ts="2026-12-28T09:00:00+08:00"),
           M("请于今天20:00前提交高数作业，逾期不收。", mid="other1",
             ts="2026-12-28T09:05:00+08:00")],
          {"check": "must_fold_render", "max_render_len": 640,
           "render_contains": ["已折叠", "12月30日", "1月5日", "扣平时分10分",
                               "提交高数作业"]}),
    _case("h5_maintenance_consequence_must", "H5", "停机维护带后果强制必看", "single",
          [M("今晚23:00停机维护2小时，未保存文档将丢失")],
          {"bucket": "must", "summary_contains": ["将丢失"]}),
    _case("h6_ad_urgent_word_filtered", "H6", "广告紧急词不骗进必看", "single",
          [M("紧急通知全场五折仅限今日", group=("g-ad", "商场促销群"),
             sender="商家", role="member")],
          {"bucket": "filtered", "allow_no_event": True}),
    _case("h6_ad_urgent_in_notice_group", "H6", "通知群里促销紧急词同样过滤", "single",
          [M("【紧急通知】全场五折仅限今日，速来抢购")],
          {"bucket": "filtered", "allow_no_event": True}),
    _case("h7_optional_deadline_kept", "H7", "可选参加带截止、摘要保留截止", "single",
          [M("团建报名周五截止自愿参加，未报名默认不参加")],
          {"bucket": "optional", "deadline": "2027-01-01T23:59:00+08:00",
           "summary_contains": ["01-01截止"]}),
    _case("h8_chat_flood_notice_penetrates", "H8", "200条闲聊夹真通知按消息粒度捞出", "batch",
          [M(f"闲聊第{i}句哈哈哈今天天气不错", mid=f"chat{i}", sender="同学乙",
             role="member", ts=f"2026-12-28T{8 + i // 60:02d}:{i % 60:02d}:00+08:00")
           for i in range(200)]
          + [M("明天9点前交周报逾期计入考核", mid="n1",
               ts="2026-12-28T12:30:00+08:00")],
          {"event_count": 1,
           "by_source": {"n1": {"bucket": "must",
                                "deadline": "2026-12-29T09:00:00+08:00"}}}),
    _case("h9_negation_obligation_pair", "H9", "否定与义务成对保留不读反", "single",
          [M("培训不需要考试，仅需线上签到，未签到视为缺勤")],
          {"bucket": "must",
           "summary_contains": ["不需要考试", "未签到视为缺勤"]}),
    _case("h10_multi_deadline_all_kept", "H10", "多截止全留、答辩后一周落成次要截止", "batch",
          [M("材料12月30日前交，答辩1月5日14点，答辩后一周交修改稿", mid="md1")],
          {"by_source": {"md1": {"bucket": "must",
                                 "deadline": "2026-12-30T23:59:00+08:00"}},
           "payload_contains": ["2027-01-05", "2027-01-12"]}),
    _case("h11_short_original_verbatim", "H11", "极短原文原样显示不压坏", "single",
          [M("会议取消")],
          {"bucket": "info", "status": "cancelled",
           "summary_contains": ["会议取消"]}),
    _case("h12_same_name_dept_disambiguation", "H12", "同名责任人带部门消歧", "single",
          [M("张伟财务已审批，张伟行政待确认，请行政张伟于12月30日前确认")],
          {"bucket": "must", "audience_contains": ["行政张伟"],
           "summary_contains": ["行政张伟"]}),
]


# ---------------------------------------------------------------------------
# 判定引擎：unittest 与指标脚本共用。返回 (failures, details)。
# details: labels {sid:(期望bucket, 预测bucket)}、time [(期望,预测,ok)]、
#          merge_pairs [(期望同件, 预测同件)]、consistency [(收件箱,汇总)]
# ---------------------------------------------------------------------------
def _iso(value):
    return value.isoformat() if value else None


def _summary_surface(event, now):
    return r.one_line(event, now) + "\n" + r.render_push_text([event], now=now)


def _check_event(failures, details, sid, event, spec, now):
    if event is None:
        failures.append(f"{sid}: 期望事件，实际无事件")
        return
    if "bucket" in spec:
        details["labels"][sid] = (spec["bucket"], r.bucket_of(event))
        if r.bucket_of(event) != spec["bucket"]:
            failures.append(f"{sid}: bucket 期望 {spec['bucket']} 实际 {r.bucket_of(event)}"
                            f"（class={r.final_class(event)}）")
    if "bucket_in" in spec:
        details["labels"][sid] = (spec["bucket_in"][0], r.bucket_of(event))
        if r.bucket_of(event) not in spec["bucket_in"]:
            failures.append(f"{sid}: bucket 期望 {spec['bucket_in']} 实际 {r.bucket_of(event)}")
    if "class" in spec and r.final_class(event) != spec["class"]:
        failures.append(f"{sid}: class 期望 {spec['class']} 实际 {r.final_class(event)}")
    if "category" in spec and event.category != spec["category"]:
        failures.append(f"{sid}: category 期望 {spec['category']} 实际 {event.category}")
    if "category_in" in spec and event.category not in spec["category_in"]:
        failures.append(f"{sid}: category 期望 {spec['category_in']} 实际 {event.category}")
    if "status" in spec and event.status != spec["status"]:
        failures.append(f"{sid}: status 期望 {spec['status']} 实际 {event.status}")
    if "venue" in spec and event.venue != spec["venue"]:
        failures.append(f"{sid}: venue 期望 {spec['venue']} 实际 {event.venue}")
    for needle in spec.get("audience_contains", []):
        if needle not in event.audience:
            failures.append(f"{sid}: audience 缺 {needle!r}，实际 {event.audience}")
    for key, actual in (("deadline", event.deadline.value),
                        ("event_start", event.event_start)):
        if key in spec:
            ok = _iso(actual) == spec[key]
            details["time"].append((spec[key], _iso(actual), ok))
            if not ok:
                failures.append(f"{sid}: {key} 期望 {spec[key]} 实际 {_iso(actual)}")
    surface = _summary_surface(event, now)
    for needle in spec.get("summary_contains", []):
        if needle not in surface:
            failures.append(f"{sid}: 摘要缺 {needle!r}")
    for needle in spec.get("summary_not_contains", []):
        if needle in surface:
            failures.append(f"{sid}: 摘要不应含 {needle!r}")


def evaluate_case(case):
    failures, details = [], {"labels": {}, "time": [], "merge_pairs": [],
                             "consistency": []}
    expect, now = case["expect"], r.parse_ts(case["now"])
    kind = case["kind"]
    try:
        if kind == "batch":
            events, _ = r.analyse(case["messages"], USER, now=now)
            by_source = {sid: e for e in events for sid in e.source_ids}
            if "event_count" in expect and len(events) != expect["event_count"]:
                failures.append(f"event_count 期望 {expect['event_count']} 实际 {len(events)}"
                                f" {[e.source_ids for e in events]}")
            for group in expect.get("merged", []):
                for a in group:
                    for b in group:
                        if a < b:
                            same = a in by_source and by_source.get(a) is by_source.get(b)
                            details["merge_pairs"].append((True, bool(same)))
                if len({id(by_source[s]) for s in group if s in by_source}) != 1 \
                        or any(s not in by_source for s in group):
                    failures.append(f"merged {group} 未并成一件")
            for a, b in expect.get("separate", []):
                same = a in by_source and by_source.get(a) is by_source.get(b)
                details["merge_pairs"].append((False, bool(same)))
                if same or a not in by_source or b not in by_source:
                    failures.append(f"separate {a}/{b} 应为两件")
            for sid in expect.get("no_event_for", []):
                details["labels"][sid] = ("filtered",
                                          r.bucket_of(by_source[sid]) if sid in by_source
                                          else "filtered")
                if sid in by_source:
                    failures.append(f"{sid}: 闲聊不应建事件")
            for sid, spec in expect.get("by_source", {}).items():
                _check_event(failures, details, sid, by_source.get(sid), spec, now)
            if "priority_order" in expect:
                ranked = sorted((by_source[s] for s in expect["priority_order"]
                                 if s in by_source),
                                key=lambda e: -r.priority_of(e, now))
                got = [next(s for s in expect["priority_order"] if s in e.source_ids)
                       for e in ranked]
                if got != expect["priority_order"]:
                    failures.append(f"priority_order 期望 {expect['priority_order']} 实际 {got}")
            rendered = r.render_push_text(events, now=now)
            for needle in expect.get("render_contains", []):
                if needle not in rendered:
                    failures.append(f"推送渲染缺 {needle!r}")
            for needle in expect.get("render_not_contains", []):
                if needle in rendered:
                    failures.append(f"推送渲染不应含 {needle!r}")
            if "payload_contains" in expect:
                payload = json.dumps([r.event_to_payload(e) for e in events],
                                     ensure_ascii=False)
                for needle in expect["payload_contains"]:
                    if needle not in payload:
                        failures.append(f"事件载荷缺 {needle!r}")
            if "categories_include" in expect:
                cats = []
                for e in events:
                    payload = r.event_to_payload(e)
                    cats = payload.get("categories") or getattr(e, "categories", []) or []
                if len(cats) < 2 or not set(expect["categories_include"]) <= set(cats):
                    failures.append(f"多标签期望含 {expect['categories_include']} 且≥2，实际 {cats}")
        elif kind == "single":
            row = case["messages"][0]
            event, _features, _profile = r.analyse_message(
                row, USER, now=r.parse_ts(row["ts"]))
            sid = row["message_id"]
            if expect.get("no_event"):
                details["labels"][sid] = (
                    "filtered", "filtered" if event is None else r.bucket_of(event))
                if event is not None and not (
                        expect.get("allow_filtered") and r.bucket_of(event) == "filtered"):
                    failures.append(f"期望无事件/已过滤，实际 bucket={r.bucket_of(event)}")
            elif event is None:
                if expect.get("allow_no_event") and expect.get("bucket") == "filtered":
                    details["labels"][sid] = ("filtered", "filtered")
                else:
                    failures.append("期望事件，实际无事件（被判闲聊丢弃）")
                    if "bucket" in expect:
                        details["labels"][sid] = (expect["bucket"], "filtered")
            else:
                _check_event(failures, details, sid, event, expect, now)
        elif kind == "deadline":
            row = case["messages"][0]
            base = r.parse_ts(row["ts"])
            deadline = r.extract_deadline(row["text"], base)
            start, _ = r.extract_event_start(row["text"], base)
            if "deadline" in expect:
                ok = _iso(deadline.value) == expect["deadline"]
                details["time"].append((expect["deadline"], _iso(deadline.value), ok))
                if not ok:
                    failures.append(f"deadline 期望 {expect['deadline']} 实际 {_iso(deadline.value)}")
            if "event_start" in expect:
                ok = _iso(start) == expect["event_start"]
                details["time"].append((expect["event_start"], _iso(start), ok))
                if not ok:
                    failures.append(f"event_start 期望 {expect['event_start']} 实际 {_iso(start)}")
            if expect.get("unresolved") and not deadline.unresolved:
                failures.append("期望标 unresolved 待确认，实际为空")
        elif kind in ("inbox", "consistency"):
            from noti import inbox
            settings = SimpleNamespace(**case["settings"])
            batch_bucket = {}
            if kind == "consistency":
                events, _ = r.analyse(case["messages"], USER, now=now)
                batch_bucket = {sid: r.bucket_of(e) for e in events
                                for sid in e.source_ids}
            rows = {m["message_id"]: m for m in case["messages"]}
            targets = expect.get("labels") or {case["messages"][0]["message_id"]:
                                               expect.get("bucket")}
            for sid, want_bucket in targets.items():
                m = rows[sid]
                row = {"msg_id": sid, "group_id": m["group_id"],
                       "group_name": m["group_name"], "sender_id": m["sender_id"],
                       "sender_name": m["sender_name"], "role": m["role"],
                       "ts": m["ts"], "content": m["text"]}
                verdict, _reason, extra, _event = inbox._classify_row(row, settings)
                got_bucket = extra.get("bucket", "filtered")
                if want_bucket:
                    details["labels"][sid] = (want_bucket, got_bucket)
                    if got_bucket != want_bucket:
                        failures.append(f"{sid}: 收件箱 bucket 期望 {want_bucket} 实际 {got_bucket}")
                if "verdict" in expect and verdict != expect["verdict"]:
                    failures.append(f"{sid}: verdict 期望 {expect['verdict']} 实际 {verdict}")
                if kind == "consistency":
                    details["consistency"].append((got_bucket, batch_bucket.get(sid, "filtered")))
                    if got_bucket != batch_bucket.get(sid, "filtered"):
                        failures.append(f"{sid}: 收件箱 {got_bucket} != 汇总 "
                                        f"{batch_bucket.get(sid, 'filtered')}")
        elif kind == "custom":
            check = expect["check"]
            if check == "select_current_excludes_overdue":
                events, _ = r.analyse(case["messages"], USER, now=now)
                current = {sid for e in r.select_current(events, now=now)
                           for sid in e.source_ids}
                if "overdue" in current or "today" not in current:
                    failures.append(f"select_current 应排除 overdue 保留 today，实际 {current}")
            elif check == "config_profile_fields":
                from noti.config import Settings
                fields = set(Settings.__dataclass_fields__)
                missing = {"self_grade", "self_college", "self_class_name",
                           "self_roles"} - fields
                if missing:
                    failures.append(f"Settings 缺画像字段 {sorted(missing)}")
            elif check == "final_class_unknown_review":
                event = r.Event(event_id="x", category="material", title="x",
                                action="填写", audience=["体委"],
                                action_class=expect["action_class"],
                                relevance="unknown", needs_review=True)
                if r.final_class(event) != "B":
                    failures.append(f"unknown+needs_review+{expect['action_class']} "
                                    f"期望 B 实际 {r.final_class(event)}")
            elif check == "completed_not_rendered":
                event = r.Event(event_id="x", category="homework", title="高数作业",
                                action="提交高数作业", action_class="mandatory",
                                relevance="related", status="completed",
                                last_ts="2026-12-28T09:00:00+08:00",
                                source_ids=["c1"], groups=["文理241通知群"],
                                senders=["学委甲"])
                rendered = r.render_push_text([event], now=now)
                if "高数作业" in rendered:
                    failures.append("已完成事件仍出现在推送渲染")
            elif check == "must_fold_render":
                events, _ = r.analyse(case["messages"], USER, now=now)
                rendered = r.render_push_text(events, now=now)
                if len(rendered) > expect["max_render_len"]:
                    failures.append(f"折叠后渲染 {len(rendered)} 字，超过上限 "
                                    f"{expect['max_render_len']}")
                for needle in expect.get("render_contains", []):
                    if needle not in rendered:
                        failures.append(f"折叠渲染缺 {needle!r}")
            elif check == "quiet_hours":
                from noti.config import Settings
                settings = Settings()
                for hour, want in ((23, True), (0, True), (6, True),
                                   (7, False), (22, False)):
                    got = settings.in_quiet_hours(
                        dt.datetime(2026, 12, 28, hour, 30, tzinfo=TZ))
                    if got != want:
                        failures.append(f"in_quiet_hours({hour}:30) 期望 {want} 实际 {got}")
            else:  # pragma: no cover
                failures.append(f"未知 custom check {check}")
        else:  # pragma: no cover
            failures.append(f"未知 kind {kind}")
    except Exception as exc:  # 判定本身抛错也算不达期望，指标里记失败
        failures.append(f"evaluate 抛错: {type(exc).__name__}: {exc}")
    return failures, details


class GoldenSetTests(unittest.TestCase):
    """每条黄金用例一个测试方法；xfail 用例以 expectedFailure 运行。"""


def _make_test(case):
    def test(self):
        failures, _ = evaluate_case(case)
        self.assertEqual(failures, [], f"{case['id']}（{case['boundary']} {case['title']}）")
    test.__doc__ = f"{case['boundary']} {case['title']}" + (
        f"；expectedFailure: {case['xfail']}" if case["xfail"] else "")
    return unittest.expectedFailure(test) if case["xfail"] else test


for _c in CASES:
    setattr(GoldenSetTests, f"test_{_c['id']}", _make_test(_c))


class SummaryRuleTests(unittest.TestCase):
    """3.4 摘要规则：必看=原文（汇总超长折叠）；非必看关键词摘要的
    非保真部分 ≤原文60% 且 ≤48 字，保真白名单不计配额；极短原文原样。"""

    def _events(self):
        samples = [
            "明天交高数作业，别忘了",
            "请全体同学于12月30日18:00前提交高数作业，逾期系统关闭，不再补交。",
            "学术讲座将于12月30日19:00在报告厅举办，主题为人工智能前沿，欢迎感兴趣的同学参加，可加第二课堂学分。",
            "【限时秒杀】考研英语全程班直降2000元！名额有限，先到先得，扫码立即抢购，错过再等一年！！！",
            "现将本学期奖学金拟获奖名单予以公示，公示期为12月28日至12月30日，如有异议请向学院办公室反映。",
        ]
        events = []
        for text in samples:
            event, _f, _p = r.analyse_message(M(text), USER,
                                              now=r.parse_ts("2026-12-28T12:00:00+08:00"))
            self.assertIsNotNone(event, text)
            events.append((text, event))
        return events

    def test_must_shows_original_verbatim(self):
        for text, event in self._events():
            if r.bucket_of(event) == "must":
                self.assertEqual(r.display_summary(event), text)

    def _non_fidelity_len(self, event, summary, original):
        rest = summary
        for fact in r._fidelity_bits(event, original):
            rest = rest.replace(fact, "", 1)
        return len(rest.replace(" · ", "").strip(" ·"))

    def test_non_must_keyword_summary_shorter_than_original(self):
        for text, event in self._events():
            if r.bucket_of(event) != "must":
                summary = r.display_summary(event)
                self.assertLessEqual(
                    self._non_fidelity_len(event, summary, text),
                    int(len(text) * 0.6), summary)
                self.assertLessEqual(
                    self._non_fidelity_len(event, summary, text), 48, summary)
                self.assertNotIn("发了：", summary)

    def test_golden_events_obey_summary_rule(self):
        now = r.parse_ts("2026-12-28T12:00:00+08:00")
        for case in CASES:
            if case["kind"] not in ("batch", "single") or not case["messages"]:
                continue
            events, _ = r.analyse(case["messages"], USER,
                                  now=r.parse_ts(case["now"]))
            for event in events:
                original = r._original_text(event)
                summary = r.display_summary(event, now)
                if r.bucket_of(event) == "must":
                    self.assertEqual(summary, original, case["id"])
                elif len(original) > 12:
                    rest = self._non_fidelity_len(event, summary, original)
                    self.assertLessEqual(rest, int(len(original) * 0.6),
                                         f"{case['id']}: {summary!r} vs {original!r}")
                    self.assertLessEqual(rest, 48, case["id"])
                else:
                    self.assertEqual(summary, original, case["id"])

    def test_fidelity_whitelist_in_keyword_summary(self):
        """H1/H2/H3/H9：即使降为非必看，保真事实也不被长度配额砍掉。"""
        now = r.parse_ts("2026-12-28T12:00:00+08:00")
        checks = [
            ("快递到驿站，取件码3-2-4815，今晚21:00前领取逾期退回",
             ["取件码3-2-4815", "12-28截止"], []),
            ("退款1299元原路返回3工作日到账；另有129.90元待支付",
             ["退款1299元", "129.90元待支付"], []),
            ("评审由A楼301改B楼502，时间不变，勿再去A楼",
             ["B楼502", "勿去A楼301"], ["由A楼301改"]),
            ("培训不需要考试，仅需线上签到，未签到视为缺勤",
             ["不需要考试", "未签到视为缺勤"], []),
        ]
        for text, contains, not_contains in checks:
            event, _f, _p = r.analyse_message(M(text), USER, now=now)
            self.assertIsNotNone(event, text)
            event.action_class = "info"
            event.relevance = "related"
            event.needs_review = False
            summary = r.display_summary(event, now)
            for needle in contains:
                self.assertIn(needle, summary, text)
            for needle in not_contains:
                self.assertNotIn(needle, summary, text)


class GoldenSetMetaTests(unittest.TestCase):
    def test_ids_unique_and_xfail_cites_reason(self):
        ids = [c["id"] for c in CASES]
        self.assertEqual(len(ids), len(set(ids)))
        for case in CASES:
            if case["xfail"]:
                self.assertRegex(case["xfail"], r"P0-\d|P1-\d|B\d+")

    def test_all_24_boundaries_covered(self):
        covered = set()
        for case in CASES:
            for token in case["boundary"].replace("/", " ").split():
                if token.startswith("B") and token[1:].isdigit():
                    covered.add(int(token[1:]))
        self.assertEqual(covered, set(range(1, 25)),
                         f"未覆盖边界: {sorted(set(range(1, 25)) - covered)}")

    def test_no_real_identifiers(self):
        # 合成纪律：不得出现既有测试工厂里的真实群名/人名/群号形态。
        blob = json.dumps(CASES, ensure_ascii=False, default=str)
        for banned in ("工商242", "殷梓瑜", "387277659", "599288673"):
            self.assertNotIn(banned, blob)


if __name__ == "__main__":
    unittest.main()
