# v0.8.6 Held-out 盲测预注册与哈希封存清单

- **冻结时间**: `2026-12-11T10:08:13+0800`
- **插件版本**: `dsh-orchestrator 0.8.6 (deeeb1e)`
- **规则声明**: 协议冻结后，开封运行期间不改题、不改门控、不改截点、不按模型表现换路由。

## 一、实验面板与资源截点

1. **主实验 G2 (`Sol + Luna`, 5 臂配对)**: `config/campaigns/g2-gpt62sol-gpt6luna-5arm.json`
   - 臂列表: `A, B, C, D1, D2` × 6 题 × 3 轮 = **90 格**（`D1/D2` 按逻辑重复 `pairId` 共享 Stage 1 快照与公开门控，实付账本去重）
   - 一阶段停止阈值（先到先停）: **`10 分钟 / $1.0`**；整条策略停止阈值: **`25 分钟 / $4.0`**；整场实付停止阈值: **`$120.0`**
2. **次实验 G4 (`Sol + qwen-token-plan-cn/deepseek-v4.1-flash-1017`, 3 臂)**: `config/campaigns/g4-gpt62sol-dsv41flash-qwenplan-d2.json`
   - 臂列表: `B, C, D2`（非配对单跑 D2）× 6 题 × 3 轮 = **54 格**
   - 一阶段停止阈值（先到先停）: **`14 分钟 / $1.0`**；整条策略停止阈值: **`25 分钟 / $4.0`**；整场实付停止阈值: **`$120.0`**

> **预算口径勘误（首个付费格前归档）**：本实验无上游请求前硬限额（pre-request hard cap），`$1.0`、`$4.0` 与 `$120.0` 均为 runner 侧**事后计量停止阈值（post-step stop threshold）**——`meter` 每 2 秒及每轮前/后核对累计费用，触线即停并在开格前将剩余预算传给下一格（实付剩余 `≤ $0.05` 时停场）；但跨过阈值的最后一笔在途请求仍可能产生少量超支（单独记入 `overspendUsd` 并计入实付账本）。运行中不加预算、不调参，若整场触线则按实际完成格数封账。

## 二、配置文件与定价哈希

| 文件 | SHA-256 |
|---|---|
| `config/pricing.json` | `f64d3691aed3cd9468649e74bdb62ad9240c76a172a9cb57ffc1bb63a27e628b` |
| `config/suite.json` | `dcc6dda537aa3e479e39df983ed5f0969b8f4b717db0a31149153c3b981da8ea` |
| `config/campaigns/g2-gpt62sol-gpt6luna-5arm.json` | `6186dabe0a06c2c646217e3f45b31d77a54255591b610af5be29a3f178e06556` |
| `config/campaigns/g4-gpt62sol-dsv41flash-qwenplan-d2.json` | `7b14d5d6448122bf8c71279c8c9e62a0ee9e5db571b25d053b01a36395fec6c0` |
- 合并后 `suiteConfigSha256` (`config/campaigns/g2-gpt62sol-gpt6luna-5arm.json`): `15b89c36fed7080cf16fd3cd390d32aaf23519d6fd2a2568f00f319a834298c5`
- 合并后 `suiteConfigSha256` (`config/campaigns/g4-gpt62sol-dsv41flash-qwenplan-d2.json`): `ef41ddc3d107932522af7fbef36be0c7c18b9e923fbec1766d60c1df1802fbc2`

## 三、6 道 Held-out 题包与 SHA-256 封存

| ID | 仓库 / License | 快照 Commit | `task.json` SHA-256 | `prompt.md` SHA-256 | `hidden` SHA-256 | `reference` SHA-256 | `calibration.json` SHA-256 |
|---|---|---|---|---|---|---|---|
| `H01-blinker-has-signal` | `blinker` (MIT) | `c3364059663d` | `7b352523bb7c0d6a` | `ff9fb5eac76d7f00` | `c76bd3ea426983d6` | `508117be6f0e5525` | `f089a40ab741b355` |
| `H02-clsx-join-strings` | `clsx` (MIT) | `925494cf31bc` | `c2fd648d3c9f7ef2` | `63b5ebb17d815926` | `350403868f697561` | `b0260c2e8784eda9` | `b54f9ab8812066ec` |
| `H03-supports-color-env-option` | `supports-color` (MIT) | `4963567f020d` | `b97275158578f958` | `f087c96006515374` | `66674cba6b0a78de` | `da2357945e9c4acd` | `9c279e5c79c31ced` |
| `H04-blinker-muted-all` | `blinker` (MIT) | `c3364059663d` | `0a17834998f0f490` | `4cf64745dab327da` | `4f8efb6709262422` | `03b4856aff44a58e` | `9be1804027ef164b` |
| `H05-clsx-lite-join-classes` | `clsx` (MIT) | `925494cf31bc` | `99f4c31c20e11ba5` | `2cfb42b0be57d03d` | `46a348bc9fd5d473` | `c88daa3015f6f758` | `e65dcba9dd16edae` |
| `H06-supports-color-max-level` | `supports-color` (MIT) | `4963567f020d` | `160f4863380e39b2` | `8d24392044292506` | `964e30cde23a05b2` | `a42aa6f7a11dc260` | `6dc8918819f3fe31` |

## 四、扩大试验判定门槛（预注册）

- 指标主表按组、逐题给出通过数、有效 `$/pass`、**全尝试（含失败/框架重试）`$/pass`**、端到端 `P50 / P90` 耗时与既有测试回归数；
- `D1/D2` 另报：真实升级率、升级救回数、`publicGateFalsePass`（门控放行但终评失败数）、升级改坏数；
- 扩大试验门槛（非统计证明）：候选策略在同组对照上通过数不降、全成本 `/ pass` 至少降 `15%`、P90 耗时涨幅不超过 `20%`、且无新增严重回归。
