import hmac
import os
import secrets
import sqlite3
import time
import unicodedata
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    SESSION_COOKIE_NAME="vote_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=365),
    MAX_CONTENT_LENGTH=32 * 1024,
)
ADMIN_USERNAME = os.environ["ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DATABASE = Path(os.environ.get("VOTE_DATABASE", "/data/vote.sqlite3"))

if not ADMIN_USERNAME or not ADMIN_PASSWORD or not app.secret_key:
    raise RuntimeError("ADMIN_USERNAME, ADMIN_PASSWORD and SECRET_KEY must be set")


def connect():
    db = sqlite3.connect(DATABASE, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


with closing(connect()) as initial_db:
    initial_db.execute("PRAGMA journal_mode = WAL")
    initial_db.executescript(Path(__file__).with_name("schema.sql").read_text())
    with initial_db:
        initial_db.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in initial_db.execute("PRAGMA table_info(voters)")}
        if "password_hash" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN password_hash TEXT")
        if "auth_version" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0")


def database():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_database(_exception):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def secure_equals(left, right):
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def is_admin():
    return session.get("admin_until", 0) > time.time()


def current_voter():
    voter_id = session.get("voter_id")
    if not voter_id:
        return None
    voter = database().execute(
        "SELECT id, nickname, auth_version, password_hash IS NOT NULL AS registered FROM voters WHERE id = ?",
        (voter_id,),
    ).fetchone()
    if voter and voter["registered"]:
        # Cookies issued before session versions used a boolean to record a password login.
        previous_version = 0 if session.get("voter_authenticated") else None
        if session.get("voter_auth_version", previous_version) != voter["auth_version"]:
            return None
    return voter


@app.before_request
def validate_post():
    if request.method == "POST":
        expected = session.get("csrf")
        if not expected or not secure_equals(request.form.get("csrf", ""), expected):
            abort(400, "页面已过期，请刷新后重试。")


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    if request.endpoint == "admin_reset_password":
        response.headers["Content-Security-Policy"] += "; script-src 'self'"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def template_helpers():
    return {"csrf_token": csrf_token}


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def error_page(error):
    descriptions = {
        400: error.description,
        403: "请先登录管理员账户。",
        404: "这个页面或投票不存在。",
        413: "提交内容太长，请缩短后重试。",
    }
    return render_template("error.html", message=descriptions[error.code]), error.code


@app.get("/healthz")
def health():
    database().execute("SELECT id FROM polls LIMIT 1").fetchone()
    return "ok\n"


@app.get("/")
@app.get("/polls/<int:poll_id>")
def index(poll_id=None):
    db = database()
    voter = current_voter()
    polls = db.execute("SELECT * FROM polls ORDER BY is_open DESC, id DESC").fetchall()
    poll = next((item for item in polls if item["id"] == poll_id), None)
    if poll_id is None and polls:
        poll = polls[0]
    elif poll_id is not None and poll is None:
        abort(404)

    options = {}
    participants = set()
    voter_id = voter["id"] if voter else None
    if poll:
        for row in db.execute(
            """
            SELECT o.id, o.label, s.voter_id, v.nickname
            FROM options AS o
            LEFT JOIN selections AS s ON s.option_id = o.id
            LEFT JOIN voters AS v ON v.id = s.voter_id
            WHERE o.poll_id = ?
            ORDER BY o.id, s.id
            """,
            (poll["id"],),
        ):
            option = options.setdefault(row["id"], {
                "id": row["id"], "label": row["label"], "names": [], "selected": False,
            })
            if row["voter_id"] is not None:
                option["names"].append(row["nickname"])
                participants.add(row["voter_id"])
                if row["voter_id"] == voter_id:
                    option["selected"] = True

    return render_template(
        "index.html", polls=polls, poll=poll, options=list(options.values()),
        voter=voter, participants=len(participants),
    )


@app.route("/account/<action>", methods=["GET", "POST"])
def voter_account(action):
    if action not in ("login", "register", "set-password"):
        abort(404)

    poll_id = request.args.get("poll_id", type=int)
    destination = url_for("index", poll_id=poll_id) if poll_id is not None else url_for("index")
    voter = current_voter()
    if action == "set-password":
        if not voter or voter["registered"]:
            return redirect(destination, code=303)
    elif voter:
        return redirect(destination, code=303)

    nickname = request.form.get("nickname", "").strip()
    if request.method == "GET":
        return render_template(
            "account.html", action=action, voter=voter, poll_id=poll_id,
            destination=destination, nickname=nickname,
        )

    password = request.form.get("password", "")
    key = nickname_key(nickname)
    db = database()
    if action == "login":
        account = db.execute(
            "SELECT id, password_hash, auth_version FROM voters WHERE nickname_key = ?", (key,)
        ).fetchone()
        if account and account["password_hash"] and 8 <= len(password) <= 128 and check_password_hash(
            account["password_hash"], password
        ):
            return sign_in_voter(account["id"], account["auth_version"], destination)
        flash("昵称或密码不正确。", "error")
    elif not 8 <= len(password) <= 128:
        flash("密码需要填写 8–128 个字符。", "error")
    elif action == "set-password":
        password_hash = generate_password_hash(password)
        with db:
            result = db.execute(
                "UPDATE voters SET password_hash = ? WHERE id = ? AND password_hash IS NULL",
                (password_hash, voter["id"]),
            )
        if result.rowcount:
            return sign_in_voter(voter["id"], voter["auth_version"], destination)
        flash("此昵称已设置密码，请登录。", "error")
        return redirect(url_for("voter_account", action="login", poll_id=poll_id), code=303)
    elif not valid_nickname(nickname):
        flash("请输入 1–32 个可显示字符作为昵称。", "error")
    else:
        voter_id = secrets.token_urlsafe(24)
        password_hash = generate_password_hash(password)
        with db:
            result = db.execute(
                """
                INSERT INTO voters (id, nickname, nickname_key, password_hash) VALUES (?, ?, ?, ?)
                ON CONFLICT(nickname_key) DO NOTHING
                """,
                (voter_id, nickname, key, password_hash),
            )
        if result.rowcount:
            return sign_in_voter(voter_id, 0, destination)
        flash("此昵称已被使用。已有账户请登录，旧昵称请在原浏览器设置密码。", "error")

    return render_template(
        "account.html", action=action, voter=voter, poll_id=poll_id,
        destination=destination, nickname=nickname,
    ), 422


def nickname_key(nickname):
    return unicodedata.normalize("NFKC", nickname).casefold()


def valid_nickname(nickname):
    return 1 <= len(nickname) <= 32 and nickname.isprintable()


def sign_in_voter(voter_id, auth_version, destination):
    session.permanent = True
    session["voter_id"] = voter_id
    session.pop("voter_authenticated", None)
    session["voter_auth_version"] = auth_version
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(destination, code=303)


@app.post("/account/logout")
def voter_logout():
    voter = current_voter()
    if voter and voter["registered"]:
        session.pop("voter_id", None)
        session.pop("voter_authenticated", None)
        session.pop("voter_auth_version", None)
        session["csrf"] = secrets.token_urlsafe(32)
    poll_id = request.form.get("poll_id", type=int)
    return redirect(url_for("index", poll_id=poll_id), code=303)


@app.route("/account/nickname", methods=["GET", "POST"])
def change_nickname():
    poll_id = request.args.get("poll_id", type=int)
    destination = url_for("index", poll_id=poll_id)
    login = url_for("voter_account", action="login", poll_id=poll_id)
    if request.method == "GET":
        voter = current_voter()
        if not voter or not voter["registered"]:
            return redirect(login, code=303)
        return render_template("nickname.html", nickname=voter["nickname"], destination=destination)

    nickname = request.form.get("nickname", "").strip()
    db = database()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            voter = current_voter()
            if not voter or not voter["registered"]:
                return redirect(login, code=303)
            if valid_nickname(nickname):
                db.execute(
                    "UPDATE voters SET nickname = ?, nickname_key = ? WHERE id = ?",
                    (nickname, nickname_key(nickname), voter["id"]),
                )
                flash("昵称已更新。")
                return redirect(destination, code=303)
    except sqlite3.IntegrityError:
        flash("此昵称已被使用，请换一个。", "error")
    else:
        flash("请输入 1–32 个可显示字符作为昵称。", "error")
    return render_template("nickname.html", nickname=nickname, destination=destination), 422


@app.post("/polls/<int:poll_id>/vote")
def vote(poll_id):
    destination = url_for("index", poll_id=poll_id)
    try:
        choices = {int(value) for value in request.form.getlist("option")}
    except ValueError:
        abort(400, "选项无效，请刷新后重试。")
    if request.form.get("action") == "withdraw":
        choices.clear()

    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        voter = current_voter()
        if not voter or not voter["registered"]:
            flash("请先登录。" if not voter else "请先为旧昵称设置密码。", "error")
            return redirect(destination, code=303)

        poll = db.execute("SELECT * FROM polls WHERE id = ?", (poll_id,)).fetchone()
        if not poll:
            abort(404)
        if not poll["is_open"]:
            flash("这项投票已结束。", "error")
            return redirect(destination, code=303)
        allowed = {
            row["id"] for row in db.execute("SELECT id FROM options WHERE poll_id = ?", (poll_id,))
        }
        if not choices <= allowed or (poll["mode"] == "single" and len(choices) > 1):
            abort(400, "选项无效，请刷新后重试。")

        previous = {
            row["option_id"] for row in db.execute(
                """
                SELECT s.option_id FROM selections AS s
                JOIN options AS o ON o.id = s.option_id
                WHERE o.poll_id = ? AND s.voter_id = ?
                """,
                (poll_id, voter["id"]),
            )
        }
        # Keep existing rows so unchanged options retain their original order.
        db.executemany(
            "DELETE FROM selections WHERE option_id = ? AND voter_id = ?",
            ((option_id, voter["id"]) for option_id in previous - choices),
        )
        db.executemany(
            "INSERT INTO selections (option_id, voter_id) VALUES (?, ?)",
            ((option_id, voter["id"]) for option_id in sorted(choices - previous)),
        )
    flash("投票已保存。" if choices else "选票已撤回。")
    return redirect(destination, code=303)


@app.get("/admin")
def admin():
    if not is_admin():
        return render_template("login.html")
    polls = database().execute(
        """
        SELECT p.*, COUNT(DISTINCT s.voter_id) AS participants
        FROM polls AS p
        LEFT JOIN options AS o ON o.poll_id = p.id
        LEFT JOIN selections AS s ON s.option_id = o.id
        GROUP BY p.id ORDER BY p.is_open DESC, p.id DESC
        """
    ).fetchall()
    return render_template("admin.html", polls=polls)


@app.post("/admin/login")
def admin_login():
    username_matches = secure_equals(request.form.get("username", ""), ADMIN_USERNAME)
    password_matches = secure_equals(request.form.get("password", ""), ADMIN_PASSWORD)
    if not (username_matches and password_matches):
        flash("管理员账户或密码不正确。", "error")
        return redirect(url_for("admin"), code=303)
    session["admin_until"] = int(time.time()) + 8 * 60 * 60
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(url_for("admin"), code=303)


@app.post("/admin/logout")
def admin_logout():
    session.pop("admin_until", None)
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(url_for("index"), code=303)


@app.post("/admin/polls")
def create_poll():
    if not is_admin():
        abort(403)
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    mode = request.form.get("mode", "")
    options_text = request.form.get("options", "")
    options = [line.strip() for line in options_text.splitlines() if line.strip()]
    form = {"title": title, "description": description, "mode": mode, "options": options_text}
    if not title or len(title) > 100 or len(description) > 1200 or mode not in ("single", "multiple"):
        flash("请检查投票标题、说明和投票方式。", "error")
    elif not 2 <= len(options) <= 20 or any(len(option) > 100 for option in options):
        flash("请输入 2–20 个选项，每行一个，每个最多 100 字。", "error")
    elif len(set(options)) != len(options):
        flash("每个选项需要不同的名称。", "error")
    else:
        db = database()
        with db:
            poll_id = db.execute(
                "INSERT INTO polls (title, description, mode) VALUES (?, ?, ?)",
                (title, description, mode),
            ).lastrowid
            db.executemany(
                "INSERT INTO options (poll_id, label) VALUES (?, ?)",
                ((poll_id, option) for option in options),
            )
        flash("投票已发布。")
        return redirect(url_for("index", poll_id=poll_id), code=303)

    return render_template("admin.html", polls=None, form=form), 422


@app.post("/admin/polls/<int:poll_id>/status")
def change_status(poll_id):
    if not is_admin():
        abort(403)
    status = request.form.get("status")
    if status not in ("open", "closed"):
        abort(400, "投票状态无效。")
    db = database()
    with db:
        result = db.execute("UPDATE polls SET is_open = ? WHERE id = ?", (status == "open", poll_id))
        if not result.rowcount:
            abort(404)
    flash("投票已重新开放。" if status == "open" else "投票已结束。")
    return redirect(url_for("admin"), code=303)


@app.get("/admin/users")
def admin_users():
    if not is_admin():
        return redirect(url_for("admin"), code=303)
    voters = database().execute(
        """
        SELECT id, nickname, password_hash IS NOT NULL AS registered
        FROM voters ORDER BY nickname_key
        """
    ).fetchall()
    return render_template("admin_users.html", voters=voters)


@app.route("/admin/users/<voter_id>/reset-password", methods=["GET", "POST"])
def admin_reset_password(voter_id):
    if not is_admin():
        abort(403)
    db = database()
    new_password = None
    if request.method == "GET":
        voter = db.execute(
            "SELECT nickname, auth_version FROM voters WHERE id = ?", (voter_id,)
        ).fetchone()
        if not voter:
            abort(404)
    else:
        expected_version = request.form.get("auth_version", type=int)
        new_password = secrets.token_urlsafe(18)
        password_hash = generate_password_hash(new_password)
        with db:
            voter = db.execute(
                """
                UPDATE voters SET password_hash = ?, auth_version = auth_version + 1
                WHERE id = ? AND auth_version = ?
                RETURNING nickname
                """,
                (password_hash, voter_id, expected_version),
            ).fetchone()
        if not voter:
            flash("此次重置未生效，请从用户列表重新操作。", "error")
            return redirect(url_for("admin_users"), code=303)
    return render_template("admin_reset_password.html", voter=voter, new_password=new_password)
