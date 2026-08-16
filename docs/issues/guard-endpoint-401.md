# ISSUE: Guard 端点密钥失效（GLM / KIMI 均 401）

- 状态：**待决**（不阻塞 Wave 0/1/2；Wave 3 的 T3.2 前需解决）
- 发现时间：2026-07-22，Step 0.d 端点验证阶段
- 发现者：编排者（Opus）

## 现象

初始化 Step 0.c/0.d LIVE 验证时：

- DeepSeek（Actor 主链路）：**通过**，`chat/completions` 正常返回。
- GLM（Guard，异厂商）：`/models` 与 `/chat/completions`（glm-4.6 / glm-4-plus / glm-4）均 **HTTP 401 Unauthorized**。
- KIMI（Guard 回退候选）：`/models` 与 `/chat/completions`（kimi-k2-0905-preview / moonshot-v1-8k / kimi-latest）均 **HTTP 401**。

base_url 格式正确（GLM `https://open.bigmodel.cn/api/paas/v4/`、KIMI `https://api.moonshot.cn/v1`），
判定为源 `.env` 中的 GLM/KIMI 密钥失效或过期，非 URL 或路径问题。密钥来自本机另一项目的环境配置，不在本仓库内。

## 影响

- Guard 是**异厂商软反馈**（架构 §5、§2.6），advisory、不参与评分裁决。
- 仅 Wave 3 的 **T3.2**（`adjudicate/guard.py` + 一次 [LIVE] GLM 调用）直接依赖它。
- 架构 §5 要求 Guard 与 Actor **异厂商**（避免同源相关性失效）。

## 可选方案（用户定夺）

- **A. 提供新的 GLM 或 KIMI 密钥**：保持异厂商要求，最干净。（推荐）
- **B. Guard 回退 DeepSeek 同厂商 + 披露表标注**：破坏异厂商要求，但执行计划 §4.3 有此预案；须写入 `docs/disclosure.md`。
- **C. Guard 全程 `guard_skipped`**：软反馈能力不演示；"反馈改变下一步"证据改由确定性诊断（pre_trend/placebo 等）驱动，版本链仍可成立。

## 决策记录

- 2026-07-23：用户提供新的 **KIMI** 密钥并指定 **kimi-k3** 模型。已写入 gitignored `.env`（KIMI_API_KEY），
  `/models` 与 `/chat/completions` 实测通过（kimi-k3 存在）。`configs/models.yaml` 的 guard 段改为
  provider=moonshot / model=kimi-k3 / KIMI_BASE_URL / KIMI_API_KEY。**异厂商要求（Actor=DeepSeek）恢复满足**，采用方案 A。
- 注意：kimi-k3 疑为推理模型（max_tokens=16 时返回空）。T3.2 Guard 调用须给足 max_tokens 并适配可能的推理响应格式。
- 状态：**已解决**。
