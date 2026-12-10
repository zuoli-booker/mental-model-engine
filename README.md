# Mental Model Collaboration Engine

> 基于思维模型知识库的多 LLM 协作决策引擎

**简体中文** | **[English](README.en.md)**

A multi-agent LLM orchestration engine that routes user questions through a knowledge base of mental models, activates relevant frameworks via LLM scoring, runs parallel expert agents (each representing a mental model), and aggregates their proposals into a synthesized answer with cross-model references.

## 核心架构

```
用户问题
    │
    ▼
┌──────────┐    ┌──────────────┐    ┌───────────────┐    ┌──────────────┐
│  Router   │───▶│  Nominator   │───▶│   Experts     │───▶│  Aggregator  │
│ 元卡评分  │    │ 应用卡提名    │    │  并行多模型    │    │  汇编整合     │
│ (0-10分)  │    │ (LLM语义匹配) │    │  (peer_cards) │    │  去重+溯源    │
└──────────┘    └──────────────┘    └───────────────┘    └──────────────┘
                                          │
                                    ┌─────┴─────┐
                                    │  Baseline  │  (单模型对比)
                                    │  RAG 直答   │
                                    └───────────┘
```

**四阶段流水线**：

1. **Router（路由）**：LLM 对每张元框架卡评分（0-10），筛出与问题高度相关的思维模型
2. **Nominator（提名）**：LLM 从应用层卡片中语义提名补充模型，扩展视角覆盖
3. **Experts（专家并行）**：每张激活卡分配一个 LLM 专家，prompt 中注入其他激活模型的摘要（peer_cards 机制），触发跨模型协作
4. **Aggregator（汇编）**：将所有专家提案去重、整合、标注来源，输出结构化方案

## 特性

- **双层知识库路由**：元框架卡（Meta Cards）+ 应用层卡（App Cards），分层激活
- **peer_cards 跨模型协作**：每个专家 prompt 中注入其他模型的一句话摘要，利用 LLM 协作性效应
- **多 provider 异构模型轮询**：支持 5+ 种 LLM 模型并行，避免单模型盲区
- **provider max_tokens 自适应钳制**：根据 provider 能力自动调整，避免无效截断
- **截断恢复机制**：JSON 被截断时自动提取已完成对象 + JSON 补全兜底
- **前导语清洗**：两阶段正则 + 结构化标记兜底，消除 LLM 输出中的确认语
- **基线对比**：同一问题并行运行单模型 RAG 直答，便于横向比较
- **SSE 流式输出**：前端实时接收各阶段进度
- **Mock 模式**：无 API Key 时自动走确定性 mock，可验收全流程

## 快速开始

### 环境要求

- Python 3.10+（仅标准库，无需安装任何依赖）
- 一个 OpenAI 兼容的 LLM API（DeepSeek / SiliconFlow / OpenAI 等）

### 运行

```bash
# 1. 复制配置文件
cp config.example.json config.json

# 2. 编辑 config.json，填入你的 API Key
#    providers -> 你的provider -> api_key

# 3. 启动服务
python3 scripts/server.py 8850

# 4. 打开浏览器
open http://localhost:8850
```

或直接使用启动脚本：

```bash
bash run.sh 8850
```

### Mock 模式

不填 API Key 即自动进入 Mock 模式，所有阶段返回确定性 mock 数据，用于验收流程：

```bash
python3 scripts/server.py 8850
# 打开 http://localhost:8850，直接提问即可
```

## 配置说明

编辑 `config.json`：

```jsonc
{
  "providers": {
    "your-provider": {
      "base_url": "https://api.example.com/v1",  // OpenAI 兼容端点
      "api_key": "sk-...",                        // 留空则走 Mock
      "models": ["model-a", "model-b", "model-c"] // 可用模型列表
    }
  },
  "roles": {
    "router":     "your-provider/model-a",  // 路由评分模型
    "nominator":  "your-provider/model-a",  // 提名模型
    "expert":     "your-provider/model-a",  // 专家默认模型（会被 expertModels 轮询覆盖）
    "aggregator": "your-provider/model-b",  // 汇编模型
    "baseline":   "your-provider/model-a"   // 基线对比模型
  },
  "expertModels": [                         // 专家轮询模型池（多模型异构）
    "your-provider/model-a",
    "your-provider/model-b",
    "your-provider/model-c"
  ],
  "threshold": 6,                           // 元卡激活阈值（0-10）
  "maxActivated": 8,                        // 最大激活卡数（含元卡+应用卡）
  "maxAppCards": 5,                         // 最大提名应用卡数
  "maxExperts": 10,                         // 专家硬上限
  "providerMaxTokens": {                    // provider 级 max_tokens 钳制
    "your-provider/model-a": 4000,
    "your-provider/model-b": 2000
  }
}
```

