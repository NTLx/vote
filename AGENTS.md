# AGENTS.md

本仓库包含一起投票应用（Flask、Jinja、SQLite / Turso（libSQL）和原生 JavaScript）和独立的 GitHub Pages 官网。

## 按任务查阅

- 改产品行为或核对验收标准，读 [项目需求与约束](项目需求与约束.md) 的相关章节。第 8 节记录需求演变，现行规则在正文。
- 改投票、账号或管理功能，从 [app.py](app.py)、[schema.sql](schema.sql) 和 [templates/](templates/) 入手。应用双语文案在 [translations.json](translations.json)，交互与样式在 [public/static/](public/static/)。
- 改 AA 计算，读需求第 5.1 节和 [AA 脚本](public/static/split.js)。改记分牌布局或交互，读需求第 5.2 节及 [记分牌模板](templates/scoreboard.html)、[样式](public/static/scoreboard.css) 和 [脚本](public/static/scoreboard.js)。
- 改官网内容或交互，编辑独立的 [docs/index.html](docs/index.html)。用户操作或提示变化时，同步 [中文 README](README.md)、[英文 README](README_EN.md) 和官网使用说明。
- 部署、排障或发布镜像，先读 [README](README.md) 的相应章节，再核对 [Dockerfile](Dockerfile)、[Compose 示例](compose.example.yaml) 、[镜像工作流](.github/workflows/docker-image.yml) 或 [Vercel 配置](vercel.json)；数据库接口见 [database.py](database.py)。

## 执行约束

- 保留数据库中的账号、投票和选票。涉及表结构时，同时更新新库定义和 `app.py` 的启动迁移，用旧库副本验证升级。
- 投票、编辑和批量操作的权限及截止状态由服务端校验。改名时保留原选项 ID，重复保存相同选项时保留投票顺序及活动时间。投票列表继续复用 `POLL_ACTIVITY_ORDER`。
- AA 金额、权重和结果，以及记分牌的比分、吹哨状态和局点分数均留在当前浏览器页面。新增界面文案时同步简体中文、英文和可访问提示，并核对大小屏及系统主题。
- 部署配置提交示例。实际 `compose.yaml`、`.env`、数据和备份留在本机。

## 验证与发布

- 完成前运行 `git diff --check`。应用改动用 `docker compose build` 验证构建。写入、删除、权限和迁移场景使用临时测试库，并核对最终记录。数据库与业务逻辑变更应通过 SQLite 和真实临时 libSQL 两个 CI job，严禁将测试指向正式 Turso 数据库。
- 改记分牌时，按需求第 9 节验证普通和全屏模式。布局变更核对横竖屏字形与按钮对齐。交互变更连测吹哨、点按加减分和滑动，确认每次操作都生效。
- 部署应用后检查 `docker compose ps` 和 `curl -fsS http://127.0.0.1:56789/healthz`，再验证受影响的页面或操作。
- 推送 `main` 会触发 GHCR 的 amd64/arm64 `latest` 构建，GitHub Pages 从 `main:/docs` 发布。交付涉及发布时，核对远端提交和对应的镜像或公开页面。
