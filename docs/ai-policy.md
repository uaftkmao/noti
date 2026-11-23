# AI 接入策略 v1（降本 + 提高判断质量）

> 代码：`noticehub/domain/ai_policy.py`
> 测试：`tests/test_ai_policy.py`
> 适用：`rules_v2` 事件审核，以及旧 `summarizer` 的 `llm_smart_routing` 开关。

## 0. 先说结论

旧接入方式的成本大头不是「模型贵」，而是**把整批消息原文塞进去、每条都问、没有缓存、没有校验**：

- 最多 50 条 × 每条 1200 字原文；
- 一个 prompt 可能几万字符；
- 每次窗口都重复问同样内容；
- 模型返回什么就合并什么，没有证据校验；
- 分类、摘要、时间修正混在一个调用里。

新策略做四件事：

1. **先规则后 AI**：只有规则层「可能判错」的事件才送模型。
2. **送事件卡片，不送原文**：每条最多 140 字证据 + 本地草稿字段。
3. **预算硬上限**：默认最多 12 条、1 次调用、6000 字符 prompt。
4. **逐字段校验 + 缓存**：伪造证据、编时间、乱改类别一律拒绝；相同卡片 72 小时内不重复问。

实测（1,123 条通知群样本 → 479 个事件）：

```text
规则层直接确定：350 个事件，不送 AI
需要 AI 复核：129 个事件
本次实际送：12 个（按价值排序）
调用次数：1
prompt：约 5,471 字符
估算输入：约 1,890 tokens
```

相比旧路径「每条都问 + 50 条一批」，单次成本大幅下降，且保住了最可能被规则误判的 12 条。

旧路径理论上限：50 条 × 1200 字原文 ≈ 60,000 字符；新路径本次 5,471 字符，约 **-91%**。

---

## 1. 路由：哪些事件值得问 AI

### 1.1 不送

| 条件 | 原因 |
|---|---|
| `E` 类：不相关 / 闲聊 / 已取消 | 问了也不会进汇报 |
| `C` 类：可选活动 | 规则层已经能判定自愿/招募 |
| `D` 类：纯知悉 | 没有行动，AI 改写没有收益 |
| 高置信 `A` 类：相关 + 强制 + 有明确截止 | 规则层已经足够确定 |
| 已取消 / 已确认不相关 | 不需要复核 |

### 1.2 送

| 条件 | 价值 |
|---|---|
| `B` 类且 `action_class=unknown` | 可能漏掉必须做的事 |
| `B` 类且 `relevance=unknown` 且行动为 mandatory/unknown | 可能把「只面向青委/体委」误判为本人相关 |
| `B` 类且截止时间无法落地 | 需要从原文再确认时间语义 |
| `B` 类且 `category=other` 且置信度 < 0.7 | 规则层没看懂内容 |
| `A` 类但截止时间无法落地 / 置信度 < 0.6 / 归到 other | 防止 A 类里的时间/对象错误 |

### 1.3 价值排序

同样 12 个名额，优先送「最可能改变最终分类」的事件：

```text
基础分：B=60，A=40
+20  relevance unknown
+15  action_class unknown
+15  deadline unresolved
+8   category other/attachment
+priority/20
```

这样不会让 20 条「A 类 other」把名额占满，而把真正模糊的 B 类挤掉。

---

## 2. 输入：事件卡片

不送整段原文，送压缩卡片：

```json
{
  "id": "EV_9f3c1a2b7d",
  "text": "请各体委通知到位：体测问题反馈于11月18日16:00前填写。",
  "draft": {
    "category": "material",
    "action": "通知本班同学填写体测反馈",
    "action_class": "mandatory",
    "relevance": "unknown",
    "deadline": "2026-11-18T16:00+08:00",
    "deadline_kind": "feedback",
    "audience": ["体委"],
    "confidence": 0.55
  },
  "hints": ["规则层标记待核验", "适用性未知"]
}
```

好处：

- 模型不需要重新读 1000 字长通知；
- 本地已经抽好的字段作为「草稿」，模型只做修正；
- `hints` 明确告诉模型哪里不确定，减少瞎猜。

---

## 3. 输出：只允许改四类字段

模型输出：

```json
{
  "items": [
    {
      "id": "EV_9f3c1a2b7d",
      "action": "通知本班同学填写体测反馈",
      "action_class": "mandatory",
      "relevance": "unknown",
      "deadline": "2026-11-18T16:00+08:00",
      "deadline_kind": "feedback",
      "audience": ["体委"],
      "confidence": 0.86,
      "evidence_span": "请各体委通知到位",
      "reason": "对象是体委，本人身份未知"
    }
  ]
}
```

允许改：

1. `action`：要做什么；
2. `action_class`：mandatory / optional / info / unknown；
3. `relevance`：related / unrelated / unknown；
4. `deadline` + `deadline_kind`；
5. `audience`（可选）；
6. `confidence` + `reason` + `evidence_span`。

