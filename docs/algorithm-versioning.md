# 算法版本与升级空间

## 当前版本

```text
规则层：rules-v2.2
AI 接入：ai-policy-v1
摘要链路：summarizer.build_digest_v2（由 NOTICEHUB_RULES_V2=1 启用）
```

版本常量：

- `noticehub/domain/rules_v2.py` → `RULES_VERSION = "2.2"`
- `noticehub/domain/ai_policy.py` → `PROMPT_VERSION = "ai-policy-v1"`
- `Digest.algorithm` → `"rules-v2.2"`

## 开关

```dotenv
# 规则 v2 总开关；默认 0，保证旧行为可回滚
NOTICEHUB_RULES_V2=0

# 只把规则层拿不准的事件送 AI
NOTICEHUB_LLM_SMART_ROUTING=0
NOTICEHUB_LLM_FAST_MODEL=deepseek-flash
NOTICEHUB_LLM_AI_MAX_ITEMS=12
NOTICEHUB_LLM_AI_MAX_CALLS=1
NOTICEHUB_LLM_AI_PROMPT_CHARS=6000
NOTICEHUB_LLM_AI_CACHE_HOURS=72
```

## 可替换的层

每个阶段都是独立函数，升级时只替换一层，不用动其它层：

| 阶段 | 函数 | 升级方式 |
|---|---|---|
| 来源画像 | `build_source_profiles` / `classify_source` | 换群角色、通知密度、权威发送者算法 |
| 消息识别 | `message_features` | 换词表、阈值、模型判断 |
| 事件抽取 | `extract_event` | 换类别、对象、资格、时间抽取 |
| 相关性 | `relevance_of` / `final_class` | 换画像字段、三值逻辑 |
| 事件合并 | `aggregate` / `_same_event` | 换相似度、窗口、更新/取消规则 |
| 优先级 | `priority_of` | 换权重、时间压力、后果词 |
| 报告 | `render_report` / `render_push_text` | 换分节、一句话、朋友式提醒 |
| AI 审核 | `ai_policy.refine_events` / `refine_items` | 换 prompt、模型、预算、缓存 |

## 新增版本时的检查表

1. 加版本常量（例如 `RULES_VERSION = "2.3"`）。
2. 在 `docs/` 写变更说明：改了什么、为什么、影响的题号。
3. 更新 `tests/test_rules_v2.py` 和 `tests/test_summarizer_v2.py`。
4. 跑：

   ```powershell
   .\.venv\Scripts\python.exe -m unittest tests.test_rules_v2 tests.test_summarizer_v2 tests.test_summarizer tests.test_ai_policy
   .\.venv\Scripts\python.exe tools\score_preference_answers.py --questionnaire ... --answers ...
   ```

5. 用 dry-run 看 AI 预算：

   ```powershell
   .\.venv\Scripts\python.exe tools\rules_v2_report.py --input ... --ai-dry-run
   ```

6. 灰度：先 `NOTICEHUB_RULES_V2=0` → 1，观察一天；异常改回 0。

## 回滚

| 问题 | 动作 |
|---|---|
| v2 分类异常 | `NOTICEHUB_RULES_V2=0`，立即回旧链路 |
| AI 成本异常 | `NOTICEHUB_LLM_SMART_ROUTING=0` 或把 `LLM_AI_MAX_ITEMS=0` |
| 事件合并错误 | 只回滚 `aggregate` / `_same_event`，保留其它阶段 |
| 摘要模板不喜欢 | 只回滚 `render_push_text`，不动分类 |
| 时间抽取错误 | 只回滚 `extract_deadline` / `extract_event_start` |

## 下一版预留

1. **待办提醒策略**：`remind_at`、`remind_policy`、`remind_channels`。
2. **角色化摘要**：`summary_variants` 结构化字段，而不是当前报告层的临时拼接。
3. **朋友式提醒**：独立 `render_friendly_text`，与报告 Markdown 分离。
4. **机器人记忆**：用户偏好、人设、知识库、企业微信会话状态。
5. **AI 摘要**：只改措辞，保留原文；用用户问卷的 summary 做 few-shot。

## 已接入点

- `summarizer.build_digest`：`RULES_V2=1` 时转到 `build_digest_v2`。
- `schedule.tick`：v2 启用时不再跑旧 urgent 分析，统一走事件层，避免两套分类打架。
- `schedule.sync_tasks`：只有 `event_class in {A,B}` 建待办，C/D 不建。
