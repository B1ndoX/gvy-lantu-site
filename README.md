# 星远蓝图查询站

Star Citizen 蓝图、制作材料与品质、任务来源及奖励、拆解、矿物分布与信号的静态查询站。前端为原生 HTML/CSS/JavaScript，无运行时 npm 依赖，不依赖访客登录、数据库或实时抓取服务。

## 唯一项目身份

| 项目 | 位置/职责 |
| --- | --- |
| 正式目录 | `本仓库根目录` |
| 仓库/分支 | `B1ndoX/gvy-lantu-site`，正式分支 `main` |
| 正式入口 | https://lantu.gvyvoyagers.vip/ |
| 托管 | Tencent Cloud EdgeOne Pages / Makers |
| 唯一输出 | `dist/`，由仓库 `npm run build` 生成 |
| 环境配置 | 与官网/维科洛统一准确Node24.18.0；`.node-version`为权威，`.nvmrc`、engines、EdgeOne及Actions共同校验；Python仍3.12 |

舰队 Logo/页脚正式品牌为“星远”，英文 GVY / GALACTIC VOYAGERS 保留。站内“星远舰队”指向 https://www.gvyvoyagers.vip/ ，“维科洛查询”指向 https://wikelo.gvyvoyagers.vip/ 。这些是跨站链接，不授权修改目标项目。游戏中 `Starfarer` 的官方译名“星际远航者”不是舰队旧品牌，不能全局替换。

## 文档导航

每类正文只维护一处，其余文件引用，不再并列维护多个当前交接。

| 要查什么 | 正文负责人 |
| --- | --- |
| 硬规则、权限、接手与任务收尾 | [AGENTS.md](AGENTS.md) |
| 模块、数据源、模型和长期产品/UI契约 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 本地验证、刷新、备份、发布、线上检查和回滚 | [OPERATIONS.md](OPERATIONS.md) |
| 当前本地/发布证据、工作与待办、未核实范围 | [上下文.md](上下文.md) |
| 开发发布节点、已完成工作、撤回方案及原始历史入口 | [CHANGELOG.md](CHANGELOG.md) |
| 原有视觉验收记录的定位入口 | [design-qa.md](design-qa.md) |

外部 `蓝图网相关.md` 只做本机项目定位与阅读入口。整理前原文、备份、差异和校验仅在原工作区归档，不在外部入口再复制正文。

## 目录职责

| 路径 | 内容 |
| --- | --- |
| `index.html`、`assets/` | 正式页面、交互、样式、图片与静态图标许可 |
| `data/blueprint-index.json` | 公开蓝图、属性、任务/奖池、拆解快照 |
| `data/mineral-locations.json` | 公开矿物分布和地点信号快照 |
| `data/official-localization/`、其他 data 缓存 | 构建输入/中文回退，不直接作为站点文件发布 |
| `scripts/`、`tests/` | 数据适配、刷新、构建、健康检查和验证 |
| `.github/workflows/`、`.github/refresh-heartbeat.json` | 自动刷新及维护心跳 |
| `edgeone.json`、`package.json` | 本项目构建/输出/缓存配置与命令 |
| `dist/` | 生成的唯一运行包，Git 忽略；不要手工修改或发布项目根目录 |

## 开始使用

先按 AGENTS 阅读，再查上下文和实际 `git status`。本地预览、验证、刷新与发布命令统一在 [OPERATIONS.md](OPERATIONS.md)，不要因旧日志提到某端口就假定服务仍在，也不要为读文档自动重建或启动服务。
