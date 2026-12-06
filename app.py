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
    return database().execute(
        "SELECT id, nickname FROM voters WHERE id = ?", (session.get("voter_id"),)
    ).fetchone()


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
        "default-src 'none'; style-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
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


@app.post("/nickname")
def save_nickname():
    poll_id = request.form.get("poll_id", type=int)
    destination = url_for("index", poll_id=poll_id) if poll_id else url_for("index")
    if current_voter():
        return redirect(destination, code=303)

    nickname = request.form.get("nickname", "").strip()
    key = unicodedata.normalize("NFKC", nickname).casefold()
    if not nickname or len(nickname) > 32 or any(not char.isprintable() for char in nickname):
        flash("请输入 1–32 个可显示字符作为昵称。", "error")
        return redirect(destination, code=303)

    voter_id = secrets.token_urlsafe(24)
    db = database()
    with db:
        result = db.execute(
            "INSERT INTO voters VALUES (?, ?, ?) ON CONFLICT(nickname_key) DO NOTHING",
            (voter_id, nickname, key),
        )
    if not result.rowcount:
        flash("这个昵称已被使用，请换一个。", "error")
        return redirect(destination, code=303)

    session.permanent = True
    session["voter_id"] = voter_id
    flash("昵称已保存。")
    return redirect(destination, code=303)


@app.post("/polls/<int:poll_id>/vote")
def vote(poll_id):
    destination = url_for("index", poll_id=poll_id)
    voter = current_voter()
    if not voter:
        flash("请先填写昵称。", "error")
        return redirect(destination, code=303)

    try:
        choices = {int(value) for value in request.form.getlist("option")}
    except ValueError:
        abort(400, "选项无效，请刷新后重试。")
    if request.form.get("action") == "withdraw":
        choices.clear()

    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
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
