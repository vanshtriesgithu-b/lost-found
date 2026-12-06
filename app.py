import io
import os
import secrets
from datetime import date, timedelta

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps
from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

import db
from db import claims, items, reports, users
from matching import score

ON_VERCEL = bool(os.environ.get("VERCEL"))
if ON_VERCEL and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("Set SECRET_KEY in Vercel > Settings > Environment Variables")

app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get("SECRET_KEY", "local-dev-only"),
                  MAX_CONTENT_LENGTH=4 * 1024 * 1024,
                  SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=ON_VERCEL)
DOMAIN = os.environ.get("ALLOWED_DOMAIN", "srmist.edu.in")
CATEGORIES = ["Phone", "Laptop / Tablet", "Earphones", "Charger", "ID / Card", "Keys",
              "Wallet", "Bag", "Bottle", "Books / Notes", "Clothing", "Other"]
COLOURS = ["Black", "White", "Grey", "Blue", "Red", "Green", "Yellow", "Brown", "Pink", "Multi"]
# Change these to your campus's real places
LOCATIONS = ["Tech Park", "University Building", "Library", "Main Canteen", "Hostel",
             "Sports Ground", "Auditorium", "Bus Stop", "Other"]
EXPIRY_DAYS = 60
REPORT_LIMIT = 3
db.init()


def rows(query):
    with db.engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(query)]


def one(query):
    found = rows(query)
    return found[0] if found else None


def run(query):
    with db.engine.begin() as c:
        return c.execute(query)


def visible(query):
    """Only open, recent posts that have not been reported too often."""
    flagged = select(reports.c.item_id).group_by(reports.c.item_id).having(func.count() >= REPORT_LIMIT)
    return query.where(items.c.status == "open", items.c.id.not_in(flagged),
                       items.c.happened_on >= date.today() - timedelta(days=EXPIRY_DAYS))


# Everything except the photo bytes
FIELDS = [c for c in items.c if c.name != "photo"] + [items.c.photo.is_not(None).label("has_photo")]


@app.before_request
def load_user():
    uid = session.get("uid")
    g.user = one(select(users).where(users.c.id == uid)) if uid else None
    if request.method == "POST":
        token = session.get("csrf")
        if not token or request.form.get("csrf") != token:
            abort(400)


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return dict(csrf=session["csrf"], user=g.get("user"), categories=CATEGORIES,
                colours=COLOURS, locations=LOCATIONS, today=date.today().isoformat(), domain=DOMAIN)


def need_login():
    if not g.user:
        flash("Please log in first.")
        abort(redirect(url_for("login")))


def get_item(item_id):
    item = one(select(*FIELDS).where(items.c.id == item_id))
    if not item:
        abort(404)
    return item


@app.route("/")
def home():
    q = visible(select(*FIELDS))
    args = request.args
    if args.get("kind") in ("lost", "found"):
        q = q.where(items.c.kind == args["kind"])
    if args.get("category"):
        q = q.where(items.c.category == args["category"])
    if args.get("q"):
        term = args["q"].strip()
        q = q.where(or_(items.c.title.icontains(term, autoescape=True),
                        items.c.description.icontains(term, autoescape=True)))
    return render_template("index.html", items=rows(q.order_by(items.c.id.desc()).limit(60)))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:60]
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email.endswith("@" + DOMAIN) or len(password) < 8:
            flash(f"Use your name, an @{DOMAIN} email and a password of 8+ characters.")
        else:
            try:
                result = run(insert(users).values(name=name, email=email,
                                                  password_hash=generate_password_hash(password)))
                session.clear()
                session["uid"] = result.inserted_primary_key[0]
                return redirect(url_for("home"))
            except IntegrityError:
                flash("That email already has an account.")
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = one(select(users).where(users.c.email == request.form.get("email", "").strip().lower()))
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["uid"] = user["id"]
            return redirect(url_for("home"))
        flash("Wrong email or password.")
    return render_template("auth.html", mode="login")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


def compress(upload):
    """Shrink the photo and drop its metadata (including GPS location)."""
    image = ImageOps.exif_transpose(Image.open(upload.stream)).convert("RGB")
    image.thumbnail((800, 800))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=75)
    return out.getvalue()


