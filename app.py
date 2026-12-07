"""JPL - Jagadishpur Premier League website (Flask)."""
import base64, hmac, json, os, secrets, sqlite3, threading, time, uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, Response, abort, flash, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
DATABASE_URL = os.environ.get("DATABASE_URL", "")
SQLITE_PATH = os.environ.get("SQLITE_PATH", os.path.join(BASE, "jpl.db"))
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
BD = timezone(timedelta(hours=6))

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    MAX_CONTENT_LENGTH=3 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)
LOCK = threading.RLock()


# ---------- storage: SQLite locally, Postgres when DATABASE_URL is set ----------
def query(sql, args=(), fetch=False):
    if DATABASE_URL:
        import psycopg2
        con = psycopg2.connect(DATABASE_URL)
        sql = sql.replace("?", "%s")
    else:
        con = sqlite3.connect(SQLITE_PATH, timeout=10)
    try:
        cur = con.cursor()
        cur.execute(sql, args)
        rows = cur.fetchall() if fetch else None
        con.commit()
        return rows
    finally:
        con.close()


query("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")

EMPTY = {"settings": {"name": "Jagadishpur Premier League", "short": "JPL",
                      "season": "8", "venue": "", "overs": 10, "banner": ""},
         "teams": [], "matches": [], "news": [], "sponsors": [], "comments": []}


def get(key, default):
    rows = query("SELECT v FROM kv WHERE k = ?", (key,), fetch=True)
    return json.loads(rows[0][0]) if rows else default


def put(key, value):
    query("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v",
          (key, json.dumps(value, ensure_ascii=False)))


def load():
    return get("site", json.loads(json.dumps(EMPTY)))


def save(data):
    put("site", data)


def new_id():
    return uuid.uuid4().hex[:10]


# ---------- cricket maths ----------
def to_int(value, default=0, low=0, high=9999):
    try:
        return max(low, min(high, int(str(value).strip())))
    except ValueError:
        return default


def balls(overs):
    """'7.3' overs -> 45 balls."""
    try:
        whole, _, part = str(overs).strip().partition(".")
        return max(0, int(whole or 0) * 6 + min(int(part[:1] or 0), 5))
    except ValueError:
        return 0


def points_table(data):
    full = to_int(data["settings"].get("overs"), 10, 1, 50) * 6
    table = {t["id"]: dict(team=t, p=0, w=0, l=0, t=0, pts=0, rf=0, bf=0, ra=0, bb=0)
             for t in data["teams"]}
    for m in data["matches"]:
        a, b = table.get(m["a"]), table.get(m["b"])
        if m["status"] != "done" or not m.get("league", True) or not a or not b:
            continue
        for row in (a, b):
            row["p"] += 1
        if m["winner"] in (m["a"], m["b"]):
            win, lose = (a, b) if m["winner"] == m["a"] else (b, a)
            win["w"] += 1
            win["pts"] += 2
            lose["l"] += 1
        else:  # tie or no result
            for row in (a, b):
                row["t"] += 1
                row["pts"] += 1
        if m["winner"] == "nr":
            continue  # no result never counts toward net run rate
        sa, sb = m["score"]["a"], m["score"]["b"]
        # a side bowled out is charged its full quota of overs
        ba = full if sa["wkts"] >= 10 else balls(sa["overs"])
        bb = full if sb["wkts"] >= 10 else balls(sb["overs"])
        if not ba or not bb:
            continue
        a["rf"] += sa["runs"]; a["bf"] += ba; a["ra"] += sb["runs"]; a["bb"] += bb
        b["rf"] += sb["runs"]; b["bf"] += bb; b["ra"] += sa["runs"]; b["bb"] += ba
    for r in table.values():
        r["nrr"] = ((r["rf"] * 6 / r["bf"]) if r["bf"] else 0) - ((r["ra"] * 6 / r["bb"]) if r["bb"] else 0)
    return sorted(table.values(), key=lambda r: (-r["pts"], -r["nrr"], r["team"]["name"]))


def lines(text):
    return [[c.strip() for c in line.split(",")] for line in (text or "").splitlines() if line.strip()]


# ---------- request helpers ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf", "")
        if not hmac.compare_digest(sent.encode(), session.get("csrf", "").encode()) or not sent:
            abort(400, "Form expired. Reload the page and try again.")