## 知识库格式

知识库由两个 JSON 文件组成：

### `data/models.json`（紧凑版，用于路由评分）

```json
[
  {
    "id": "M001",
    "num": 1,
    "name": "系统 1 与系统 2（Dual-Process Model）",
    "source": "《思考，快与慢》",
    "weight": 5,
    "tags": ["认知偏误", "决策"],
    "oneliner": "大脑有两套思考系统...",
    "isMeta": true          // true=元框架卡，false=应用层卡
  }
]
```

### `data/models_full.json`（完整版，用于专家 prompt）

```json
{
  "M001": {
    "id": "M001",
    "name": "系统 1 与系统 2（Dual-Process Model）",
    "oneliner": "大脑有两套思考系统...",
    "framework": "核心框架内容...",
    "insights": "关键洞见...",
    "cases": "实战案例...",
    "checklist": "检查清单...",
    "relations": ["M031", "M007"],
    "relationsResolved": [
      {"id": "M031", "name": "偏差与噪声"}
    ]
  }
}
```

### 构建你自己的知识库

1. 按上述格式编写 Markdown 文件（每张卡一个 `.md` 文件）
2. 运行 `python3 scripts/extract_models.py` 自动解析为 JSON
3. 或直接编写 JSON 文件

仓库中附带的 `data/models.json` 和 `data/models_full.json` 是 **5 张示例卡片**，仅用于演示数据格式。你需要构建自己的知识库才能获得有意义的分析质量。

## 性能指标

基于三轮真实测试（职业转型 / 团队管理 / 投资决策）：

| 指标 | 数值 |
|------|------|
| Token 消耗 | 31K-47K / 次 |
| 响应时间 | 125-160 秒 |
| 专家数量 | 6-8（可控） |
| API 调用数 | 10-15 |
| 并发度 | 8 workers |

对比单模型 RAG 基线：

| 维度 | 协作引擎 | 基线 RAG |
|------|---------|---------|
| Token | ~35K | ~4K (10x) |
| 延迟 | ~140s | ~20s (7x) |
| 问题重构深度 | 显著 | 部分 |
| 跨模型整合 | 8+ 模型交叉 | 单视角 |
| 风险结构分析 | 量化（凸性/遍历性） | 概念引用 |

## 技术文档

- [架构设计](docs/architecture.md) — 四阶段流水线详解
- [优化报告](docs/optimization-report.md) — 6 项优化方案与测试数据

## 项目结构

```
├── scripts/
│   ├── orchestrate.py    # 核心编排引擎（四阶段流水线）
│   ├── llm_client.py     # 厂商无关 LLM 客户端
│   ├── server.py         # HTTP 服务 + SSE 流式
│   └── extract_models.py # Markdown → JSON 知识库解析
├── web/
│   ├── index.html        # 验收页面
│   ├── app.js            # 前端逻辑（配置/流式/渲染）
│   └── style.css         # Apple 风格 UI
├── data/
│   ├── models.json       # 紧凑知识库（示例 5 张卡）
│   └── models_full.json  # 完整知识库（示例 5 张卡）
├── config.example.json   # 配置模板
├── run.sh                # 启动脚本
└── test-questions.md     # 测试问题集
```

## 致谢

本项目的多模型协作架构受 [Mixture-of-Agents (MoA)](https://arxiv.org/abs/2406.04692) 论文启发。MoA 论文由 Together AI 团队发表于 ICLR 2025，提出了多 LLM 代理并行 + 聚合的分层架构。

本项目在 MoA 通用架构基础上增加了：
- 思维模型知识库的双层路由机制
- peer_cards 跨模型上下文注入
- provider 级 max_tokens 自适应钳制
- 截断恢复与前导语清洗

## License

[MIT](LICENSE)
