# 一起投票

[项目官网与使用说明](https://ntlx.github.io/vote/)

使用浏览器参与单选或多选投票。管理员可发布、结束和重新开放投票。首页显示最近发布的进行中投票，可在「全部投票」中切换或查看已结束的投票。页头可一键切换简体中文和英文，当前表单内容会保留。

## Docker Compose 部署

首次部署时，从示例创建本地 `compose.yaml` 和 `.env`，再为 `.env` 中的 `ADMIN_PASSWORD` 和 `SECRET_KEY` 分别填入独立的随机值。若部署用户不是 UID/GID 1000，将 `VOTE_UID` 和 `VOTE_GID` 改成运行命令的用户 ID 和组 ID。

```sh
install -d -m 700 data
install -m 600 compose.example.yaml compose.yaml
install -m 600 .env.example .env
```

```sh
docker compose up -d --build --wait
```

访问 `http://localhost:56789/`，或从其他设备访问 `http://服务器地址:56789/`。默认绑定 IPv4 的所有接口，连接范围取决于主机和上游网络的访问规则。可通过 `VOTE_BIND` 指定监听地址。此项目提供直接 HTTP 访问。

管理员可从首页「登录」或页头右上角的齿轮图标进入管理后台，两处共用登录状态。页头的问号图标会打开官网与使用说明。账户与密码由 Compose 通过 `ADMIN_USERNAME` 和 `ADMIN_PASSWORD` 注入。SQLite 存放于 `./data/vote.sqlite3`，重建容器时保留。保留同一 `SECRET_KEY` 可维持已有浏览器会话，轮换会让已有会话失效。本地 `compose.yaml`、`.env` 和数据目录均排除在 Git 和镜像构建上下文之外。已有部署如果仍跟踪 `compose.yaml`，请在拉取此变更前备份本地配置，拉取后恢复到原路径。

容器内 Gunicorn 使用 `/tmp/vote-gunicorn.ctl` 作为管理套接字。可运行 `docker compose exec vote gunicornc -s /tmp/vote-gunicorn.ctl -c 'show workers'` 查看工作进程。

## 投票规则

- 注册时须填写昵称和密码。昵称全站唯一，注册、改名和管理员设置昵称都会查重，忽略大小写和全角差异。清除 Cookie 或更换设备后，重新登录即可修改尚未结束的投票。普通用户密码以哈希存入数据库。
- 升级时保留旧昵称和选票。已有昵称的用户应在原来使用且保留 Cookie 的浏览器里选择「设置密码」。设置后可在其他设备登录；旧 Cookie 已丢失时，无法仅凭公开昵称找回旧投票身份。
- 每个选项下按投票先后公开显示昵称。多选改票时，保留选项维持原位，新选或重新勾选的选项排到队尾，取消勾选会移除该选项下的昵称。

## 用户管理

用户登录后，可在「我的昵称」中修改昵称。修改后使用新昵称登录，既有选票的顺序保留，并显示新昵称。

管理员在「用户管理」中可查看用户并重置密码。系统生成随机密码，确认后仅在结果页显示，可点击「复制密码」。重置会使旧密码和该用户已有的登录会话失效。

## GitHub 镜像

推送到 `main` 后，GitHub Actions 会构建 `linux/amd64`（x86-64）和 `linux/arm64`（AArch64）镜像，并更新 `ghcr.io/ntlx/vote:latest`。Docker 会自动选择与主机匹配的架构。镜像的 `org.opencontainers.image.revision` 标签记录构建使用的 Git 提交。

```sh
docker pull ghcr.io/ntlx/vote:latest
```

可用 `docker buildx imagetools inspect ghcr.io/ntlx/vote:latest` 查看镜像包含的架构。

## 创建投票与 AA 计算

普通用户和管理员登录后都可以创建投票。管理员可以单独设置和修改公开昵称，设置后才能以管理员身份参与投票。创建人和管理员可以修改标题、说明、选项名称，以及新增选项。改名延用原选项 ID，原有投票与顺序保留。管理员可从投票详情或管理后台的「编辑投票」入口编辑，包括升级前创建的投票。可设置截止日期，按北京时间在所选日期结束后截止。结束后只能调整截止日期，投票和详情编辑均暂停。将截止日期延后或清除后可恢复投票；如果管理员曾手动结束，还需由管理员重新开放。访客可查看进行中与已结束的投票及结果。

AA 计算器对访客开放，金额、权重和结果只在当前页面内参与计算，不上传或保存。选择整场投票时，多选的参与者只算一次；也可只均摊到某个选项的参与者。总金额为非负整数。默认每人权重为 1，可统一设定默认权重并单独覆盖，支持两位小数。每人金额按权重占比计算后向上取整，可一键复制到剪贴板，每行格式为「昵称：金额」。