@app.context_processor
def inject():
    data = load()
    teams = {t["id"]: t for t in data["teams"]}
    return dict(site=data["settings"], teams=teams, csrf=csrf_token,
                is_admin=session.get("admin", False), lines=lines)


@app.template_filter("when")
def when(value):
    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError):
        return "সময় ঠিক হয়নি"


def admin_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapper


HITS = {}


def too_many(bucket, limit, seconds):
    now = time.time()
    key = (bucket, request.remote_addr)
    HITS[key] = [t for t in HITS.get(key, []) if now - t < seconds]
    if len(HITS[key]) >= limit:
        return True
    HITS[key].append(now)
    return False


def save_image(field):
    f = request.files.get(field)
    if not f or not f.filename:
        return ""
    raw = f.read()
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        mime = "image/png"
    elif raw[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        flash("শুধু PNG, JPG বা WEBP ছবি দিন।")
        return ""
    image_id = new_id()
    put("img:" + image_id, {"mime": mime, "data": base64.b64encode(raw).decode()})
    return image_id


def drop_image(image_id):
    if image_id:
        query("DELETE FROM kv WHERE k = ?", ("img:" + image_id,))


# ---------- public pages ----------
@app.route("/img/<image_id>")
def image(image_id):
    img = get("img:" + image_id, None)
    if not img:
        abort(404)
    return Response(base64.b64decode(img["data"]), mimetype=img["mime"],
                    headers={"Cache-Control": "public, max-age=31536000", "X-Content-Type-Options": "nosniff"})


@app.route("/")
def home():
    data = load()
    if not session.get("seen"):
        with LOCK:
            put("visits", get("visits", 0) + 1)
        session["seen"] = True
    ms = sorted(data["matches"], key=lambda m: m["date"])
    live = [m for m in ms if m["status"] == "live"]
    done = [m for m in ms if m["status"] == "done"]
    upcoming = [m for m in ms if m["status"] == "upcoming"]
    return render_template("home.html", live=live, latest=done[-1] if done else None,
                           nxt=upcoming[0] if upcoming else None, news=data["news"],
                           sponsors=data["sponsors"], visits=get("visits", 0),
                           refresh=bool(live))


@app.route("/fixture")
def fixture():
    return render_template("fixture.html", matches=sorted(load()["matches"], key=lambda m: m["date"]))


@app.route("/scorecard")
def scorecards():
    ms = [m for m in load()["matches"] if m["status"] != "upcoming"]
    ms.sort(key=lambda m: (m["status"] == "live", m["date"]), reverse=True)
    return render_template("scorecards.html", matches=ms)


@app.route("/match/<match_id>")
def match(match_id):
    m = next((m for m in load()["matches"] if m["id"] == match_id), None) or abort(404)
    return render_template("match.html", m=m, refresh=m["status"] == "live")


@app.route("/team")
def team():
    return render_template("team.html")


@app.route("/points")
def points():
    return render_template("points.html", table=points_table(load()))


@app.route("/comments", methods=["GET", "POST"])
def comments():
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:40]
        text = request.form.get("text", "").strip()[:500]
        if not name or not text:
            flash("নাম আর মন্তব্য দুটোই লিখুন।")
        elif too_many("comment", 3, 60):
            flash("একটু পরে আবার চেষ্টা করুন।")
        else:
            with LOCK:
                data = load()
                data["comments"].insert(0, {"id": new_id(), "name": name, "text": text,
                                            "at": datetime.now(BD).isoformat(timespec="minutes")})
                data["comments"] = data["comments"][:300]
                save(data)
        return redirect(url_for("comments"))
    return render_template("comments.html", comments=load()["comments"])


# ---------- admin ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if too_many("login", 5, 300):
            flash("অনেকবার ভুল হয়েছে। ৫ মিনিট পরে চেষ্টা করুন।")
        elif ADMIN_PASSWORD and hmac.compare_digest(request.form.get("password", "").encode(),
                                                    ADMIN_PASSWORD.encode()):
            session.clear()
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("admin"))
        else:
            flash("পাসওয়ার্ড ভুল।" if ADMIN_PASSWORD else "সার্ভারে ADMIN_PASSWORD সেট করা হয়নি।")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@admin_only
