import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import unicodedata
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from database import connect as connect_database, remote_settings
from i18n import ENGLISH, language, template_language

app = Flask(__name__, static_folder="public/static", static_url_path="/static")
app.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    SESSION_COOKIE_NAME="vote_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.environ.get("VERCEL") == "1",
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=365),
    MAX_CONTENT_LENGTH=32 * 1024,
)
ADMIN_USERNAME = os.environ["ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]
DATABASE = Path(os.environ.get("VOTE_DATABASE", "/data/vote.sqlite3"))
PUBLIC_ORIGIN = os.environ.get("VOTE_PUBLIC_ORIGIN", "").rstrip("/")


def resolve_build_id():
    configured = (os.environ.get("VOTE_BUILD_ID") or os.environ.get("VERCEL_GIT_COMMIT_SHA") or "").strip()
    if configured:
        return configured

    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for relative in ("app.py", "database.py", "i18n.py", "translations.json", "templates", "public/static"):
        target = root / relative
        candidates = [target] if target.is_file() else sorted(
            path for path in target.rglob("*") if path.is_file()
        )
        for path in candidates:
            digest.update(path.relative_to(root).as_posix().encode("utf-8"))
            digest.update(b"\\0")
            digest.update(path.read_bytes())
            digest.update(b"\\0")
    return digest.hexdigest()[:16]


BUILD_ID = resolve_build_id()
POLL_TIMEZONE = ZoneInfo("Asia/Shanghai")
SQL_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
POLL_STATUS = """
    COALESCE(p.deadline < :today, 0) AS deadline_passed,
    p.is_open AND (p.deadline IS NULL OR p.deadline >= :today) AS accepting_votes
"""
POLL_ACTIVITY_ORDER = "accepting_votes DESC, CASE WHEN accepting_votes THEN p.last_activity_at END DESC, p.id DESC"
OPTION_ORDER = "CASE WHEN {alias}.id < 0 THEN 1 ELSE 0 END, CASE WHEN {alias}.id < 0 THEN -{alias}.id ELSE {alias}.id END"
POLL_SCOPES = {
    # Only the administrator could create polls without a recorded creator ID.
    "created": "(p.creator_id = :voter_id OR (:admin_active AND p.creator_id IS NULL))",
    "participated": """
        EXISTS (SELECT 1 FROM options AS o JOIN selections AS s ON s.option_id = o.id
                WHERE o.poll_id = p.id AND s.voter_id = :voter_id)
    """,
}
MANAGEMENT_ORDERS = {
    "activity": ("最近活跃优先", POLL_ACTIVITY_ORDER),
    "created-desc": ("创建时间从新到旧", "p.created_at DESC NULLS LAST, p.id DESC"),
    "created-asc": ("创建时间从旧到新", "p.created_at ASC NULLS LAST, p.id ASC"),
    "deadline-asc": ("截止日期从早到晚", "p.deadline ASC NULLS LAST, p.id DESC"),
    "deadline-desc": ("截止日期从晚到早", "p.deadline DESC NULLS LAST, p.id DESC"),
    "creator": ("按创建人昵称", "v.nickname_key ASC NULLS LAST, p.id DESC"),
}
MANAGEMENT_DATE_COLUMNS = {"created": "date(p.created_at, '+8 hours')", "deadline": "p.deadline"}

if not ADMIN_USERNAME or not ADMIN_PASSWORD or not app.secret_key:
    raise RuntimeError("ADMIN_USERNAME, ADMIN_PASSWORD and SECRET_KEY must be set")


def connect():
    return connect_database(DATABASE)


def ensure_option_status_columns(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(options)")}
    if "status_type" not in columns:
        db.execute(
            "ALTER TABLE options ADD COLUMN status_type TEXT NOT NULL DEFAULT '' "
            "CHECK (status_type IN ('', 'confirmed', 'cancelled', 'custom'))"
        )
    if "status_text" not in columns:
        db.execute("ALTER TABLE options ADD COLUMN status_text TEXT NOT NULL DEFAULT ''")

def next_option_id(db):
    # Legacy SQLite rowids are positive; allocate from a separate namespace so
    # a stale form can never target a newly created option after deletion.
    return db.execute(
        "UPDATE option_id_sequence SET last_id = last_id - 1 WHERE id = 1 RETURNING last_id"
    ).fetchone()["last_id"]


def ensure_activity_week_column(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(polls)")}
    if "activity_week_start" not in columns:
        db.execute("ALTER TABLE polls ADD COLUMN activity_week_start TEXT")


with closing(connect()) as initial_db:
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    remote = remote_settings() is not None
    if not remote:
        initial_db.execute("PRAGMA journal_mode = WAL")
        initial_db.executescript(schema)
    with initial_db:
        initial_db.execute("BEGIN IMMEDIATE")
        if remote:
            initial_db.executescript(schema)
        ensure_option_status_columns(initial_db)
        ensure_activity_week_column(initial_db)
        columns = {row["name"] for row in initial_db.execute("PRAGMA table_info(voters)")}
        if "password_hash" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN password_hash TEXT")
        if "auth_version" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0")
        if "registered_at" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN registered_at TEXT")
        if "last_login_at" not in columns:
            initial_db.execute("ALTER TABLE voters ADD COLUMN last_login_at TEXT")
        poll_columns = {row["name"] for row in initial_db.execute("PRAGMA table_info(polls)")}
        if "creator_id" not in poll_columns:
            initial_db.execute("ALTER TABLE polls ADD COLUMN creator_id TEXT REFERENCES voters(id)")
        if "deadline" not in poll_columns:
            initial_db.execute("ALTER TABLE polls ADD COLUMN deadline TEXT")
        if "created_at" not in poll_columns:
            initial_db.execute("ALTER TABLE polls ADD COLUMN created_at TEXT")
        if "last_activity_at" not in poll_columns:
            initial_db.execute("ALTER TABLE polls ADD COLUMN last_activity_at TEXT")
            initial_db.execute(
                """
                UPDATE polls AS p SET last_activity_at = (
                    SELECT MAX(s.selected_at)
                    FROM options AS o JOIN selections AS s ON s.option_id = o.id
                    WHERE o.poll_id = p.id
                )
                """
            )
        initial_db.execute("INSERT OR IGNORE INTO poll_sequence SELECT 1, COALESCE(MAX(id), 0) FROM polls")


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


def admin_voter():
    return database().execute(
        """
        SELECT v.id, v.nickname, 1 AS registered
        FROM admin_profile AS a JOIN voters AS v ON v.id = a.voter_id
        WHERE a.id = 1
        """
    ).fetchone()


def current_voter():
    if is_admin():
        return admin_voter()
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
    if request.method == "POST" and request.endpoint is not None:
        expected = session.get("csrf")
        if not expected or not secure_equals(request.form.get("csrf", ""), expected):
            abort(400, "页面已过期，请刷新后重试。")


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self'; style-src-elem 'self'; style-src-attr 'none'; "
        "font-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; "
        "frame-ancestors 'none'; script-src 'self'; worker-src 'self'; manifest-src 'self'; "
        "connect-src 'self'"
    )
    if request.endpoint in ("scoreboard", "offline_scoreboard"):
        response.headers["Content-Security-Policy"] += "; media-src 'self'"
    if request.endpoint in ("offline", "offline_scoreboard"):
        response.headers["X-Vote-Build-Id"] = BUILD_ID
    if request.endpoint == "service_worker":
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Content-Type"] = "application/javascript; charset=utf-8"
    if request.endpoint == "static" and request.path.endswith("/manifest.webmanifest"):
        response.headers["Content-Type"] = "application/manifest+json"
    if request.endpoint == "static" and request.path.startswith("/static/fonts/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        if request.path.endswith(".woff2"):
            response.headers["Content-Type"] = "font/woff2"
    elif request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def template_helpers():
    return {
        **template_language(), "csrf_token": csrf_token, "admin_active": is_admin(),
        "build_id": BUILD_ID,
    }


@app.template_filter()
def beijing_time(value):
    return datetime.fromisoformat(value).astimezone(POLL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(405)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(error):
    descriptions = {
        400: "请求无效，请检查输入后重试。",
        403: "你没有权限执行此操作。",
        404: "这个页面或投票不存在。",
        405: "此页面不支持该操作。",
        413: "提交内容太长，请缩短后重试。",
        500: "服务器暂时无法处理请求，请稍后重试。",
    }
    message = error.description if error.description in ENGLISH else descriptions[error.code]
    response = error.get_response()
    response.set_data(render_template("error.html", message=message))
    return response


@app.get("/healthz")
def health():
    database().execute("SELECT id FROM polls LIMIT 1").fetchone()
    return "ok\n"


@app.get("/sw.js")
def service_worker():
    return app.send_static_file("service-worker.js")


@app.get("/offline")
def offline():
    return render_template("offline.html", offline_mode=True)


@app.get("/offline/scoreboard")
def offline_scoreboard():
    return render_template("offline_scoreboard.html", offline_mode=True)


@app.get("/favicon.ico")
def favicon():
    return app.send_static_file("favicon.ico")


def poll_today():
    return datetime.now(POLL_TIMEZONE).date().isoformat()


def poll_week_start():
    today = datetime.now(POLL_TIMEZONE).date()
    return (today - timedelta(days=today.weekday())).isoformat()


def activity_week_range(week_start, english=False):
    start = date.fromisoformat(week_start)
    end = start + timedelta(days=6)
    if english:
        months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        start_label = f"{months[start.month - 1]} {start.day}"
        end_label = f"{months[end.month - 1]} {end.day}"
        if start.year != end.year:
            start_label += f", {start.year}"
            end_label += f", {end.year}"
        separator = " – "
    else:
        start_label = f"{start.month}月{start.day}日"
        end_label = f"{end.month}月{end.day}日"
        if start.year != end.year:
            start_label += f"（{start.year}）"
            end_label += f"（{end.year}）"
        separator = "—"
    return f"{start_label}{separator}{end_label}"


def group_public_polls(polls, selected_poll_id=None):
    current_week = poll_week_start()
    next_week = (date.fromisoformat(current_week) + timedelta(days=7)).isoformat()
    current, future, unassigned, past = [], {}, [], {}
    for poll in polls:
        week = poll["activity_week_start"]
        if week is None:
            unassigned.append(poll)
        elif week == current_week:
            current.append(poll)
        elif week > current_week:
            future.setdefault(week, []).append(poll)
        else:
            past.setdefault(week, []).append(poll)

    def week_group(week, items):
        return {
            "kind": "week",
            "label_key": "本周" if week == current_week else "下周" if week == next_week else None,
            "date_range": activity_week_range(week, english=language() == "en"),
            "polls": items,
        }

    groups = []
    if current:
        groups.append(week_group(current_week, current))
    for week in sorted(future):
        groups.append(week_group(week, future[week]))
    if unassigned:
        groups.append({"kind": "unassigned", "label_key": "未设置活动周", "date_range": None, "polls": unassigned})
    if past:
        archive_weeks = [
            {"date_range": activity_week_range(week, english=language() == "en"), "polls": past[week]}
            for week in sorted(past, reverse=True)
        ]
        groups.append({
            "kind": "archive", "weeks": archive_weeks,
            "count": sum(len(week["polls"]) for week in archive_weeks),
            "contains_selected": selected_poll_id is not None and any(
                poll["id"] == selected_poll_id
                for week in archive_weeks for poll in week["polls"]
            ),
        })
    return groups


def poll_with_status(db, poll_id):
    if poll_id > 2**63 - 1:
        abort(404)
    poll = db.execute(
        f"SELECT p.*, {POLL_STATUS} FROM polls AS p WHERE p.id = :poll_id",
        {"today": poll_today(), "poll_id": poll_id},
    ).fetchone()
    if not poll:
        abort(404)
    return poll


def list_public_polls(db, scope=None, voter_id=None, admin_active=False, activity_week_priority=False):
    matches_scope = POLL_SCOPES.get(scope, "1")
    order = POLL_ACTIVITY_ORDER
    params = {"today": poll_today(), "voter_id": voter_id, "admin_active": admin_active}
    if activity_week_priority:
        params["week_start"] = poll_week_start()
        order = f"""
            CASE
                WHEN p.activity_week_start = :week_start THEN 0
                WHEN p.activity_week_start > :week_start THEN 1
                WHEN p.activity_week_start IS NULL THEN 2
                ELSE 3
            END,
            CASE WHEN p.activity_week_start > :week_start THEN p.activity_week_start END ASC,
            CASE WHEN p.activity_week_start < :week_start THEN p.activity_week_start END DESC,
            {POLL_ACTIVITY_ORDER}
        """
    return db.execute(
        f"SELECT p.*, {POLL_STATUS}, {matches_scope} AS matches_scope FROM polls AS p ORDER BY {order}",
        params,
    ).fetchall()


def mark_polls_active(db, poll_ids):
    db.executemany(
        "UPDATE polls SET last_activity_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
        ((poll_id,) for poll_id in poll_ids),
    )


def activity_actor_names(voter):
    if voter and voter["nickname"]:
        return voter["nickname"], voter["nickname"]
    if is_admin():
        return "管理员", "Administrator"
    return "系统", "System"


def log_poll_activity(db, poll_id, actor, event_type, description, description_en):
    actor_name, actor_name_en = activity_actor_names(actor)
    db.execute(
        """
        INSERT INTO poll_activity
            (poll_id, event_type, actor_name, actor_name_en, description, description_en)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (poll_id, event_type, actor_name, actor_name_en, description, description_en),
    )


def option_status_label(status_type, status_text, english=False):
    if status_type == "confirmed":
        return "Court booked" if english else "已订场"
    if status_type == "cancelled":
        return "Cancelled" if english else "已取消"
    if status_type == "custom":
        return status_text
    return "No status" if english else "无状态"


@app.get("/")
@app.get("/polls/<int:poll_id>")
def index(poll_id=None):
    db = database()
    voter = current_voter()
    admin_active = is_admin()
    voter_id = voter["id"] if voter else None
    show_poll_scopes = voter is not None or admin_active
    scope = request.args.get("scope") if show_poll_scopes else None
    scope = scope if scope in POLL_SCOPES else None
    polls = list_public_polls(db, scope, voter_id, admin_active, activity_week_priority=True)
    if poll_id is None:
        poll = polls[0] if polls else None
    else:
        poll = next((item for item in polls if item["id"] == poll_id), None)
        if poll is None:
            abort(404)

    options = {}
    participants = set()
    if poll:
        for row in db.execute(
            f"""
            SELECT o.id, o.label, o.status_type, o.status_text, s.voter_id, v.nickname
            FROM options AS o
            LEFT JOIN selections AS s ON s.option_id = o.id
            LEFT JOIN voters AS v ON v.id = s.voter_id
            WHERE o.poll_id = ?
            ORDER BY {OPTION_ORDER.format(alias="o")}, s.id
            """,
            (poll["id"],),
        ):
            option = options.setdefault(row["id"], {
                "id": row["id"], "label": row["label"],
                "status_type": row["status_type"], "status_text": row["status_text"],
                "names": [], "selected": False,
            })
            if row["voter_id"] is not None:
                option["names"].append(row["nickname"])
                participants.add(row["voter_id"])
                if row["voter_id"] == voter_id:
                    option["selected"] = True

    max_vote_count = max((len(option["names"]) for option in options.values()), default=0)
    share_url = url_for("index", poll_id=poll_id, _external=not PUBLIC_ORIGIN)
    share_image_url = url_for("static", filename="vote-share.png", _external=not PUBLIC_ORIGIN)
    visible_polls = [item for item in polls if item["matches_scope"]]
    poll_groups = group_public_polls(visible_polls, poll["id"] if poll else None)
    return render_template(
        "index.html", polls=visible_polls, poll_groups=poll_groups, poll=poll,
        scope=scope, show_poll_scopes=show_poll_scopes, list_poll_id=poll_id, options=list(options.values()),
        voter=voter, participants=len(participants), max_vote_count=max_vote_count,
        admin_active=admin_active, can_create=admin_active or (voter and voter["registered"]),
        can_edit=poll and can_edit_poll(poll, voter),
        share_url=PUBLIC_ORIGIN + share_url, share_image_url=PUBLIC_ORIGIN + share_image_url,
    )


@app.get("/polls/<int:poll_id>/history")
def poll_history(poll_id):
    db = database()
    poll = poll_with_status(db, poll_id)
    events = db.execute(
        """
        SELECT id, actor_name, actor_name_en, description, description_en, created_at
        FROM poll_activity
        WHERE poll_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (poll_id,),
    ).fetchall()
    return render_template("poll_history.html", poll=poll, events=events)


@app.route("/account/<action>", methods=["GET", "POST"])
def voter_account(action):
    if action not in ("login", "register", "set-password"):
        abort(404)

    poll_id = request.args.get("poll_id", type=int)
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    destination = url_for("admin") if source else url_for("index", poll_id=poll_id)
    if is_admin():
        return redirect(destination, code=303)
    voter = current_voter()
    if action == "set-password":
        if not voter or voter["registered"]:
            return redirect(destination, code=303)
    elif voter:
        return redirect(destination, code=303)

    username = request.form.get("nickname", "")
    nickname = username.strip()
    if request.method == "GET":
        return render_template(
            "account.html", action=action, voter=voter, poll_id=poll_id,
            destination=destination, nickname=nickname, source=source,
        )

    password = request.form.get("password", "")
    key = nickname_key(nickname)
    db = database()
    if action == "login":
        if valid_admin_credentials(username, password):
            return sign_in_admin(destination)
        account = db.execute(
            "SELECT id, password_hash, auth_version FROM voters WHERE nickname_key = ?", (key,)
        ).fetchone()
        if account and account["password_hash"] and 8 <= len(password) <= 128 and check_password_hash(
            account["password_hash"], password
        ):
            with db:
                db.execute("BEGIN IMMEDIATE")
                result = db.execute(
                    f"UPDATE voters SET last_login_at = {SQL_NOW} WHERE id = ? AND auth_version = ?",
                    (account["id"], account["auth_version"]),
                )
            if result.rowcount:
                return sign_in_voter(account["id"], account["auth_version"], destination)
        flash("账户或密码不正确。", "error")
    elif not 8 <= len(password) <= 128:
        flash("密码需要填写 8–128 个字符。", "error")
    elif action == "set-password":
        password_hash = generate_password_hash(password)
        with db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute(
                f"UPDATE voters SET password_hash = ?, last_login_at = {SQL_NOW} "
                "WHERE id = ? AND password_hash IS NULL",
                (password_hash, voter["id"]),
            )
        if result.rowcount:
            return sign_in_voter(voter["id"], voter["auth_version"], destination)
        flash("此昵称已设置密码，请登录。", "error")
        return redirect(url_for("voter_account", action="login", poll_id=poll_id, source=source), code=303)
    elif not valid_nickname(nickname):
        flash("请输入 1–32 个可显示字符作为昵称。", "error")
    else:
        voter_id = secrets.token_urlsafe(24)
        password_hash = generate_password_hash(password)
        with db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute(
                f"""
                INSERT INTO voters (id, nickname, nickname_key, password_hash, registered_at, last_login_at)
                VALUES (?, ?, ?, ?, {SQL_NOW}, {SQL_NOW})
                ON CONFLICT(nickname_key) DO NOTHING
                """,
                (voter_id, nickname, key, password_hash),
            )
        if result.rowcount:
            return sign_in_voter(voter_id, 0, destination)
        flash("此昵称已被使用。已有账户请登录，旧昵称请在原浏览器设置密码。", "error")

    return render_template(
        "account.html", action=action, voter=voter, poll_id=poll_id,
        destination=destination, nickname=nickname, source=source,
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
    if is_admin():
        return redirect(url_for("index"), code=303)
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
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    if is_admin():
        return redirect(url_for("admin_nickname", poll_id=poll_id, source=source), code=303)
    destination = url_for("admin_personal_profile") if source else url_for("index", poll_id=poll_id)
    login = url_for("voter_account", action="login", poll_id=poll_id, source=source)
    if request.method == "GET":
        voter = current_voter()
        if not voter or not voter["registered"]:
            return redirect(login, code=303)
        return render_template("nickname.html", nickname=voter["nickname"], destination=destination, source=source)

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
    return render_template("nickname.html", nickname=nickname, destination=destination, source=source), 422


@app.route("/account/password", methods=["GET", "POST"])
def change_password():
    if is_admin():
        abort(403, "管理员密码由部署配置管理。")
    voter = current_voter()
    if not voter or not voter["registered"]:
        return redirect(url_for("admin"), code=303)
    if request.method == "GET":
        return render_template("password.html")

    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    confirmation = request.form.get("confirm_password", "")
    if not 8 <= len(new) <= 128:
        flash("密码需要填写 8–128 个字符。", "error")
    elif new != confirmation:
        flash("两次输入的新密码不一致。", "error")
    else:
        db = database()
        account = db.execute("SELECT password_hash FROM voters WHERE id = ?", (voter["id"],)).fetchone()
        if not 8 <= len(current) <= 128 or not check_password_hash(account["password_hash"], current):
            flash("当前密码不正确。", "error")
        else:
            with db:
                db.execute("BEGIN IMMEDIATE")
                result = db.execute(
                    """
                    UPDATE voters SET password_hash = ?, auth_version = auth_version + 1
                    WHERE id = ? AND auth_version = ?
                    RETURNING auth_version
                    """,
                    (generate_password_hash(new), voter["id"], voter["auth_version"]),
                ).fetchone()
            if result:
                flash("密码已更新，其他设备需重新登录。")
                return sign_in_voter(voter["id"], result["auth_version"], url_for("admin_personal_profile"))
            flash("请重新登录后再试。", "error")
            return redirect(url_for("admin"), code=303)
    return render_template("password.html"), 422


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
            message = "请先为旧昵称设置密码。" if voter else "请先登录。"
            if is_admin():
                message = "请先设置管理员昵称。"
            flash(message, "error")
            return redirect(destination, code=303)

        poll = poll_with_status(db, poll_id)
        if not poll["accepting_votes"]:
            flash("这项投票已结束。", "error")
            return redirect(destination, code=303)
        allowed = {
            row["id"]: row["label"]
            for row in db.execute(
                f"SELECT o.id, o.label FROM options AS o WHERE o.poll_id = ? ORDER BY {OPTION_ORDER.format(alias='o')}",
                (poll_id,),
            )
        }
        if not choices <= allowed.keys() or (poll["mode"] == "single" and len(choices) > 1):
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
        added = [option_id for option_id in allowed if option_id in choices - previous]
        removed = [option_id for option_id in allowed if option_id in previous - choices]
        # Keep existing rows so unchanged options retain their original order.
        db.executemany(
            "DELETE FROM selections WHERE option_id = ? AND voter_id = ?",
            ((option_id, voter["id"]) for option_id in removed),
        )
        db.executemany(
            "INSERT INTO selections (option_id, voter_id) VALUES (?, ?)",
            ((option_id, voter["id"]) for option_id in added),
        )
        if choices != previous:
            mark_polls_active(db, (poll_id,))
            added_zh = "、".join(f"「{allowed[option_id]}」" for option_id in added)
            removed_zh = "、".join(f"「{allowed[option_id]}」" for option_id in removed)
            added_en = ", ".join(f"“{allowed[option_id]}”" for option_id in added)
            removed_en = ", ".join(f"“{allowed[option_id]}”" for option_id in removed)
            if added and removed:
                description = f"修改选票：新增 {added_zh}；取消 {removed_zh}"
                description_en = f"Updated vote: added {added_en}; removed {removed_en}"
            elif added:
                description = f"投票：选择 {added_zh}"
                description_en = f"Voted for {added_en}"
            else:
                action_zh = "撤回投票" if not choices else "修改选票"
                action_en = "Withdrew vote" if not choices else "Updated vote"
                description = f"{action_zh}：取消选择 {removed_zh}"
                description_en = f"{action_en}: removed {removed_en}"
            log_poll_activity(db, poll_id, voter, "vote", description, description_en)
    flash("投票已保存。" if choices else "选票已撤回。")
    return redirect(destination, code=303)

@app.get("/scoreboard")
def scoreboard():
    return render_template("scoreboard.html")


@app.get("/aa")
def split_bill():
    polls = list_public_polls(database())
    poll_id = request.args.get("poll_id", type=int)
    poll = next((item for item in polls if item["id"] == poll_id), None)
    return render_template("split.html", polls=polls, poll=poll)


@app.get("/aa/polls/<int:poll_id>")
def split_poll(poll_id):
    if poll_id > 2**63 - 1:
        abort(404)
    db = database()
    with db:
        db.execute("BEGIN")
        options = db.execute(
            f"SELECT o.id, o.label FROM options AS o WHERE o.poll_id = ? ORDER BY {OPTION_ORDER.format(alias='o')}",
            (poll_id,),
        ).fetchall()
        if not options:
            abort(404)
        votes = db.execute(
            """
            SELECT s.option_id, v.nickname
            FROM selections AS s
            JOIN options AS o ON o.id = s.option_id
            JOIN voters AS v ON v.id = s.voter_id
            WHERE o.poll_id = ?
            ORDER BY s.id
            """,
            (poll_id,),
        ).fetchall()
    return jsonify(
        options=[{"id": str(row["id"]), "label": row["label"]} for row in options],
        votes=[{"option_id": str(row["option_id"]), "nickname": row["nickname"]} for row in votes],
    )


def management_filters(admin_active):
    fields = ["keyword", "sort", "created_from", "created_to", "deadline_from", "deadline_to", "participant"]
    if admin_active:
        fields.append("creator")
    filters = {field: value for field in fields if (value := request.args.get(field, "").strip())}
    if (scope := request.args.get("scope")) in POLL_SCOPES:
        filters["scope"] = scope
    return filters


@app.get("/admin")
def admin():
    admin_active = is_admin()
    voter = current_voter()
    if not admin_active and not (voter and voter["registered"]):
        action = "set-password" if voter else "login"
        return redirect(url_for("voter_account", action=action, source="dashboard"), code=303)
    filters = management_filters(admin_active)
    orders = {
        key: order for key, order in MANAGEMENT_ORDERS.items()
        if admin_active or key != "creator"
    }
    order = orders.get(filters.get("sort"), orders["activity"])[1]
    db = database()
    scope = filters.get("scope")
    params = {"today": poll_today(), "admin_active": admin_active, "voter_id": voter["id"] if voter else None}
    # Regular users may browse other polls in the participated view. Write permissions are checked separately.
    visibility = POLL_SCOPES.get(scope, "1" if admin_active else POLL_SCOPES["created"])
    if admin_active:
        users = db.execute("SELECT nickname FROM voters ORDER BY nickname_key").fetchall()
    else:
        users = db.execute(
            f"""
            SELECT DISTINCT v.nickname, v.nickname_key
            FROM voters AS v
            JOIN selections AS s ON s.voter_id = v.id
            JOIN options AS o ON o.id = s.option_id
            JOIN polls AS p ON p.id = o.poll_id
            WHERE {visibility}
            ORDER BY v.nickname_key
            """,
            params,
        ).fetchall()
    nicknames = {nickname_key(user["nickname"]): user["nickname"] for user in users}
    for field in ("creator", "participant"):
        if field in filters:
            filters[field] = nicknames.get(nickname_key(filters[field]), filters[field])
    conditions = [visibility]
    # Remote SQL cannot register Python UDFs. Preserve Unicode normalization
    # for both backends after SQL has applied visibility and other filters.
    keyword = nickname_key(filters["keyword"]) if "keyword" in filters else None
    keyword_column = ", json_group_array(DISTINCT o.label) AS keyword_labels" if keyword is not None else ""
    if "creator" in filters:
        conditions.append("v.nickname_key = :creator")
        params["creator"] = nickname_key(filters["creator"])
    if "participant" in filters:
        conditions.append("""
            EXISTS (SELECT 1 FROM options AS voted_option JOIN selections AS vote ON vote.option_id = voted_option.id
                    JOIN voters AS participant ON participant.id = vote.voter_id
                    WHERE voted_option.poll_id = p.id AND participant.nickname_key = :participant)
        """)
        params["participant"] = nickname_key(filters["participant"])

    try:
        for key, column in MANAGEMENT_DATE_COLUMNS.items():
            start = parse_date(filters.get(f"{key}_from", ""))
            end = parse_date(filters.get(f"{key}_to", ""))
            if start and end and start > end:
                raise ValueError("Reversed date range")
            if start:
                conditions.append(f"{column} >= :{key}_from")
                params[f"{key}_from"] = start
            if end:
                conditions.append(f"{column} <= :{key}_to")
                params[f"{key}_to"] = end
    except ValueError:
        flash("请输入有效的日期范围，开始日期不能晚于结束日期。", "error")
        conditions.append("0")

    polls = db.execute(
        f"""
        SELECT p.*, v.nickname AS creator, {POLL_STATUS}, COUNT(DISTINCT s.voter_id) AS participants
            {keyword_column}
        FROM polls AS p
        LEFT JOIN voters AS v ON v.id = p.creator_id
        LEFT JOIN options AS o ON o.poll_id = p.id
        LEFT JOIN selections AS s ON s.option_id = o.id
        WHERE {" AND ".join(conditions)}
        GROUP BY p.id ORDER BY {order}
        """,
        params,
    ).fetchall()
    if keyword is not None:
        polls = [
            poll for poll in polls
            if any(keyword in nickname_key(value) for value in (
                poll["title"], poll["description"], *json.loads(poll["keyword_labels"])
            ) if value is not None)
        ]
    manageable_ids = {poll["id"] for poll in polls if can_edit_poll(poll, voter)}
    return render_template(
        "admin.html", polls=polls, filters=filters, orders=orders, users=users, manageable_ids=manageable_ids,
    )


@app.get("/admin/profile")
def admin_personal_profile():
    voter = current_voter()
    if not is_admin() and not (voter and voter["registered"]):
        return redirect(url_for("admin"), code=303)
    return render_template("admin_profile.html", voter=voter)


@app.route("/admin/nickname", methods=["GET", "POST"])
def admin_nickname():
    if not is_admin():
        abort(403, "请先登录管理员账户。")
    poll_id = request.args.get("poll_id", type=int)
    from_dashboard = request.args.get("source") == "dashboard"
    destination = url_for("admin_personal_profile") if from_dashboard else url_for("index", poll_id=poll_id)
    profile = admin_voter()
    context = {
        "destination": destination,
        "heading": "更改昵称" if profile else "设置管理员昵称",
        "description": "管理员昵称会显示在你的选票上。登录仍使用管理员账户。",
        "source": "dashboard" if from_dashboard else None,
    }
    if request.method == "GET":
        return render_template("nickname.html", nickname=profile["nickname"] if profile else "", **context)

    nickname = request.form.get("nickname", "").strip()
    if not valid_nickname(nickname):
        flash("请输入 1–32 个可显示字符作为昵称。", "error")
        return render_template("nickname.html", nickname=nickname, **context), 422

    db = database()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            profile = admin_voter()
            if profile:
                db.execute(
                    "UPDATE voters SET nickname = ?, nickname_key = ? WHERE id = ?",
                    (nickname, nickname_key(nickname), profile["id"]),
                )
            else:
                voter_id = secrets.token_urlsafe(24)
                db.execute(
                    "INSERT INTO voters (id, nickname, nickname_key) VALUES (?, ?, ?)",
                    (voter_id, nickname, nickname_key(nickname)),
                )
                db.execute("INSERT INTO admin_profile (id, voter_id) VALUES (1, ?)", (voter_id,))
    except sqlite3.IntegrityError:
        flash("此昵称已被使用，请换一个。", "error")
        return render_template("nickname.html", nickname=nickname, **context), 422
    flash("昵称已更新。")
    return redirect(destination, code=303)


def valid_admin_credentials(username, password):
    username_matches = secure_equals(username, ADMIN_USERNAME)
    password_matches = secure_equals(password, ADMIN_PASSWORD)
    return username_matches and password_matches


def sign_in_admin(destination):
    session["admin_until"] = int(time.time()) + 8 * 60 * 60
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(destination, code=303)


@app.post("/admin/login")
def admin_login():
    destination = url_for("admin")
    if is_admin():
        return redirect(destination, code=303)
    if not valid_admin_credentials(request.form.get("username", ""), request.form.get("password", "")):
        flash("管理员账户或密码不正确。", "error")
        return redirect(destination, code=303)
    return sign_in_admin(destination)


@app.post("/admin/logout")
def admin_logout():
    session.pop("admin_until", None)
    session["csrf"] = secrets.token_urlsafe(32)
    return redirect(url_for("index"), code=303)


def can_edit_poll(poll, voter):
    return is_admin() or (voter and voter["registered"] and poll["creator_id"] == voter["id"])


def poll_form():
    return {
        "title": request.form.get("title", "").strip(),
        "description": request.form.get("description", "").strip(),
        "mode": request.form.get("mode", ""),
        "options": request.form.get("options", ""),
        "deadline": request.form.get("deadline", ""),
        "activity_week": request.form.get("activity_week", "").strip(),
    }


def parse_date(value):
    if value in ("", None):
        return None
    if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Invalid date")
    return value


def normalize_activity_week(value):
    selected = parse_date(value)
    if selected is None:
        return None
    selected_date = date.fromisoformat(selected)
    return (selected_date - timedelta(days=selected_date.weekday())).isoformat()


def option_lines(text):
    return [label.strip() for label in text.splitlines() if label.strip()]


def option_status_width(text):
    return sum(
        0 if unicodedata.category(char).startswith("M")
        else 2 if unicodedata.east_asian_width(char) in ("F", "W")
        else 1
        for char in text
    )


def valid_option_status_text(text):
    return bool(text) and text.isprintable() and option_status_width(text) <= 20


def poll_form_error(form, labels):
    if not form["title"] or len(form["title"]) > 100 or len(form["description"]) > 1200:
        return "请检查投票标题和说明。"
    if not 1 <= len(labels) <= 20 or any(not label or len(label) > 100 for label in labels):
        return "需要 1–20 个非空选项，每个最多 100 字。"
    if len(set(labels)) != len(labels):
        return "每个选项需要不同的名称。"
    return None


@app.post("/admin/polls")
@app.route("/polls/new", methods=["GET", "POST"])
def create_poll():
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    voter = current_voter()
    if not is_admin() and not (voter and voter["registered"]):
        flash("请先登录后创建投票。", "error")
        return redirect(url_for("voter_account", action="login"), code=303)
    if request.method == "GET":
        return render_template("poll_editor.html", form=None, poll=None, source=source)

    form = poll_form()
    labels = option_lines(form["options"])
    error = poll_form_error(form, labels)
    if form["mode"] not in ("single", "multiple"):
        error = "请选择单选或多选。"
    try:
        deadline = parse_date(form["deadline"])
    except ValueError:
        error = "请输入有效的截止日期。"
    try:
        activity_week_start = normalize_activity_week(form["activity_week"])
    except ValueError:
        error = "活动周日期无效。"
    if error:
        flash(error, "error")
        return render_template("poll_editor.html", form=form, poll=None, source=source), 422
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        voter = current_voter()
        if not is_admin() and not (voter and voter["registered"]):
            abort(403, "请先登录后创建投票。")
        creator_id = voter["id"] if voter and voter["registered"] else None
        poll_id = db.execute(
            """
            UPDATE poll_sequence
            SET last_id = MAX(last_id, (SELECT COALESCE(MAX(id), 0) FROM polls)) + 1
            WHERE id = 1 RETURNING last_id
            """
        ).fetchone()["last_id"]
        db.execute(
            "INSERT INTO polls (id, title, description, mode, creator_id, deadline, activity_week_start, created_at) "
            f"VALUES (?, ?, ?, ?, ?, ?, ?, {SQL_NOW})",
            (poll_id, form["title"], form["description"], form["mode"], creator_id, deadline, activity_week_start),
        )
        option_ids = [next_option_id(db) for _ in labels]
        db.executemany(
            "INSERT INTO options (id, poll_id, label) VALUES (?, ?, ?)",
            ((option_id, poll_id, label) for option_id, label in zip(option_ids, labels)),
        )
        mode_zh = "单选" if form["mode"] == "single" else "多选"
        mode_en = "Single choice" if form["mode"] == "single" else "Multiple choice"
        activity_week_zh = activity_week_range(activity_week_start) if activity_week_start else "未设置"
        activity_week_en = activity_week_range(activity_week_start, english=True) if activity_week_start else "Not set"
        description = (
            f"创建投票「{form['title']}」；投票方式：{mode_zh}；"
            f"说明：{form['description'] or '（空）'}；"
            f"选项：{'、'.join(f'「{label}」' for label in labels)}；"
            f"截止日期：{deadline or '未设置'}；活动周：{activity_week_zh}"
        )
        description_en = (
            f"Created poll “{form['title']}”; voting method: {mode_en}; "
            f"description: {form['description'] or '(empty)'}; "
            f"options: {', '.join(f'“{label}”' for label in labels)}; "
            f"deadline: {deadline or 'Not set'}; activity week: {activity_week_en}"
        )
        log_poll_activity(db, poll_id, voter, "created", description, description_en)
        mark_polls_active(db, (poll_id,))
    flash("投票已发布。")
    return redirect(url_for("admin") if source else url_for("index", poll_id=poll_id), code=303)

@app.route("/polls/<int:poll_id>/edit", methods=["GET", "POST"])
def edit_poll(poll_id):
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    db = database()
    with db:
        if request.method == "POST":
            db.execute("BEGIN IMMEDIATE")
        poll = poll_with_status(db, poll_id)
        voter = current_voter()
        if not can_edit_poll(poll, voter):
            abort(403, "只有投票创建人或管理员可以编辑此投票。")
        options = db.execute(
            f"SELECT o.id, o.label, o.status_type, o.status_text FROM options AS o "
            f"WHERE o.poll_id = ? ORDER BY {OPTION_ORDER.format(alias='o')}",
            (poll_id,),
        ).fetchall()
        if not poll["accepting_votes"]:
            if request.method == "POST":
                abort(403, "已结束的投票只能调整活动周与截止日期。")
            return render_template("poll_editor.html", poll=poll, options=options, source=source)
        if request.method == "GET":
            return render_template("poll_editor.html", poll=poll, form=poll, options=options, source=source)

        form = poll_form()
        # Preserve the existing assignment when a pre-deployment or third-party form
        # does not yet submit this field. An explicit empty value still clears it.
        if "activity_week" not in request.form:
            form["activity_week"] = poll["activity_week_start"] or ""
        labels = [request.form.get(f"option_{option['id']}", "").strip() for option in options]
        new_labels = option_lines(form["options"])
        error = poll_form_error(form, labels + new_labels)
        try:
            activity_week_start = normalize_activity_week(form["activity_week"])
        except ValueError:
            error = "活动周日期无效。"
        if error:
            flash(error, "error")
            options = [
                {
                    "id": option["id"], "label": label,
                    "status_type": option["status_type"], "status_text": option["status_text"],
                }
                for option, label in zip(options, labels)
            ]
            return render_template("poll_editor.html", poll=poll, form=form, options=options, source=source), 422

        changes_zh = []
        changes_en = []
        if poll["title"] != form["title"]:
            changes_zh.append(f"标题：「{poll['title']}」→「{form['title']}」")
            changes_en.append(f"Title: “{poll['title']}” → “{form['title']}”")
        if poll["description"] != form["description"]:
            changes_zh.append(
                f"说明：「{poll['description'] or '（空）'}」→「{form['description'] or '（空）'}」"
            )
            changes_en.append(
                f"Description: “{poll['description'] or '(empty)'}” → “{form['description'] or '(empty)'}”"
            )
        if poll["activity_week_start"] != activity_week_start:
            old_week_zh = activity_week_range(poll["activity_week_start"]) if poll["activity_week_start"] else "未设置"
            new_week_zh = activity_week_range(activity_week_start) if activity_week_start else "未设置"
            old_week_en = activity_week_range(poll["activity_week_start"], english=True) if poll["activity_week_start"] else "Not set"
            new_week_en = activity_week_range(activity_week_start, english=True) if activity_week_start else "Not set"
            changes_zh.append(f"活动周：{old_week_zh} → {new_week_zh}")
            changes_en.append(f"Activity week: {old_week_en} → {new_week_en}")
        for option, label in zip(options, labels):
            if option["label"] != label:
                changes_zh.append(f"选项名称：「{option['label']}」→「{label}」")
                changes_en.append(f"Option renamed: “{option['label']}” → “{label}”")
        if new_labels:
            changes_zh.append(f"新增选项：{'、'.join(f'「{label}」' for label in new_labels)}")
            changes_en.append(f"Added options: {', '.join(f'“{label}”' for label in new_labels)}")

        db.execute(
            "UPDATE polls SET title = ?, description = ?, activity_week_start = ? WHERE id = ?",
            (form["title"], form["description"], activity_week_start, poll_id),
        )
        # Existing ballots reference the option ID, so renaming never changes the selections.
        db.executemany(
            "UPDATE options SET label = ? WHERE id = ?",
            ((label, option["id"]) for option, label in zip(options, labels)),
        )
        option_ids = [next_option_id(db) for _ in new_labels]
        db.executemany(
            "INSERT INTO options (id, poll_id, label) VALUES (?, ?, ?)",
            ((option_id, poll_id, label) for option_id, label in zip(option_ids, new_labels)),
        )
        if changes_zh:
            log_poll_activity(
                db, poll_id, voter, "edited",
                "；".join(changes_zh), "; ".join(changes_en),
            )
    flash("投票详情已更新。")
    return redirect(url_for("admin") if source else url_for("index", poll_id=poll_id), code=303)

@app.post("/polls/<int:poll_id>/activity-week")
def update_activity_week(poll_id):
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        poll = poll_with_status(db, poll_id)
        voter = current_voter()
        if not can_edit_poll(poll, voter):
            abort(403, "只有投票创建人或管理员可以编辑此投票。")
        try:
            activity_week_start = normalize_activity_week(request.form.get("activity_week", "").strip())
        except ValueError:
            abort(400, "活动周日期无效。")
        if poll["activity_week_start"] != activity_week_start:
            old_week_zh = activity_week_range(poll["activity_week_start"]) if poll["activity_week_start"] else "未设置"
            new_week_zh = activity_week_range(activity_week_start) if activity_week_start else "未设置"
            old_week_en = activity_week_range(poll["activity_week_start"], english=True) if poll["activity_week_start"] else "Not set"
            new_week_en = activity_week_range(activity_week_start, english=True) if activity_week_start else "Not set"
            db.execute("UPDATE polls SET activity_week_start = ? WHERE id = ?", (activity_week_start, poll_id))
            log_poll_activity(db, poll_id, voter, "edited",
                f"活动周：{old_week_zh} → {new_week_zh}",
                f"Activity week: {old_week_en} → {new_week_en}")
    flash("活动周已更新。")
    return redirect(url_for("edit_poll", poll_id=poll_id, source=source), code=303)


@app.route("/polls/<int:poll_id>/options/<int(signed=True):option_id>/delete", methods=["GET", "POST"])
def delete_poll_option(poll_id, option_id):
    if not -(2**63) <= option_id <= 2**63 - 1:
        abort(404)
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    db = database()
    with db:
        if request.method == "POST":
            db.execute("BEGIN IMMEDIATE")
        poll = poll_with_status(db, poll_id)
        voter = current_voter()
        if not can_edit_poll(poll, voter):
            abort(403, "只有投票创建人或管理员可以编辑此投票。")
        if not poll["accepting_votes"]:
            abort(403, "已结束的投票不能删除选项。")
        option = db.execute("SELECT id, label FROM options WHERE id = ? AND poll_id = ?", (option_id, poll_id)).fetchone()
        if option is None:
            abort(404)
        option_count = db.execute("SELECT COUNT(*) FROM options WHERE poll_id = ?", (poll_id,)).fetchone()[0]
        vote_count = db.execute("SELECT COUNT(*) FROM selections WHERE option_id = ?", (option_id,)).fetchone()[0]
        if request.method == "GET":
            return render_template("confirm_delete_option.html", poll=poll, option=option,
                vote_count=vote_count, can_delete=option_count > 1, confirmation_stale=False, source=source)
        if request.form.get("confirm") != "delete":
            abort(400, "选项删除确认无效。")
        if option_count <= 1:
            return render_template("confirm_delete_option.html", poll=poll, option=option,
                vote_count=vote_count, can_delete=False, confirmation_stale=True, source=source), 409
        expected_vote_count = request.form.get("expected_vote_count", "")
        expected_option_label = request.form.get("expected_option_label", "")
        if (
            not expected_vote_count.isascii()
            or not expected_vote_count.isdecimal()
            or len(expected_vote_count) > 19
        ):
            abort(400, "选项删除确认无效。")
        if int(expected_vote_count) != vote_count or expected_option_label != option["label"]:
            return render_template("confirm_delete_option.html", poll=poll, option=option,
                vote_count=vote_count, can_delete=True, confirmation_stale=True, source=source), 409
        db.execute("DELETE FROM selections WHERE option_id = ?", (option_id,))
        db.execute("DELETE FROM options WHERE id = ? AND poll_id = ?", (option_id, poll_id))
        log_poll_activity(db, poll_id, voter, "edited",
            f"删除选项「{option['label']}」，同步移除 {vote_count} 张选票",
            f"Removed option “{option['label']}” and {vote_count} associated vote(s)")
    flash({"message": "选项「{option}」已删除，并同步移除 {count} 张选票。",
           "values": {"option": option["label"], "count": vote_count}})
    return redirect(url_for("edit_poll", poll_id=poll_id, source=source), code=303)


@app.post("/polls/<int:poll_id>/option-statuses")
def update_option_statuses(poll_id):
    source = "dashboard" if request.args.get("source") == "dashboard" else None
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        poll = poll_with_status(db, poll_id)
        voter = current_voter()
        if not can_edit_poll(poll, voter):
            abort(403, "只有投票创建人或管理员可以编辑此投票。")
        options = db.execute(
            f"SELECT o.id, o.label, o.status_type, o.status_text FROM options AS o "
            f"WHERE o.poll_id = ? ORDER BY {OPTION_ORDER.format(alias='o')}",
            (poll_id,),
        ).fetchall()
        if any(f"status_{option['id']}" not in request.form for option in options):
            abort(400, "选项状态无效，请刷新后重试。")

        updates = []
        rendered_options = []
        changes_zh = []
        changes_en = []
        error = None
        for option in options:
            option_id = option["id"]
            status_type = request.form.get(f"status_{option_id}", "")
            status_text = request.form.get(f"custom_status_{option_id}", "").strip()
            if status_type not in ("", "confirmed", "cancelled", "custom"):
                abort(400, "选项状态无效，请刷新后重试。")
            if status_type == "custom":
                if not status_text:
                    error = "自定义状态不能为空。"
                elif not valid_option_status_text(status_text):
                    error = "自定义状态最多 10 个汉字，或约 20 个英文字符。"
            else:
                status_text = ""
            if (option["status_type"], option["status_text"]) != (status_type, status_text):
                old_label = option_status_label(option["status_type"], option["status_text"])
                new_label = option_status_label(status_type, status_text)
                changes_zh.append(f"选项「{option['label']}」状态：{old_label} → {new_label}")
                old_label_en = option_status_label(option["status_type"], option["status_text"], english=True)
                new_label_en = option_status_label(status_type, status_text, english=True)
                changes_en.append(f"Option “{option['label']}” status: {old_label_en} → {new_label_en}")
            updates.append((status_type, status_text, option_id, poll_id))
            rendered_options.append({
                **dict(option), "status_type": status_type, "status_text": status_text,
            })

        if error:
            flash(error, "error")
            return render_template(
                "poll_editor.html", poll=poll, form=poll,
                options=rendered_options, source=source,
            ), 422

        db.executemany(
            "UPDATE options SET status_type = ?, status_text = ? WHERE id = ? AND poll_id = ?",
            updates,
        )
        if changes_zh:
            log_poll_activity(
                db, poll_id, voter, "option_status",
                "；".join(changes_zh), "; ".join(changes_en),
            )

    flash("选项状态已更新。")
    return redirect(url_for("edit_poll", poll_id=poll_id, source=source), code=303)

@app.post("/polls/<int:poll_id>/deadline")
def change_deadline(poll_id):
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        poll = poll_with_status(db, poll_id)
        voter = current_voter()
        if not can_edit_poll(poll, voter):
            abort(403, "只有投票创建人或管理员可以编辑此投票。")
        try:
            deadline = parse_date(request.form.get("deadline"))
        except ValueError:
            abort(400, "请输入有效的截止日期。")
        db.execute("UPDATE polls SET deadline = ? WHERE id = ?", (deadline, poll_id))
        if poll["deadline"] != deadline:
            log_poll_activity(
                db, poll_id, voter, "deadline",
                f"截止日期：{poll['deadline'] or '未设置'} → {deadline or '未设置'}",
                f"Deadline: {poll['deadline'] or 'Not set'} → {deadline or 'Not set'}",
            )
        if poll["is_open"] and poll["deadline_passed"] and (deadline is None or deadline >= poll_today()):
            mark_polls_active(db, (poll_id,))
    flash("截止日期已更新。")
    target = url_for("admin") if request.args.get("source") == "dashboard" else url_for("index", poll_id=poll_id)
    return redirect(target, code=303)

@app.post("/admin/polls/manage")
def manage_polls():
    filters = management_filters(is_admin())
    command = request.form.get("operation", "")
    operation, _, poll_id = command.partition(":")
    if operation not in ("open", "close", "delete", "confirm-delete"):
        abort(400, "投票操作无效。")
    selected = [poll_id] if poll_id else request.form.getlist("poll_id")
    if not selected:
        flash("请先选择需要操作的投票。", "error")
        return redirect(url_for("admin", **filters), code=303)
    if any(not item.isascii() or not item.isdecimal() or len(item) > 19 for item in selected):
        abort(400, "投票操作无效。")
    ids = tuple(dict.fromkeys(int(item) for item in selected))
    if any(poll_id < 1 or poll_id > 2**63 - 1 for poll_id in ids):
        abort(400, "投票操作无效。")

    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        voter = current_voter()
        admin_active = is_admin()
        if not admin_active and not (voter and voter["registered"]):
            abort(403, "请先登录。")
        params = {f"poll_{index}": poll_id for index, poll_id in enumerate(ids)}
        placeholders = ", ".join(f":{key}" for key in params)
        polls = db.execute(
            f"SELECT p.*, {POLL_STATUS} FROM polls AS p WHERE p.id IN ({placeholders}) ORDER BY p.id DESC",
            {"today": poll_today(), **params},
        ).fetchall()
        if len(polls) != len(ids):
            abort(404)
        if not admin_active and any(poll["creator_id"] != voter["id"] for poll in polls):
            abort(403, "你只能管理自己创建的投票。")
        if operation == "delete":
            return render_template("confirm_delete.html", polls=polls, filters=filters)
        if operation == "confirm-delete":
            db.execute(
                f"DELETE FROM selections WHERE option_id IN (SELECT id FROM options WHERE poll_id IN ({placeholders}))",
                params,
            )
            db.execute(f"DELETE FROM options WHERE poll_id IN ({placeholders})", params)
            db.execute(f"DELETE FROM polls WHERE id IN ({placeholders})", params)
            flash({"message": "已删除 {count} 项投票。", "values": {"count": len(ids)}})
        else:
            set_poll_status(db, polls, operation == "open", voter)
    return redirect(url_for("admin", **filters), code=303)


def set_poll_status(db, polls, opening, actor):
    target_polls = [
        poll for poll in polls
        if not poll["deadline_passed"] and poll["is_open"] != opening
    ]
    target = [(opening, poll["id"]) for poll in target_polls]
    db.executemany("UPDATE polls SET is_open = ? WHERE id = ?", target)
    for poll in target_polls:
        if opening:
            description, description_en = "重新开放投票。", "Reopened the poll."
        else:
            description, description_en = "关闭投票。", "Closed the poll."
        log_poll_activity(db, poll["id"], actor, "poll_status", description, description_en)
    if opening:
        mark_polls_active(db, (poll_id for _, poll_id in target))
    if target:
        message = "已开启 {count} 项投票。" if opening else "已关闭 {count} 项投票。"
        flash({"message": message, "values": {"count": len(target)}})
    skipped = len(polls) - len(target)
    if skipped:
        flash({"message": "{count} 项投票已截止或已处于目标状态，状态未变。", "values": {"count": skipped}})

@app.post("/admin/polls/<int:poll_id>/status")
def change_status(poll_id):
    if not is_admin():
        abort(403, "请先登录管理员账户。")
    status = request.form.get("status")
    if status not in ("open", "closed"):
        abort(400, "投票状态无效。")
    db = database()
    with db:
        db.execute("BEGIN IMMEDIATE")
        set_poll_status(db, [poll_with_status(db, poll_id)], status == "open", current_voter())
    return redirect(url_for("admin"), code=303)


@app.get("/admin/users")
def admin_users():
    if not is_admin():
        abort(403, "请先登录管理员账户。")
    voters = database().execute(
        """
        WITH created AS (
            SELECT creator_id, COUNT(*) AS total FROM polls GROUP BY creator_id
        ), participated AS (
            SELECT s.voter_id, COUNT(DISTINCT o.poll_id) AS total, MAX(s.selected_at) AS last_vote_at
            FROM selections AS s JOIN options AS o ON o.id = s.option_id
            GROUP BY s.voter_id
        )
        SELECT v.id, v.nickname, v.password_hash IS NOT NULL AS registered,
               v.registered_at, v.last_login_at, p.last_vote_at,
               COALESCE(c.total, 0) AS created_polls, COALESCE(p.total, 0) AS participated_polls
        FROM voters AS v
        LEFT JOIN created AS c ON c.creator_id = v.id
        LEFT JOIN participated AS p ON p.voter_id = v.id
        WHERE v.id NOT IN (SELECT voter_id FROM admin_profile)
        ORDER BY v.nickname_key
        """
    ).fetchall()
    return render_template("admin_users.html", voters=voters)


@app.route("/admin/users/<voter_id>/reset-password", methods=["GET", "POST"])
def admin_reset_password(voter_id):
    if not is_admin():
        abort(403, "请先登录管理员账户。")
    db = database()
    new_password = None
    if request.method == "GET":
        voter = db.execute(
            """
            SELECT nickname, auth_version FROM voters
            WHERE id = ? AND id NOT IN (SELECT voter_id FROM admin_profile)
            """,
            (voter_id,),
        ).fetchone()
        if not voter:
            abort(404)
    else:
        expected_version = request.form.get("auth_version", type=int)
        new_password = secrets.token_urlsafe(18)
        password_hash = generate_password_hash(new_password)
        with db:
            db.execute("BEGIN IMMEDIATE")
            voter = db.execute(
                """
                UPDATE voters SET password_hash = ?, auth_version = auth_version + 1
                WHERE id = ? AND auth_version = ? AND id NOT IN (SELECT voter_id FROM admin_profile)
                RETURNING nickname
                """,
                (password_hash, voter_id, expected_version),
            ).fetchone()
        if not voter:
            flash("此次重置未生效，请从用户列表重新操作。", "error")
            return redirect(url_for("admin_users"), code=303)
    return render_template("admin_reset_password.html", voter=voter, new_password=new_password)
