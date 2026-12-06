# 一起投票

使用浏览器参与单选或多选投票。管理员可发布、结束和重新开放投票。首页显示最近发布的进行中投票，可在「全部投票」中切换或查看已结束的投票。

## Docker Compose 部署

首次部署时执行以下命令，再为 `.env` 中的 `ADMIN_PASSWORD` 和 `SECRET_KEY` 分别填入独立的随机值。若部署用户不是 UID/GID 1000，将 `VOTE_UID` 和 `VOTE_GID` 改成运行命令的用户 ID 和组 ID。

```sh
install -d -m 700 data
install -m 600 .env.example .env
```

```sh
docker compose up -d --build --wait
```

访问 `http://localhost:56789/`，或从其他设备访问 `http://服务器地址:56789/`。默认绑定 IPv4 的所有接口，连接范围取决于主机和上游网络的访问规则。可通过 `VOTE_BIND` 指定监听地址。此项目提供直接 HTTP 访问。

管理员入口位于页面右上角。账户与密码由 Compose 通过 `ADMIN_USERNAME` 和 `ADMIN_PASSWORD` 注入。SQLite 存放于 `./data/vote.sqlite3`，重建容器时保留。保留同一 `SECRET_KEY` 可维持已有浏览器会话，轮换会让已有会话失效。数据目录和 `.env` 均排除在 Git 和镜像构建上下文之外。

## 投票规则

- 昵称保存在当前浏览器的会话 Cookie 所对应的投票身份中，填一次即可参与所有投票。昵称全站唯一，同一浏览器须保留 Cookie 才能继续修改自己的选票。
- 每个选项下按投票先后公开显示昵称。多选改票时，保留选项维持原位，新选或重新勾选的选项排到队尾，取消勾选会移除该选项下的昵称。