def admin():
    data = load()
    return render_template("admin.html", data=data,
                           matches=sorted(data["matches"], key=lambda m: m["date"]))


@app.route("/admin/<action>", methods=["POST"])
@admin_only
def admin_action(action):
    form = request.form
    val = lambda k, n=100: form.get(k, "").strip()[:n]
    with LOCK:
        data = load()
        s = data["settings"]
        if action == "settings":
            for k in ("name", "short", "season", "venue"):
                s[k] = val(k)
            s["overs"] = to_int(form.get("overs"), 10, 1, 50)
            banner = save_image("banner")
            if banner:
                drop_image(s.get("banner"))
                s["banner"] = banner
        elif action == "team":
            t = next((t for t in data["teams"] if t["id"] == form.get("id")), None)
            if not val("name"):
                flash("দলের নাম দিন।")
                return redirect(url_for("admin"))
            if not t:
                t = {"id": new_id(), "logo": ""}
                data["teams"].append(t)
            t.update(name=val("name"), owner=val("owner"), captain=val("captain"),
                     players=val("players", 3000))
            logo = save_image("logo")
            if logo:
                drop_image(t["logo"])
                t["logo"] = logo
        elif action == "match":
            a, b = form.get("a"), form.get("b")
            ids = {t["id"] for t in data["teams"]}
            if a == b or a not in ids or b not in ids:
                flash("দুটো আলাদা দল বেছে নিন।")
                return redirect(url_for("admin"))
            data["matches"].append({
                "id": new_id(), "a": a, "b": b, "date": val("date"), "title": val("title"),
                "league": bool(form.get("league")), "status": "upcoming", "winner": "",
                "result": "", "motm": "", "card": {},
                "score": {k: {"runs": 0, "wkts": 0, "overs": "0"} for k in "ab"}})
        elif action == "score":
            m = next((m for m in data["matches"] if m["id"] == form.get("id")), None) or abort(404)
            status, winner = form.get("status"), form.get("winner", "")
            if status not in ("upcoming", "live", "done"):
                abort(400)
            if status == "done" and winner not in (m["a"], m["b"], "tie", "nr"):
                flash("ম্যাচ শেষ করতে হলে ফলাফল (বিজয়ী / টাই / পরিত্যক্ত) বেছে নিন।")
                return redirect(url_for("edit_match", match_id=m["id"]))
            m.update(status=status, winner=winner, date=val("date"), title=val("title"),
                     result=val("result", 200), motm=val("motm"), league=bool(form.get("league")))
            for k in "ab":
                m["score"][k] = {"runs": to_int(form.get(k + "_runs")),
                                 "wkts": to_int(form.get(k + "_wkts"), high=10),
                                 "overs": val(k + "_overs", 5) or "0"}
                m["card"][k] = {"bat": val(k + "_bat", 3000), "bowl": val(k + "_bowl", 3000)}
            save(data)
            flash("স্কোর সেভ হয়েছে।")
            return redirect(url_for("edit_match", match_id=m["id"]))
        elif action == "news":
            if val("title"):
                data["news"].insert(0, {"id": new_id(), "title": val("title", 150), "text": val("text", 2000),
                                        "at": datetime.now(BD).isoformat(timespec="minutes")})
        elif action == "sponsor":
            logo = save_image("logo")
            if logo:
                data["sponsors"].append({"id": new_id(), "name": val("name"), "logo": logo})
        elif action == "delete":
            kind, item_id = form.get("kind"), form.get("id")
            if kind not in ("teams", "matches", "news", "sponsors", "comments"):
                abort(400)
            if kind == "teams" and any(item_id in (m["a"], m["b"]) for m in data["matches"]):
                flash("এই দলের ম্যাচ আছে। আগে ম্যাচগুলো মুছুন।")
                return redirect(url_for("admin"))
            for item in data[kind]:
                if item["id"] == item_id:
                    drop_image(item.get("logo"))
            data[kind] = [i for i in data[kind] if i["id"] != item_id]
        else:
            abort(404)
        save(data)
    flash("সেভ হয়েছে।")
    return redirect(url_for("admin"))


@app.route("/admin/match/<match_id>")
@admin_only
def edit_match(match_id):
    m = next((m for m in load()["matches"] if m["id"] == match_id), None) or abort(404)
    return render_template("edit_match.html", m=m)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