不允许改：消息本体、event_id、来源、发送者、原始时间、状态。

---

## 4. 校验：模型说错就拒绝

### 4.1 证据校验

- `evidence_span` 必须是原文的连续片段（忽略空白）。
- 不在原文 → 整条拒绝。
- `deadline` 必须在 `evidence_span` 或原文里能找到日期/时刻，否则拒绝时间字段。

### 4.2 类别校验

- 改成 `optional`：原文必须出现「自愿/欢迎/招募/有意向/想参加/征稿/知识竞赛/可获得/即可」。
- 改成 `mandatory`：原文必须同时出现「请/务必/必须/须/需/要求/按时」和任务动词。
- 改成 `unrelated`：原文必须出现排除性对象（2025级/其他学院/研究生/专科生等），否则拒绝。

### 4.3 置信度

- 模型自报 `< 0.6` 的修改不采纳。
- 采纳后置信度封顶 `0.95`，不把模型自评当真实概率。
- 低置信修改保留本地判断，事件继续进 B 类。

---

## 5. 预算：硬上限

| 配置 | 默认 | 说明 |
|---|---:|---|
| `llm_ai_max_items` / `NOTICEHUB_LLM_AI_MAX_ITEMS` | 12 | 每次日报最多送 12 条 |
| `llm_ai_max_calls` / `NOTICEHUB_LLM_AI_MAX_CALLS` | 1 | 最多 1 次模型调用 |
| `llm_ai_prompt_chars` / `NOTICEHUB_LLM_AI_PROMPT_CHARS` | 6000 | prompt 字符上限 |
| `llm_ai_cache_hours` / `NOTICEHUB_LLM_AI_CACHE_HOURS` | 72 | 卡片缓存时长 |
| `max_tokens` | 1200 | 输出上限 |

超过预算的事件不丢，保留本地判断，继续进 B/C/D。

---

## 6. 缓存：相同卡片 72 小时内不重复问

缓存键：

```text
sha256(prompt_version + model + card_json)
```

缓存值：校验通过的补丁（只存干净字段）。

缓存文件：

```text
<data_dir>/ai_cache.sqlite3
```

效果：

- 同一通知每小时重复汇总，不会反复烧 token；
- 同一事件在 A/B 之间抖动时，复用上次结论；
- 模型/提示词版本变更后自动失效（key 里带版本）。

---

## 7. 模型分层

| 任务 | 模型 | 原因 |
|---|---|---|
| 事件歧义审核 | `llm_fast_model`（如 deepseek-flash / qwen-turbo / 本地小模型） | 字段少、输出短，快模型足够 |
| 最终摘要措辞 | `dashscope_model`（强模型） | 只处理 A/B/C 的最终文案，输入已经压缩 |
| 兜底 | 本地模板 | 模型失败/超预算/校验失败 |

配置：

```dotenv
NOTICEHUB_LLM_FAST_MODEL=deepseek-flash
NOTICEHUB_LLM_MODEL=deepseek-chat
NOTICEHUB_LLM_SMART_ROUTING=1
```

`llm_smart_routing` 打开后，旧 `summarizer` 也会走这套路由；关闭则保持旧行为，方便回滚。

---

## 8. 可观测指标

每次运行输出 `AiStats`：

```json
{
  "total": 479,
  "candidates": 129,
  "sent": 12,
  "cache_hits": 0,
  "batches": 1,
  "calls": 1,
  "skipped_confident": 350,
  "skipped_budget": 117,
  "applied": 10,
  "rejected": 2,
  "prompt_chars": 5471,
  "estimated_tokens": 1890,
  "model": "deepseek-flash",
  "error": ""
}
```

重点看：

- `candidates / total`：路由是否太松；
- `applied / sent`：模型输出可用率；
- `rejected`：校验是否过严或模型在编；
- `estimated_tokens`：单次成本；
- `cache_hits`：重复窗口是否复用。

---

## 9. 落地顺序

1. 先跑 `--ai-dry-run`，确认候选数、批次数、token 估算。
2. 打开 `NOTICEHUB_LLM_SMART_ROUTING=1`，观察一周 `AiStats`。
3. 如果 `applied/sent < 0.6`，先检查 prompt 和 evidence_span，不要放宽校验。
4. 如果 `candidates/total > 0.5`，收紧路由，不要先加预算。
5. 稳定后再把最终摘要也切到强模型，事件审核固定用快模型。

---

## 10. 已知边界

- 图片/文件内容未 OCR，卡片里只有文件名。
- 模型无法知道用户真实身份，`relevance=unknown` 仍应进 B 类。
- `evidence_span` 校验只能防「原文没有」，不能防「原文有但理解错」。
- 缓存不区分用户画像；画像变化后需要清缓存或改 key 加画像版本。