@app.route("/new", methods=["GET", "POST"])
def new_item():
    need_login()
    if request.method == "POST":
        f = request.form
        try:
            data = dict(user_id=g.user["id"], kind=f["kind"], title=f["title"].strip()[:80],
                        category=f["category"], colour=f["colour"], location=f["location"],
                        happened_on=date.fromisoformat(f["happened_on"]),
                        description=f.get("description", "").strip()[:500],
                        secret=f["secret"].strip()[:200])
            valid = (data["kind"] in ("lost", "found") and data["title"] and data["secret"]
                     and data["category"] in CATEGORIES and data["colour"] in COLOURS
                     and data["location"] in LOCATIONS and data["happened_on"] <= date.today())
            if not valid:
                raise ValueError
            upload = request.files.get("photo")
            # No ID/card photos: they expose personal details
            if upload and upload.filename and data["category"] != "ID / Card":
                data["photo"] = compress(upload)
        except (KeyError, ValueError, OSError, Image.DecompressionBombError):
            flash("Please check the form. Photos must be JPG or PNG.")
        else:
            result = run(insert(items).values(**data))
            return redirect(url_for("view_item", item_id=result.inserted_primary_key[0]))
    return render_template("new.html")


@app.route("/item/<int:item_id>")
def view_item(item_id):
    item = get_item(item_id)
    mine = bool(g.user) and item["user_id"] == g.user["id"]
    matches, incoming, my_claim, contact = [], [], None, None
    if mine:
        other = "found" if item["kind"] == "lost" else "lost"
        for candidate in rows(visible(select(*FIELDS)).where(items.c.kind == other,
                                                            items.c.category == item["category"])):
            pair = (item, candidate) if item["kind"] == "lost" else (candidate, item)
            points = score(*pair)
            if points >= 50:
                matches.append((points, candidate))
        matches = sorted(matches, key=lambda m: m[0], reverse=True)[:5]
        incoming = rows(select(claims, users.c.name, users.c.email)
                        .join(users, users.c.id == claims.c.user_id).where(claims.c.item_id == item_id))
    elif g.user:
        my_claim = one(select(claims).where(claims.c.item_id == item_id, claims.c.user_id == g.user["id"]))
        if my_claim and my_claim["status"] == "approved":
            contact = one(select(users.c.name, users.c.email).where(users.c.id == item["user_id"]))
    return render_template("item.html", item=item, mine=mine, matches=matches,
                           incoming=incoming, my_claim=my_claim, contact=contact)


@app.route("/item/<int:item_id>/photo")
def photo(item_id):
    row = one(select(items.c.photo).where(items.c.id == item_id))
    if not row or not row["photo"]:
        abort(404)
    return Response(row["photo"], mimetype="image/jpeg")


@app.post("/item/<int:item_id>/claim")
def claim(item_id):
    need_login()
    item = get_item(item_id)
    message = request.form.get("message", "").strip()[:500]
    if item["user_id"] == g.user["id"] or item["status"] != "open" or not message:
        abort(400)
    try:
        run(insert(claims).values(item_id=item_id, user_id=g.user["id"], message=message))
        flash("Sent. The poster will check your answer.")
    except IntegrityError:
        flash("You already sent a request for this item.")
    return redirect(url_for("view_item", item_id=item_id))


@app.post("/claim/<int:claim_id>/<action>")
def decide(claim_id, action):
    need_login()
    row = one(select(claims.c.item_id).where(claims.c.id == claim_id))
    if not row or action not in ("approved", "rejected"):
        abort(404)
    if get_item(row["item_id"])["user_id"] != g.user["id"]:
        abort(403)
    run(update(claims).where(claims.c.id == claim_id).values(status=action))
    return redirect(url_for("view_item", item_id=row["item_id"]))


@app.post("/item/<int:item_id>/<action>")
def manage(item_id, action):
    need_login()
    item = get_item(item_id)
    if action == "report":
        try:
            run(insert(reports).values(item_id=item_id, user_id=g.user["id"]))
        except IntegrityError:
            pass
        flash("Thanks, reported.")
        return redirect(url_for("home"))
    if item["user_id"] != g.user["id"]:
        abort(403)
    if action == "resolve":
        run(update(items).where(items.c.id == item_id).values(status="resolved"))
        flash("Marked as returned.")
    elif action == "delete":
        run(delete(claims).where(claims.c.item_id == item_id))
        run(delete(reports).where(reports.c.item_id == item_id))
        run(delete(items).where(items.c.id == item_id))
    else:
        abort(404)
    return redirect(url_for("home"))


@app.route("/mine")
def mine():
    need_login()
    posts = rows(select(*FIELDS).where(items.c.user_id == g.user["id"]).order_by(items.c.id.desc()))
    sent = rows(select(items.c.id, items.c.title, claims.c.status)
                .join(items, items.c.id == claims.c.item_id).where(claims.c.user_id == g.user["id"]))
    return render_template("mine.html", items=posts, sent=sent)


if __name__ == "__main__":
    app.run(debug=True)
