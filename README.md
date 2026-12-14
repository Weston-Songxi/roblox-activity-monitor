# Roblox 活跃度投研监控台 (RBLX Activity & Build Radar Monitor)

机构买方投研级 Roblox 生态高频跟踪看板，支持 **云端 24h 在线访客只读分享（GitHub Pages / Vercel + GitHub Actions 自动同步）** 与 **本地完整交互投研后台（FastAPI + SQLite）** 双模式运行。

## 核心追踪模块
1. **总览与活跃度**：全平台 30 分钟级实时 CCU、WoW 半小时对齐叠加、3 年全周期长趋势（RoTrends 日度 + SEC 财报隐含 ACU 双轨校准）、头部体验龙虎榜与质量四象限、异动自动归因流与催化日历。
2. **Roblox Build 雷达 (AI)**：基于全局自增 `universeId` 二分探测与 Multi-Agent 简介文本指纹识别，高频跟踪 **L1 每日新建游戏速率与 AI 占比 → L2 队列二次迭代与联机留存 → L3 官方四大榜单 30d/90d 新血渗透率**。
3. **RBLX 股价 & Bookings**：NYSE: RBLX 3 年股价与全平台并发双轴对照、13 季度 Bookings 与财报隐含 ACU 演变、华尔街一致预期与公司指引对照表。
4. **周一自动周报**：每周一自动汇总完整周度 CCU、头部体验归因、RBLX 估值预期对比与 Roblox Build 供给转化漏斗，生成结构化投研周报（支持在线阅读、一键复制与下载 `.md`）。

## 云端自动更新架构
- 静态只读站点位于 `docs/`（自动隐藏同步触发、预期编辑与日历增删入口）。
- `.github/workflows/auto_sync.yml` 每小时通过 GitHub Actions 自动采集最新全平台数据并更新 `docs/data/*.json` 快照，每周一自动生成新一期周报。
