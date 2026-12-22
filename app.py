from flask import Flask, request, jsonify, session, send_from_directory, redirect
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, generate_csrf
from datetime import datetime, timedelta
from functools import wraps
from sqlalchemy import event, text
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import os
import uuid
import json
from io import BytesIO
try:
    from PIL import Image, ImageOps
except Exception:
    Image = None

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///app.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}

app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "CHANGE_ME_TO_RANDOM_STRING_1234567890")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["WTF_CSRF_ENABLED"] = True
app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024

UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "static", "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp"}

db = SQLAlchemy(app)
csrf = CSRFProtect(app)

SPHERES = [
    "Маникюр", "Педикюр", "Ресницы", "Брови", "Макияж",
    "Парикмахер мужской", "Парикмахер женский", "Косметолог",
    "Тату", "Массаж", "Эпиляция", "Депиляция",
]


# ---------- УТИЛИТЫ ----------

def format_duration(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h} ч {m} мин"
    if h:
        return f"{h} ч"
    return f"{m} мин"


def format_price(p: int, p_max) -> str:
    if p_max and p_max != p:
        return f"{p} – {p_max} ₽"
    return f"{p} ₽"


def digits_only(s: str) -> str:
    return "".join(ch for ch in (s or "") if ch.isdigit())


def normalize_phone(phone: str) -> str:
    d = digits_only(phone)
    if not d:
        return ""
    if d.startswith("8"):
        d = "7" + d[1:]
    elif not d.startswith("7"):
        d = "7" + d
    if len(d) > 11:
        d = d[:11]
    return "+" + d


def valid_phone(phone: str) -> bool:
    n = normalize_phone(phone)
    return n.startswith("+7") and len(digits_only(n)) == 11


def hash_password(pw: str) -> str:
    return generate_password_hash(pw)


def check_password(pw: str, pw_hash: str) -> bool:
    return check_password_hash(pw_hash, pw)


def make_slug(name: str) -> str:
    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    s = "".join(translit.get(ch.lower(), ch.lower()) for ch in name if ch.isalnum() or ch == " ")
    s = "-".join(s.split())
    s = "".join(ch for ch in s if ch.isalnum() or ch == "-")
    return s or "master"


def unique_slug(base: str) -> str:
    s = make_slug(base)
    candidate = s
    i = 2
    while User.query.filter_by(slug=candidate).first():
        candidate = f"{s}{i}"
        i += 1
    return candidate


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXT


def save_upload(file):
    """Normalize user images once: WebP, bounded dimensions and quality."""
    if not file or not file.filename or not allowed_file(file.filename):
        return None
    name = f"{uuid.uuid4().hex}.webp"
    target = os.path.join(UPLOAD_DIR, name)
    try:
        if Image is not None:
            image = Image.open(file.stream)
            image = ImageOps.exif_transpose(image)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "transparency" in image.info else "RGB")
            image.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            if image.mode == "RGBA":
                image.save(target, "WEBP", quality=80, method=6)
            else:
                image.convert("RGB").save(target, "WEBP", quality=82, method=6)
        else:
            ext = file.filename.rsplit(".", 1)[1].lower()
            name = f"{uuid.uuid4().hex}.{ext}"
            target = os.path.join(UPLOAD_DIR, name)
            file.save(target)
    except Exception:
        return None
    return f"/static/uploads/{name}"


# ---------- МОДЕЛИ ----------

appointment_services = db.Table(
    "appointment_services",
    db.Column("appointment_id", db.Integer, db.ForeignKey("appointment.id"), primary_key=True),
    db.Column("service_id", db.Integer, db.ForeignKey("service.id"), primary_key=True),
    
)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    settings_json = db.Column(db.Text, default="{}")
    phone = db.Column(db.String(30), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    is_master = db.Column(db.Boolean, default=False, index=True)
    is_client = db.Column(db.Boolean, default=True, index=True)
    first_name = db.Column(db.String(50), default="")
    last_name = db.Column(db.String(50), default="")
    avatar = db.Column(db.String(300), default="")
    salon_name = db.Column(db.String(100), default="")
    slug = db.Column(db.String(60), unique=True, nullable=True, index=True)
    sphere = db.Column(db.String(300), default="")
    bio = db.Column(db.String(500), default="")
    address = db.Column(db.String(300), default="")
    contacts = db.Column(db.String(300), default="")
    remind_days = db.Column(db.Integer, default=14)
    lost_days = db.Column(db.Integer, default=30)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def spheres_list(self):
        return [s.strip() for s in (self.sphere or "").split(",") if s.strip()]

    def to_dict(self):
        return {
            "id": self.id,
            "phone": self.phone,
            "is_master": self.is_master,
            "is_client": self.is_client,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "avatar": self.avatar,
            "salon_name": self.salon_name,
            "slug": self.slug,
            "sphere": self.spheres_list(),
            "bio": self.bio,
            "address": self.address,
            "contacts": self.contacts,
            "remind_days": self.remind_days,
            "lost_days": self.lost_days,
        }


class ClientLink(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    comment = db.Column(db.String(500), default="")
    is_removed = db.Column(db.Boolean, default=False, index=True)
    __table_args__ = (
        db.UniqueConstraint("client_id", "master_id", name="uq_client_master"),
    )


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    text = db.Column(db.String(500), nullable=False)
    category = db.Column(db.String(30), nullable=False, default="general", index=True)
    target_url = db.Column(db.String(500), nullable=False, default="/cabinet")
    is_read = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {"id": self.id, "text": self.text, "category": self.category or "general",
                "target_url": self.target_url or "/cabinet", "is_read": self.is_read,
                "created": self.created_at.isoformat()}


class Review(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False, default=5)
    text = db.Column(db.String(1000), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        a = User.query.get(self.author_id)
        return {
            "id": self.id,
            "rating": self.rating,
            "text": self.text,
            "created": self.created_at.isoformat(),
            "author_name": f"{a.first_name} {a.last_name}" if a else "Клиент",
        }


class Portfolio(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    image = db.Column(db.String(300), nullable=False)
    caption = db.Column(db.String(300), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {"id": self.id, "image": self.image, "caption": self.caption,
                "created": self.created_at.isoformat()}


class Service(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(300), default="")
    price = db.Column(db.Integer, nullable=False)
    price_max = db.Column(db.Integer, nullable=True)
    duration = db.Column(db.Integer, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "price": self.price,
            "price_max": self.price_max,
            "duration": self.duration,
            "duration_text": format_duration(self.duration),
            "price_text": format_price(self.price, self.price_max),
        }


class WorkDay(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    __table_args__ = (
        db.UniqueConstraint("master_id", "date", name="uq_workday_master_date"),
    )

    def to_dict(self):
        return {"id": self.id, "date": self.date.isoformat(),
                "start_time": self.start_time.strftime("%H:%M"),
                "end_time": self.end_time.strftime("%H:%M")}


class Slot(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    work_day_id = db.Column(db.Integer, db.ForeignKey("work_day.id"), nullable=False, index=True)
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    end_time = db.Column(db.DateTime, nullable=False)
    is_booked = db.Column(db.Boolean, default=False, index=True)

    def to_dict(self):
        return {"id": self.id, "start": self.start_time.isoformat(),
                "end": self.end_time.isoformat(), "is_booked": self.is_booked}


class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    client_name = db.Column(db.String(100), nullable=False)
    client_phone = db.Column(db.String(30))
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    end_time = db.Column(db.DateTime, nullable=False, index=True)
    total_price = db.Column(db.Integer, nullable=False)
    total_duration = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="pending", index=True)
    client_photo = db.Column(db.String(300), default="")
    services = db.relationship("Service", secondary=appointment_services, lazy="selectin")

    def to_dict(self, short=False):
        base = {
            "id": self.id, "master_id": self.master_id, "client_id": self.client_id,
            "client_name": self.client_name, "client_phone": self.client_phone,
            "start": self.start_time.isoformat(), "end": self.end_time.isoformat(),
            "total_price": self.total_price, "total_duration": self.total_duration,
            "status": self.status, "client_photo": self.client_photo,
        }
        base["services"] = (
    [{"id": s.id, "name": s.name, "description": s.description,
      "duration": s.duration, "price": s.price,
      "duration_text": format_duration(s.duration),
      "price_text": format_price(s.price, s.price_max)} for s in self.services]
    if short else [s.to_dict() for s in self.services]
)
        return base


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    text = db.Column(db.String(1000), default="")
    image = db.Column(db.String(300), default="")
    is_read = db.Column(db.Boolean, default=False, index=True)
    delivered_at = db.Column(db.DateTime, nullable=True)
    read_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {"id": self.id, "master_id": self.master_id, "client_id": self.client_id,
                "sender_id": self.sender_id, "text": self.text, "image": self.image,
                "is_read": self.is_read,
                "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
                "read_at": self.read_at.isoformat() if self.read_at else None,
                "created": self.created_at.isoformat()}


def enable_wal():
    @event.listens_for(db.engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


# ---------- СЕССИЯ ----------

def current_user():
    uid = session.get("user_id")
    return User.query.get(uid) if uid else None


def master_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = current_user()
        if not u or not u.is_master:
            return jsonify({"error": "Нужно войти как мастер"}), 401
        return f(*args, **kwargs)
    return wrapper


def client_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = current_user()
        if not u or not u.is_client:
            return jsonify({"error": "Нужно войти как клиент"}), 401
        return f(*args, **kwargs)
    return wrapper


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user():
            return jsonify({"error": "Нужно войти"}), 401
        return f(*args, **kwargs)
    return wrapper


def ensure_link(client_id, master_id):
    if client_id == master_id:
        return None
    link = ClientLink.query.filter_by(client_id=client_id, master_id=master_id).first()
    if not link:
        link = ClientLink(client_id=client_id, master_id=master_id, is_removed=False)
        db.session.add(link)
        db.session.commit()
    elif link.is_removed:
        link.is_removed = False
        db.session.commit()
    return link


# ---------- CSRF ----------

@app.route("/api/csrf-token")
def csrf_token():
    return jsonify({"csrf_token": generate_csrf()})


# ---------- АВТОРИЗАЦИЯ ----------

@app.route("/api/auth/register", methods=["POST"])
def auth_register():
    data = request.get_json() or {}
    password = (data.get("password") or "").strip()
    if len(password) < 6:
        return jsonify({"error": "Пароль — минимум 6 символов"}), 400
    first_name = (data.get("first_name") or "").strip()
    last_name = (data.get("last_name") or "").strip()
    phone = normalize_phone(data.get("phone") or "")
    if not valid_phone(phone):
        return jsonify({"error": "Телефон должен быть +7 и 11 цифр"}), 400
    if User.query.filter_by(phone=phone).first():
        return jsonify({"error": "Телефон уже занят"}), 409
    want_master = bool(data.get("is_master"))
    want_client = bool(data.get("is_client", True)) or not want_master

    u = User(phone=phone, password_hash=hash_password(password),
             first_name=first_name, last_name=last_name,
             is_master=want_master, is_client=want_client)
    if want_master:
        salon_name = (data.get("salon_name") or "").strip() or f"{first_name} {last_name}".strip()
        sphere = data.get("sphere") or []
        sphere = ",".join(s for s in sphere if s in SPHERES) if isinstance(sphere, list) else ""
        u.salon_name = salon_name
        u.slug = unique_slug(salon_name)
        u.sphere = sphere
        u.bio = (data.get("bio") or "").strip()[:500]
    db.session.add(u)
    db.session.commit()
    session.clear()
    session.permanent = True
    session["user_id"] = u.id
    return jsonify(u.to_dict()), 201


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json() or {}
    password = (data.get("password") or "").strip()
    phone = normalize_phone(data.get("phone") or "")
    u = User.query.filter_by(phone=phone).first()
    if not u or not check_password(password, u.password_hash):
        return jsonify({"error": "Неверный телефон или пароль"}), 401
    session.clear()
    session.permanent = True
    session["user_id"] = u.id
    return jsonify({"found": True, "user": u.to_dict()})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    session.pop("user_id", None)
    return jsonify({"ok": True})


@app.route("/api/auth/me", methods=["GET"])
def auth_me():
    u = current_user()
    if not u:
        return jsonify({"error": "Не авторизован"}), 401
    return jsonify(u.to_dict())


# ---------- ПРОФИЛЬ / СТАТЬ МАСТЕРОМ ----------

@app.route("/api/profile", methods=["POST"])
@login_required
def update_profile():
    u = current_user()
    data = request.get_json() or {}
    if data.get("first_name") is not None:
        u.first_name = str(data["first_name"]).strip()[:50]
    if data.get("last_name") is not None:
        u.last_name = str(data["last_name"]).strip()[:50]
    if data.get("password"):
        pw = str(data["password"]).strip()
        if len(pw) < 6:
            return jsonify({"error": "Пароль — минимум 6 символов"}), 400
        u.password_hash = hash_password(pw)
    db.session.commit()
    return jsonify(u.to_dict())


@app.route("/api/master/become", methods=["POST"])
@login_required
def become_master():
    u = current_user()
    if u.is_master:
        return jsonify({"error": "Уже мастер"}), 400
    data = request.get_json() or {}
    salon_name = (data.get("salon_name") or "").strip() or f"{u.first_name} {u.last_name}".strip() or "Мастер"
    sphere = data.get("sphere") or []
    sphere = ",".join(s for s in sphere if s in SPHERES) if isinstance(sphere, list) else ""
    u.is_master = True
    u.salon_name = salon_name
    u.slug = unique_slug(salon_name)
    u.sphere = sphere
    u.bio = (data.get("bio") or "").strip()[:500]
    db.session.commit()
    return jsonify(u.to_dict())


@app.route("/api/master/profile", methods=["POST"])
@master_required
def update_master_profile():
    m = current_user()
    data = request.get_json() or {}
    if data.get("salon_name"):
        m.salon_name = str(data["salon_name"]).strip()[:100]
    if data.get("first_name") is not None:
        m.first_name = str(data["first_name"]).strip()[:50]
    if data.get("last_name") is not None:
        m.last_name = str(data["last_name"]).strip()[:50]
    if data.get("bio") is not None:
        m.bio = str(data["bio"]).strip()[:500]
    if data.get("address") is not None:
        m.address = str(data["address"]).strip()[:300]
    if data.get("contacts") is not None:
        m.contacts = str(data["contacts"]).strip()[:300]
    sphere = data.get("sphere")
    if isinstance(sphere, list):
        m.sphere = ",".join(s for s in sphere if s in SPHERES)
    try:
        if data.get("remind_days") is not None:
            m.remind_days = max(1, int(data["remind_days"]))
        if data.get("lost_days") is not None:
            m.lost_days = max(m.remind_days + 1, int(data["lost_days"]))
    except (ValueError, TypeError):
        pass
    db.session.commit()
    return jsonify(m.to_dict())


@app.route("/api/upload/avatar", methods=["POST"])
@login_required
def upload_avatar():
    u = current_user()
    path = save_upload(request.files.get("file"))
    if not path:
        return jsonify({"error": "Только png/jpg/jpeg/webp"}), 400
    u.avatar = path
    db.session.commit()
    return jsonify({"avatar": u.avatar})


@app.route("/api/master/background", methods=["POST"])
@master_required
def upload_master_background():
    m = current_user()
    path = save_upload(request.files.get("file"))
    if not path:
        return jsonify({"error": "Не удалось обработать изображение. Поддерживаются PNG, JPG и WebP."}), 400
    try:
        settings = json.loads(m.settings_json or "{}")
    except Exception:
        settings = {}
    settings["background"] = path
    m.settings_json = json.dumps(settings, ensure_ascii=False)
    db.session.commit()
    return jsonify({"background": path})


@app.route("/static/uploads/<path:filename>")
def uploaded_file(filename):
    response = send_from_directory(UPLOAD_DIR, secure_filename(filename), max_age=60 * 60 * 24 * 30)
    response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
    return response


# ---------- ПОРТФОЛИО ----------

@app.route("/api/master/portfolio", methods=["GET"])
@login_required
def get_portfolio():
    u = current_user()
    master_slug = request.args.get("master_slug")
    if master_slug:
        m = User.query.filter_by(slug=master_slug, is_master=True).first()
        if not m:
            return jsonify([])
        return jsonify([p.to_dict() for p in Portfolio.query.filter_by(master_id=m.id).order_by(Portfolio.created_at.desc()).all()])
    if not u.is_master:
        return jsonify([])
    return jsonify([p.to_dict() for p in Portfolio.query.filter_by(master_id=u.id).order_by(Portfolio.created_at.desc()).all()])


@app.route("/api/master/portfolio", methods=["POST"])
@master_required
def add_portfolio():
    m = current_user()
    file = request.files.get("file")
    caption = (request.form.get("caption") or "").strip()[:300]
    path = save_upload(file)
    if not path:
        return jsonify({"error": "Только png/jpg/jpeg/webp"}), 400
    p = Portfolio(master_id=m.id, image=path, caption=caption)
    db.session.add(p)
    db.session.commit()
    return jsonify(p.to_dict()), 201


@app.route("/api/master/portfolio/<int:pid>", methods=["DELETE"])
@master_required
def del_portfolio(pid):
    m = current_user()
    p = Portfolio.query.filter_by(id=pid, master_id=m.id).first()
    if not p:
        return jsonify({"error": "Не найдено"}), 404
    db.session.delete(p)
    db.session.commit()
    return jsonify({"ok": True})


# ---------- УСЛУГИ ----------

@app.route("/api/services", methods=["GET"])
def get_services():
    master_slug = request.args.get("master_slug") or session.get("master_slug")
    if master_slug:
        m = User.query.filter_by(slug=master_slug, is_master=True).first()
        if not m:
            return jsonify([])
        return jsonify([s.to_dict() for s in Service.query.filter_by(master_id=m.id).order_by(Service.id).all()])
    u = current_user()
    if not u or not u.is_master:
        return jsonify([])
    return jsonify([s.to_dict() for s in Service.query.filter_by(master_id=u.id).order_by(Service.id).all()])


@app.route("/api/services", methods=["POST"])
@master_required
def add_service():
    m = current_user()
    data = request.get_json() or {}
    if not data.get("name") or data.get("price") is None or data.get("duration") is None:
        return jsonify({"error": "Нужны name, price, duration"}), 400
    try:
        price = int(data["price"])
        duration = int(data["duration"])
        price_max = int(data["price_max"]) if data.get("price_max") not in (None, "") else None
    except (ValueError, TypeError):
        return jsonify({"error": "Цена и длительность должны быть числами"}), 400
    if price < 0 or duration <= 0:
        return jsonify({"error": "Некорректные цена или длительность"}), 400
    s = Service(master_id=m.id, name=str(data["name"]).strip(),
                description=str(data.get("description", "")).strip(),
                price=price, price_max=price_max, duration=duration)
    db.session.add(s)
    db.session.commit()
    return jsonify(s.to_dict()), 201


@app.route("/api/services/<int:service_id>", methods=["DELETE"])
@master_required
def delete_service(service_id):
    m = current_user()
    s = Service.query.filter_by(id=service_id, master_id=m.id).first()
    if not s:
        return jsonify({"error": "Не найдено"}), 404
    used = db.session.execute(
        appointment_services.select().where(appointment_services.c.service_id == service_id)
    ).first()
    if used:
        return jsonify({"error": "Услуга используется в записях"}), 400
    db.session.delete(s)
    db.session.commit()
    return jsonify({"ok": True})
@app.route("/api/services/<int:service_id>", methods=["PUT"])
@master_required
def update_service(service_id):
    m = current_user()
    s = Service.query.filter_by(id=service_id, master_id=m.id).first()
    if not s:
        return jsonify({"error": "Не найдено"}), 404
    data = request.get_json() or {}
    if data.get("name") is not None:
        s.name = str(data["name"]).strip()[:100]
    if data.get("description") is not None:
        s.description = str(data["description"]).strip()[:300]
    if data.get("price") is not None:
        try:
            s.price = int(data["price"])
        except (ValueError, TypeError):
            return jsonify({"error": "Цена должна быть числом"}), 400
    if data.get("price_max") is not None:
        if data["price_max"] == "":
            s.price_max = None
        else:
            try:
                s.price_max = int(data["price_max"])
            except (ValueError, TypeError):
                return jsonify({"error": "Цена до должна быть числом"}), 400
    if data.get("duration") is not None:
        try:
            s.duration = int(data["duration"])
        except (ValueError, TypeError):
            return jsonify({"error": "Длительность должна быть числом"}), 400
    if s.price < 0 or s.duration <= 0:
        return jsonify({"error": "Некорректные цена или длительность"}), 400
    db.session.commit()
    return jsonify(s.to_dict())


# ---------- РАБОЧИЕ ДНИ / СЛОТЫ ----------

@app.route("/api/workdays", methods=["GET"])
def get_workdays():
    master_slug = request.args.get("master_slug") or session.get("master_slug")
    if master_slug:
        m = User.query.filter_by(slug=master_slug, is_master=True).first()
        if not m:
            return jsonify([])
        return jsonify([d.to_dict() for d in WorkDay.query.filter_by(master_id=m.id).order_by(WorkDay.date).all()])
    u = current_user()
    if not u or not u.is_master:
        return jsonify([])
    return jsonify([d.to_dict() for d in WorkDay.query.filter_by(master_id=u.id).order_by(WorkDay.date).all()])


@app.route("/api/workdays", methods=["POST"])
@master_required
def add_workday():
    m = current_user()
    data = request.get_json() or {}
    try:
        date = datetime.strptime(data["date"], "%Y-%m-%d").date()
    except (KeyError, ValueError):
        return jsonify({"error": "Нужна date"}), 400
    if date < datetime.now().date():
        return jsonify({"error": "Нельзя открыть прошедшую дату"}), 400
    if WorkDay.query.filter_by(master_id=m.id, date=date).first():
        return jsonify({"error": "День уже открыт"}), 400
    start = datetime.strptime(data.get("start_time", "06:00"), "%H:%M").time()
    end = datetime.strptime(data.get("end_time", "23:00"), "%H:%M").time()
    if end <= start:
        return jsonify({"error": "Конец дня должен быть позже начала"}), 400
    day = WorkDay(master_id=m.id, date=date, start_time=start, end_time=end)
    db.session.add(day)
    db.session.commit()
    return jsonify(day.to_dict()), 201


@app.route("/api/workdays/<int:day_id>", methods=["DELETE"])
@master_required
def delete_workday(day_id):
    m = current_user()
    day = WorkDay.query.filter_by(id=day_id, master_id=m.id).first()
    if not day:
        return jsonify({"error": "Не найдено"}), 404
    day_start = datetime.combine(day.date, day.start_time)
    day_end = datetime.combine(day.date, day.end_time)
    if Appointment.query.filter(Appointment.master_id == m.id,
                                Appointment.start_time >= day_start,
                                Appointment.start_time < day_end).first():
        return jsonify({"error": "На этот день есть записи"}), 400
    Slot.query.filter_by(work_day_id=day_id).delete()
    db.session.delete(day)
    db.session.commit()
    return jsonify({"ok": True})


def build_grid(day):
    step = 60
    current = datetime.combine(day.date, day.start_time)
    end_dt = datetime.combine(day.date, day.end_time)
    slots = Slot.query.filter_by(work_day_id=day.id).all()
    opened = {s.start_time.strftime("%H:%M"): s for s in slots}
    grid = []
    while current + timedelta(minutes=step) <= end_dt:
        t = current.strftime("%H:%M")
        s = opened.get(t)
        grid.append({"time": t, "slot_id": s.id if s else None,
                     "is_booked": s.is_booked if s else False})
        current += timedelta(minutes=step)
    return grid


@app.route("/api/workdays/grids", methods=["GET"])
@master_required
def all_workdays_grids():
    m = current_user()
    days = WorkDay.query.filter_by(master_id=m.id).order_by(WorkDay.date).all()
    return jsonify([{"date": d.date.isoformat(), "grid": build_grid(d)} for d in days])


@app.route("/api/slots", methods=["POST"])
@master_required
def add_slot():
    m = current_user()
    data = request.get_json() or {}
    try:
        date = datetime.strptime(data["date"], "%Y-%m-%d").date()
        time = datetime.strptime(data["time"], "%H:%M").time()
    except (KeyError, ValueError):
        return jsonify({"error": "Нужны date и time"}), 400
    day = WorkDay.query.filter_by(master_id=m.id, date=date).first()
    if not day:
        return jsonify({"error": "Сначала откройте день"}), 400
    start_dt = datetime.combine(date, time)
    if start_dt < datetime.combine(date, day.start_time) or start_dt >= datetime.combine(date, day.end_time):
        return jsonify({"error": "Время вне рабочего дня"}), 400
    if Slot.query.filter_by(start_time=start_dt).first():
        return jsonify({"error": "Слот уже есть"}), 400
    slot = Slot(work_day_id=day.id, start_time=start_dt,
                end_time=start_dt + timedelta(minutes=60))
    db.session.add(slot)
    db.session.commit()
    return jsonify(slot.to_dict()), 201


@app.route("/api/slots/<int:slot_id>", methods=["DELETE"])
@master_required
def delete_slot(slot_id):
    m = current_user()
    slot = Slot.query.get(slot_id)
    if not slot:
        return jsonify({"error": "Не найдено"}), 404
    day = WorkDay.query.filter_by(id=slot.work_day_id, master_id=m.id).first()
    if not day:
        return jsonify({"error": "Не найдено"}), 404
    if slot.is_booked:
        return jsonify({"error": "Слот занят"}), 400
    db.session.delete(slot)
    db.session.commit()
    return jsonify({"ok": True})


# ---------- ДОСТУПНЫЕ СТАРТЫ ----------

@app.route("/api/available-starts", methods=["GET"])
def available_starts():
    ids_str = request.args.get("service_ids", "")
    date_str = request.args.get("date")
    master_slug = request.args.get("master_slug") or session.get("master_slug")
    if not ids_str or not date_str:
        return jsonify({"error": "Нужны service_ids и date"}), 400
    m = User.query.filter_by(slug=master_slug, is_master=True).first() if master_slug else current_user()
    if not m or not m.is_master:
        return jsonify({"error": "Мастер не найден"}), 404
    try:
        ids = [int(x) for x in ids_str.split(",") if x.strip()]
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "Неверный формат"}), 400
    services = Service.query.filter(Service.master_id == m.id, Service.id.in_(ids)).all()
    if len(services) != len(ids):
        return jsonify({"error": "Услуга не найдена"}), 404
    total_duration = sum(s.duration for s in services)
    day = WorkDay.query.filter_by(master_id=m.id, date=d).first()
    if not day:
        return jsonify({"available": [], "total_duration": total_duration})
    day_end = datetime.combine(d, day.end_time)
    appts = Appointment.query.filter(
        Appointment.master_id == m.id,
        Appointment.start_time >= datetime.combine(d, datetime.min.time()),
        Appointment.start_time < datetime.combine(d, datetime.min.time()) + timedelta(days=1),
    ).all()
    slots = (Slot.query.join(WorkDay)
             .filter(WorkDay.master_id == m.id, WorkDay.date == d)
             .order_by(Slot.start_time).all())
    available = []
    for s in slots:
        if s.is_booked:
            continue
        start_dt = s.start_time
        end_dt = start_dt + timedelta(minutes=total_duration)
        if end_dt > day_end:
            continue
        if any(start_dt < a.end_time and end_dt > a.start_time for a in appts):
            continue
        available.append(start_dt.strftime("%H:%M"))
    return jsonify({"available": available, "total_duration": total_duration})


# ---------- ЗАПИСИ ----------

@app.route("/api/appointments", methods=["GET"])
@login_required
def get_appointments():
    u = current_user()
    as_role = request.args.get("as")
    if as_role == "master" or (u.is_master and not u.is_client):
        if not u.is_master:
            return jsonify({"error": "Нет доступа"}), 403
        return jsonify([a.to_dict(short=True) for a in Appointment.query
                        .filter(Appointment.master_id == u.id)
                        .filter(Appointment.status != "cancelled")
                        .order_by(Appointment.start_time).all()])
    if not u.is_client:
        return jsonify([])
    return jsonify([a.to_dict(short=True) for a in Appointment.query
                    .filter(Appointment.client_id == u.id)
                    .filter(Appointment.status != "cancelled")
                    .order_by(Appointment.start_time).all()])


@app.route("/api/appointments", methods=["POST"])
@client_required
def create_appointment():
    c = current_user()
    data = request.get_json() or {}
    try:
        service_ids = data["service_ids"]
        date_str = data["date"]
        start_str = data["start_time"]
    except KeyError:
        return jsonify({"error": "Нужны service_ids, date, start_time"}), 400
    master_slug = data.get("master_slug") or session.get("master_slug")
    master = User.query.filter_by(slug=master_slug, is_master=True).first() if master_slug else None
    if not master:
        return jsonify({"error": "Мастер не найден"}), 404
    if master.id == c.id:
        return jsonify({"error": "Нельзя записаться к самому себе"}), 400
    try:
        d = datetime.strptime(date_str, "%Y-%m-%d").date()
        start_dt = datetime.strptime(f"{date_str} {start_str}", "%Y-%m-%d %H:%M")
    except ValueError:
        return jsonify({"error": "Неверный формат даты/времени"}), 400
    if d < datetime.now().date():
        return jsonify({"error": "Нельзя записаться в прошлое"}), 400
    services = Service.query.filter(Service.master_id == master.id, Service.id.in_(service_ids)).all()
    if len(services) != len(service_ids):
        return jsonify({"error": "Услуга не найдена"}), 404
    total_duration = sum(s.duration for s in services)
    total_price = sum(s.price for s in services)
    end_dt = start_dt + timedelta(minutes=total_duration)
    day = WorkDay.query.filter_by(master_id=master.id, date=d).first()
    if not day:
        return jsonify({"error": "День не открыт"}), 400
    if end_dt > datetime.combine(d, day.end_time):
        return jsonify({"error": "Услуга не помещается в рабочий день"}), 400
    day_slots = {slot.start_time: slot for slot in Slot.query.filter_by(work_day_id=day.id).all()}
    start_slot = day_slots.get(start_dt)
    if not start_slot:
        return jsonify({"error": "Нет слота на это время"}), 400
    if start_slot.is_booked:
        return jsonify({"error": "Это время уже занято"}), 409
    conflict = Appointment.query.filter(
        Appointment.master_id == master.id,
        Appointment.start_time < end_dt,
        Appointment.end_time > start_dt,
    ).first()
    if conflict:
        return jsonify({"error": "Пересекается с существующей записью"}), 409
    ensure_link(c.id, master.id)
    appt = Appointment(master_id=master.id, client_id=c.id,
                       client_name=f"{c.first_name} {c.last_name}",
                       client_phone=c.phone, start_time=start_dt, end_time=end_dt,
                       total_price=total_price, total_duration=total_duration, status="pending")
    appt.services = services
    db.session.add(appt)
    step = 60
    cur = start_dt
    while cur < end_dt:
        slot = day_slots.get(cur)
        if slot:
            slot.is_booked = True
        else:
            slot = Slot(work_day_id=day.id, start_time=cur,
                        end_time=cur + timedelta(minutes=step), is_booked=True)
            db.session.add(slot)
            day_slots[cur] = slot
        cur += timedelta(minutes=step)
    db.session.add(Notification(
        user_id=master.id,
        text=f"Новая запись от {c.first_name} {c.last_name} на {start_dt.strftime('%d.%m.%Y в %H:%M')}",
        category="appointment", target_url="/cabinet?tab=appts"
    ))
    db.session.commit()
    return jsonify(appt.to_dict(short=True)), 201


@app.route("/api/appointments/<int:appt_id>/confirm", methods=["POST"])
@master_required
def confirm_appointment(appt_id):
    m = current_user()
    appt = Appointment.query.filter_by(id=appt_id, master_id=m.id).first()
    if not appt:
        return jsonify({"error": "Не найдено"}), 404
    if appt.status == "cancelled":
        return jsonify({"error": "Запись отменена"}), 400
    appt.status = "confirmed"
    db.session.add(Notification(
        user_id=appt.client_id,
        text=f"Мастер подтвердил вашу запись на {appt.start_time.strftime('%d.%m.%Y в %H:%M')}",
        category="appointment", target_url="/cabinet?tab=my"
    ))
    db.session.commit()
    return jsonify(appt.to_dict(short=True))


@app.route("/api/appointments/<int:appt_id>/photo", methods=["POST"])
@login_required
def appointment_photo(appt_id):
    u = current_user()
    appt = Appointment.query.get(appt_id)
    if not appt:
        return jsonify({"error": "Не найдено"}), 404
    if u.id not in (appt.client_id, appt.master_id):
        return jsonify({"error": "Нет доступа"}), 403
    path = save_upload(request.files.get("file"))
    if not path:
        return jsonify({"error": "Только png/jpg/jpeg/webp"}), 400
    appt.client_photo = path
    db.session.commit()
    return jsonify({"client_photo": appt.client_photo})


@app.route("/api/appointments/<int:appt_id>", methods=["DELETE"])
@login_required
def delete_appointment(appt_id):
    u = current_user()
    appt = Appointment.query.get(appt_id)
    if not appt:
        return jsonify({"error": "Не найдено"}), 404
    if u.id not in (appt.master_id, appt.client_id):
        return jsonify({"error": "Нет доступа"}), 403
    slots = Slot.query.filter(Slot.start_time >= appt.start_time,
                              Slot.start_time < appt.end_time).all()
    for s in slots:
        s.is_booked = False
    appt.status = "cancelled"
    db.session.commit()
    date_s = appt.start_time.strftime("%d.%m.%Y в %H:%M")
    if u.id == appt.master_id and appt.client_id:
        db.session.add(Notification(user_id=appt.client_id,
                                    text=f"Мастер отменил вашу запись на {date_s}",
                                    category="appointment", target_url="/cabinet?tab=my"))
    elif u.id == appt.client_id and appt.master_id:
        db.session.add(Notification(user_id=appt.master_id,
                                    text=f"Клиент {appt.client_name} отменил запись на {date_s}",
                                    category="appointment", target_url="/cabinet?tab=appts"))
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/appointments/pending-count", methods=["GET"])
@master_required
def pending_appointment_count():
    m = current_user()
    count = Appointment.query.filter_by(master_id=m.id, status="pending").count()
    return jsonify({"count": count})


# ---------- КЛИЕНТ: СТУДИИ / УВЕДОМЛЕНИЯ ----------

@app.route("/api/clients/studios", methods=["GET"])
@client_required
def client_studios():
    c = current_user()
    links = ClientLink.query.filter_by(client_id=c.id, is_removed=False).all()
    result = []
    for link in links:
        t = User.query.get(link.master_id)
        if not t:
            continue
        d = t.to_dict()
        d["comment"] = link.comment
        result.append(d)
    return jsonify(result)


@app.route("/api/clients/studios/<int:master_id>", methods=["DELETE"])
@client_required
def remove_client_studio(master_id):
    c = current_user()
    link = ClientLink.query.filter_by(client_id=c.id, master_id=master_id).first()
    if link:
        link.is_removed = True
        db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/clients/notifications", methods=["GET"])
@client_required
def client_notifications():
    c = current_user()
    cutoff = datetime.utcnow() - timedelta(days=3)
    notes = Notification.query.filter(Notification.user_id == c.id,
                                       Notification.created_at >= cutoff).order_by(Notification.created_at.desc()).all()
    return jsonify([n.to_dict() for n in notes])


@app.route("/api/clients/notifications/<int:note_id>/read", methods=["POST"])
@client_required
def read_notification(note_id):
    c = current_user()
    n = Notification.query.filter_by(id=note_id, user_id=c.id).first()
    if n:
        n.is_read = True
        db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/notifications", methods=["GET"])
@login_required
def all_notifications():
    u = current_user()
    cutoff = datetime.utcnow() - timedelta(days=3)
    # Удаляем только просроченные уведомления, не затрагивая записи и историю чатов.
    Notification.query.filter(
    Notification.user_id == u.id,
    Notification.created_at < cutoff
).delete(synchronize_session=False)
    db.session.commit()
    notes = (Notification.query.filter(
                Notification.user_id == u.id,
                Notification.created_at >= cutoff
             ).order_by(Notification.created_at.desc()).limit(100).all())
    return jsonify([n.to_dict() for n in notes])


@app.route("/api/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    u = current_user()
    Notification.query.filter_by(user_id=u.id, is_read=False).update(
        {Notification.is_read: True}, synchronize_session=False)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/notifications/<int:note_id>/read", methods=["POST"])
@login_required
def mark_notification_read(note_id):
    u = current_user()
    note = Notification.query.filter_by(id=note_id, user_id=u.id).first()
    if note and not note.is_read:
        note.is_read = True
        db.session.commit()
    return jsonify({"ok": True})


# ---------- КЛИЕНТЫ МАСТЕРА / СТАТИСТИКА ----------

@app.route("/api/master/clients", methods=["GET"])
@master_required
def master_clients():
    m = current_user()
    links = ClientLink.query.filter_by(master_id=m.id, is_removed=False).all()
    res = []
    for link in links:
        c = User.query.get(link.client_id)
        if c:
            d = c.to_dict()
            d["comment"] = link.comment
            res.append(d)
    return jsonify(res)


@app.route("/api/master/clients/<int:client_id>/comment", methods=["POST"])
@master_required
def set_client_comment(client_id):
    m = current_user()
    link = ensure_link(client_id, m.id)
    if not link:
        return jsonify({"error": "Нельзя комментировать самого себя"}), 400
    data = request.get_json() or {}
    link.comment = str(data.get("comment", ""))[:500]
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/master/client_stats", methods=["GET"])
@master_required
def master_client_stats():
    m = current_user()
    now = datetime.now()
    links = ClientLink.query.filter_by(master_id=m.id).all()
    remind, lost, removed = [], [], []
    for link in links:
        c = User.query.get(link.client_id)
        if not c or c.id == m.id:
            continue
        if link.is_removed:
            removed.append({"client_id": c.id, "name": f"{c.first_name} {c.last_name}",
                            "phone": c.phone, "comment": link.comment})
            continue
        last = (Appointment.query
                .filter_by(master_id=m.id, client_id=c.id, status="confirmed")
                .filter(Appointment.end_time <= now)
                .order_by(Appointment.end_time.desc()).first())
        if not last:
            continue
        days = (now - last.end_time).days
        item = {"client_id": c.id, "name": f"{c.first_name} {c.last_name}",
                "phone": c.phone, "last_visit": last.end_time.isoformat(),
                "days": days, "comment": link.comment}
        if days >= m.lost_days:
            lost.append(item)
        elif days >= m.remind_days:
            remind.append(item)
    return jsonify({"remind_days": m.remind_days, "lost_days": m.lost_days,
                    "remind": remind, "lost": lost, "removed": removed})


# ---------- ОТЗЫВЫ ----------

@app.route("/api/reviews", methods=["POST"])
@client_required
def add_review():
    c = current_user()
    data = request.get_json() or {}
    master_id = data.get("master_id")
    text = str(data.get("text", "")).strip()[:1000]
    rating = data.get("rating", 5)
    try:
        rating = max(1, min(5, int(rating)))
    except (ValueError, TypeError):
        rating = 5
    if not master_id or not text:
        return jsonify({"error": "Нужны master_id и text"}), 400
    r = Review(author_id=c.id, master_id=int(master_id), rating=rating, text=text)
    db.session.add(r)
    db.session.commit()
    return jsonify(r.to_dict()), 201


@app.route("/api/reviews/<int:master_id>", methods=["GET"])
def get_reviews(master_id):
    reviews = Review.query.filter_by(master_id=master_id).order_by(Review.created_at.desc()).all()
    return jsonify([r.to_dict() for r in reviews])


# ---------- ЧАТ ----------

@app.route("/api/chat/<int:other_id>", methods=["GET"])
@login_required
def get_chat(other_id):
    u = current_user()
    other = User.query.get(other_id)
    if not other:
        return jsonify({"error": "Пользователь не найден"}), 404
    if u.is_master and other.is_client:
        master_id, client_id = u.id, other.id
    elif u.is_client and other.is_master:
        master_id, client_id = other.id, u.id
    else:
        return jsonify({"error": "Чат возможен только между мастером и клиентом"}), 400
    try:
        after_id = max(0, int(request.args.get("after_id", 0)))
    except (TypeError, ValueError):
        after_id = 0
    base = Message.query.filter_by(master_id=master_id, client_id=client_id)
    # Новые сообщения собеседника плюс последние исходящие сообщения: так
    # отправитель получает обновление статуса доставки/прочтения при опросе чата.
    from sqlalchemy import or_, func
    latest_outgoing = db.session.query(func.max(Message.id)).filter_by(
        master_id=master_id, client_id=client_id, sender_id=u.id).scalar() or 0
    status_floor = max(0, latest_outgoing - 30)
    if after_id:
        query = base.filter(or_(Message.id > after_id,
                                (Message.sender_id == u.id) & (Message.id >= status_floor)))
    else:
        query = base
    msgs = query.order_by(Message.id).all()
    changed = False
    now = datetime.utcnow()
    for msg in msgs:
        if msg.sender_id != u.id and msg.delivered_at is None:
            msg.delivered_at = now
            changed = True
    if changed:
        db.session.commit()
    return jsonify([msg.to_dict() for msg in msgs])

@app.route("/api/chat/unread-count", methods=["GET"])
@login_required
def chat_unread_count():
    u = current_user()
    if not u:
        return jsonify({"count": 0})
    if u.is_master:
        cnt = Message.query.filter_by(master_id=u.id, is_read=False).filter(Message.sender_id != u.id).count()
    else:
        cnt = Message.query.filter_by(client_id=u.id, is_read=False).filter(Message.sender_id != u.id).count()
    return jsonify({"count": cnt})

@app.route("/api/chat/<int:other_id>/read", methods=["POST"])
@login_required
def mark_chat_read(other_id):
    u = current_user()
    other = User.query.get(other_id)
    if not other:
        return jsonify({"error": "Пользователь не найден"}), 404
    if u.is_master and other.is_client:
        master_id, client_id = u.id, other.id
    elif u.is_client and other.is_master:
        master_id, client_id = other.id, u.id
    else:
        return jsonify({"error": "Чат возможен только между мастером и клиентом"}), 400
    now = datetime.utcnow()
    incoming = Message.query.filter_by(master_id=master_id, client_id=client_id).filter(
        Message.sender_id == other_id, Message.is_read.is_(False)).all()
    for msg in incoming:
        msg.delivered_at = msg.delivered_at or now
        msg.read_at = now
        msg.is_read = True
    # Счётчик чата гаснет только для конкретного диалога, история остаётся.
    Notification.query.filter(
        Notification.user_id == u.id, Notification.category == "chat",
        Notification.target_url.like(f"%peer={other_id}"),
        Notification.is_read.is_(False)
    ).update({Notification.is_read: True}, synchronize_session=False)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/chat/<int:other_id>", methods=["POST"])
@login_required
def send_chat(other_id):
    u = current_user()
    other = User.query.get(other_id)
    if not other:
        return jsonify({"error": "Пользователь не найден"}), 404
    if u.is_master and other.is_client:
        master_id, client_id = u.id, other.id
    elif u.is_client and other.is_master:
        master_id, client_id = other.id, u.id
    else:
        return jsonify({"error": "Чат возможен только между мастером и клиентом"}), 400
    text = (request.form.get("text") or "").strip()[:1000]
    image_path = ""
    file = request.files.get("file")
    if file:
        image_path = save_upload(file) or ""
    if not text and not image_path:
        return jsonify({"error": "Нужно сообщение или фото"}), 400
    msg = Message(master_id=master_id, client_id=client_id, sender_id=u.id,
                  text=text, image=image_path)
    db.session.add(msg)
    recipient_id = client_id if u.id == master_id else master_id
    sender_label = "Мастер" if u.id == master_id else "Клиент"
    preview = text if text else "Отправлено фото"
    peer_id = client_id if u.id == master_id else master_id
    recipient_tab = "chat"
    db.session.add(Notification(
        user_id=recipient_id,
        text=f"Новое сообщение от {sender_label}: {preview[:180]}",
        category="chat", target_url=f"/cabinet?tab={recipient_tab}&peer={peer_id}"
    ))
    db.session.commit()
    return jsonify(msg.to_dict()), 201


# ---------- ПУБЛИЧНАЯ СТРАНИЦА МАСТЕРА ----------

@app.route("/m/<slug>")
def master_public(slug):
    m = User.query.filter_by(slug=slug, is_master=True).first()
    if not m:
        return "Мастер не найден", 404
    session["master_slug"] = slug
    c = current_user()
    if c and c.is_client and c.id != m.id:
        ensure_link(c.id, m.id)
    return public_master_page(slug)


@app.route("/api/public/master/<slug>", methods=["GET"])
def public_master_data(slug):
    m = User.query.filter_by(slug=slug, is_master=True).first()
    if not m:
        return jsonify({"error": "Мастер не найден"}), 404
    reviews = Review.query.filter_by(master_id=m.id).order_by(Review.created_at.desc()).all()
    portfolio = Portfolio.query.filter_by(master_id=m.id).order_by(Portfolio.created_at.desc()).all()
    services = Service.query.filter_by(master_id=m.id).order_by(Service.id).all()
    avg = round(sum(r.rating for r in reviews) / len(reviews), 1) if reviews else 0
    settings = {}
    try:
        settings = json.loads(m.settings_json or "{}")
    except Exception:
        settings = {}
    return jsonify({
        "id": m.id, "salon_name": m.salon_name, "first_name": m.first_name, "last_name": m.last_name,
        "avatar": m.avatar, "address": m.address, "contacts": m.contacts, "bio": m.bio,
        "sphere": m.spheres_list() if hasattr(m, "spheres_list") else [s.strip() for s in (m.sphere or "").split(",") if s.strip()],
        "rating": avg, "reviews_count": len(reviews),
        "reviews": [r.to_dict() for r in reviews],
        "portfolio": [p.to_dict() for p in portfolio],
        "services": [s.to_dict() for s in services],
        "settings": settings,
    })


@app.route("/api/master/settings_blocks", methods=["POST"])
@master_required
def save_blocks():
    m = current_user()
    data = request.get_json() or {}
    blocks = data.get("blocks") or {}
    try:
        current = json.loads(m.settings_json or "{}")
    except Exception:
        current = {}
    current.update(blocks)
    m.settings_json = json.dumps(current, ensure_ascii=False)
    db.session.commit()
    return jsonify({"ok": True, "blocks": blocks})


@app.route("/")
def landing():
    return """
<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="theme-color" content="#101018"><meta name="description" content="Gelchapp — удобная онлайн-запись к мастерам и общение с ними."><link rel="manifest" href="/static/manifest.webmanifest">
<title>gelchapp — запись к мастерам</title>
<style>
  :root { color-scheme:dark; --bg:#101018; --surface:#191925; --surface2:#242438; --line:#39354f; --text:#f7f3ff; --muted:#aaa5bd; --accent:#a78bfa; --accent2:#f472b6; }
  * { box-sizing:border-box; }
  body { font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif; margin:0; min-height:100vh; padding:24px; display:grid; place-items:center; color:var(--text); background:radial-gradient(ellipse at 12% 0%,rgba(167,139,250,.18),transparent 40%),radial-gradient(ellipse at 90% 100%,rgba(244,114,182,.13),transparent 38%),var(--bg); }
  .wrap { width:100%; max-width:460px; margin:auto; }
  .brand { display:flex; align-items:center; justify-content:center; gap:11px; margin:0 0 42px; }
  .brand-mark { width:38px; height:38px; display:grid; place-items:center; border-radius:13px; color:#171321; background:linear-gradient(135deg,var(--accent),var(--accent2)); font-size:23px; font-weight:850; letter-spacing:-.08em; box-shadow:0 8px 24px rgba(167,139,250,.2); }
  .brand-name { font-size:23px; font-weight:800; letter-spacing:-.055em; }
  .intro { text-align:center; margin-bottom:30px; }
  h1 { font-size:clamp(30px,7vw,38px); line-height:1.08; letter-spacing:-.055em; margin:0 0 12px; font-weight:780; }
  .sub { max-width:330px; margin:0 auto; color:var(--muted); font-size:15px; line-height:1.6; }
  .actions { display:grid; gap:11px; }
  .action { display:flex; align-items:center; gap:14px; width:100%; min-height:76px; padding:16px 18px; border:1px solid var(--line); border-radius:17px; background:linear-gradient(145deg,rgba(34,34,53,.96),rgba(25,25,37,.96)); color:var(--text); text-align:left; text-decoration:none; cursor:pointer; transition:border-color .18s ease,transform .18s ease,background .18s ease; }
  .action:hover { border-color:rgba(167,139,250,.72); transform:translateY(-1px); background:linear-gradient(145deg,#29283f,#1b1a29); }
  .action:focus-visible { outline:2px solid var(--accent); outline-offset:3px; }
  .action-icon { flex:0 0 40px; width:40px; height:40px; display:grid; place-items:center; border-radius:13px; background:rgba(167,139,250,.13); color:#d9c8ff; font-size:19px; }
  .action-copy { flex:1; min-width:0; }
  .action-title { display:block; margin-bottom:4px; font-size:16px; font-weight:720; letter-spacing:-.02em; }
  .action-note { display:block; color:var(--muted); font-size:13px; line-height:1.4; }
  .action-arrow { color:#8e87a5; font-size:20px; }
  .foot { margin-top:26px; color:#77728b; text-align:center; font-size:12px; letter-spacing:.02em; }
  @media(max-width:480px) { body { padding:22px 18px; } .brand { margin-bottom:36px; } .action { min-height:72px; padding:14px; } }
  @media(prefers-reduced-motion:reduce) { .action { transition:none; } }
</style></head><body>
<main class="wrap">
  <div class="brand"><span class="brand-mark" aria-hidden="true">g</span><span class="brand-name">gelchapp</span></div>
  <section class="intro">
    <h1>Твоя красота.<br>Твоё время.</h1>
    <p class="sub">Следуй за мастером, выбирай удобное время и управляй записями в одном месте.</p>
  </section>
  <nav class="actions" aria-label="Вход и регистрация">
    <a class="action" href="/login"><span class="action-icon" aria-hidden="true">↗</span><span class="action-copy"><span class="action-title">Войти</span><span class="action-note">Продолжить работу с аккаунтом</span></span><span class="action-arrow" aria-hidden="true">→</span></a>
    <a class="action" href="/register"><span class="action-icon" aria-hidden="true">＋</span><span class="action-copy"><span class="action-title">Создать аккаунт</span><span class="action-note">Присоединиться к gelchapp</span></span><span class="action-arrow" aria-hidden="true">→</span></a>
  </nav>
  <div class="foot">gelchapp · онлайн-запись к мастерам</div>
</main>
</body></html>
"""


@app.route("/login")
def login_page():
    return """
<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="manifest" href="/static/manifest.webmanifest"><meta name="theme-color" content="#101018">
<title>Вход</title>
<style>
  * { box-sizing: border-box; }
  :root { color-scheme:dark; --bg:#101018; --surface:#191925; --surface2:#242438; --line:#39354f; --text:#f7f3ff; --muted:#aaa5bd; --accent:#a78bfa; --accent2:#f472b6; }
  * { box-sizing:border-box; }
  body { font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif; margin:0; padding:24px; min-height:100vh; display:grid; place-items:center; background:radial-gradient(ellipse at 12% 0%,rgba(167,139,250,.2),transparent 40%),radial-gradient(ellipse at 90% 100%,rgba(244,114,182,.14),transparent 38%),var(--bg); color:var(--text); }
  .wrap { width:100%; max-width:460px; margin:auto; background:linear-gradient(145deg,rgba(34,34,53,.98),rgba(25,25,37,.98)); border:1px solid var(--line); border-radius:24px; padding:clamp(22px,5vw,34px); box-shadow:0 24px 70px rgba(0,0,0,.38); }
  h1 { font-size:28px; letter-spacing:-.04em; margin:0 0 20px; }
  input { width:100%; padding:14px 15px; border-radius:13px; border:1px solid var(--line); font-size:16px; margin-bottom:12px; background:var(--surface2); color:var(--text); }
  input::placeholder { color:#89849d; }
  input:focus { outline:2px solid rgba(167,139,250,.4); border-color:var(--accent); }
  button { width:100%; padding:15px; border-radius:13px; border:none; background:linear-gradient(110deg,var(--accent),var(--accent2)); color:#191425; font-size:16px; font-weight:800; cursor:pointer; margin-top:8px; }
  .link { text-align:center; margin-top:18px; font-size:14px; color:var(--muted); }
  .link a { color:#d9c8ff; text-decoration:none; font-weight:700; }
  .checkbox-row label { border-color:var(--line)!important; background:var(--surface2)!important; color:var(--text); }
  @media(max-width:480px){body{padding:14px}.wrap{border-radius:20px}}
</style></head><body>
<div class="wrap">
  <h1>Вход</h1>
  <input id="phone" type="tel" placeholder="+7 (___) ___-__-__" maxlength="18">
  <input id="password" type="password" placeholder="Пароль">
  <button onclick="login()">Войти</button>
  <div class="link">Нет аккаунта? <a href="/register" id="registerFromLogin">Регистрация</a></div>
</div>
<script>
  let csrfToken = null;
  async function getCsrf() { if (csrfToken) return csrfToken; const r = await fetch('/api/csrf-token'); const d = await r.json(); csrfToken = d.csrf_token; return csrfToken; }
  async function apiFetch(url, options = {}) {
    if (options.method && options.method !== 'GET') {
      const t = await getCsrf();
      options.headers = Object.assign({}, options.headers, {'X-CSRFToken': t});
    }
    return fetch(url, options);
  }
  const el = document.getElementById('phone');
  el.value = '+7 ';
  el.addEventListener('focus', () => { if (!el.value.startsWith('+7')) el.value = '+7 '; });
  el.addEventListener('input', () => {
    let v = el.value.replace(/[^\\d+\\s()\\-]/g, '');
    if (v.startsWith('8')) v = '+7' + v.slice(1);
    if (!v.startsWith('+7')) v = '+7 ' + v;
    el.value = v;
  });
  const loginNext=new URLSearchParams(location.search).get('next');
  const registerFromLogin=document.getElementById('registerFromLogin');
  if(registerFromLogin&&loginNext&&loginNext.startsWith('/')&&!loginNext.startsWith('//'))registerFromLogin.href='/register?next='+encodeURIComponent(loginNext);
  function safeLoginTarget() {
    const params = new URLSearchParams(location.search);
    const requested = params.get('next') || '';
    return requested.startsWith('/') && !requested.startsWith('//') ? requested : '/cabinet';
  }
  const returnTarget = safeLoginTarget();
  async function login() {
    const phone = document.getElementById('phone').value.trim();
    const password = document.getElementById('password').value;
    const res = await apiFetch('/api/auth/login', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({phone, password})});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
     const params = new URLSearchParams(location.search);
    let target = params.get('next') || '/cabinet';
    if (!target.startsWith('/') || target.startsWith('//')) target = '/cabinet';
    location.href = target;
  }
</script>
<script>if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/static/sw.js').catch(()=>{}));}</script>
</body></html>
"""


@app.route("/register")
def register_page():
    return """
<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="manifest" href="/static/manifest.webmanifest"><meta name="theme-color" content="#101018">
<title>Регистрация</title>
<style>
  * { box-sizing: border-box; }
  :root { color-scheme:dark; --bg:#101018; --surface:#191925; --surface2:#242438; --line:#39354f; --text:#f7f3ff; --muted:#aaa5bd; --accent:#a78bfa; --accent2:#f472b6; }
  * { box-sizing:border-box; }
  body { font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif; margin:0; padding:24px; min-height:100vh; display:grid; place-items:center; background:radial-gradient(ellipse at 12% 0%,rgba(167,139,250,.2),transparent 40%),radial-gradient(ellipse at 90% 100%,rgba(244,114,182,.14),transparent 38%),var(--bg); color:var(--text); }
  .wrap { width:100%; max-width:500px; margin:auto; background:linear-gradient(145deg,rgba(34,34,53,.98),rgba(25,25,37,.98)); border:1px solid var(--line); border-radius:24px; padding:clamp(22px,5vw,34px); box-shadow:0 24px 70px rgba(0,0,0,.38); }
  h1 { font-size:28px; letter-spacing:-.04em; margin:0 0 20px; }
  input { width:100%; padding:14px 15px; border-radius:13px; border:1px solid var(--line); font-size:16px; margin-bottom:12px; background:var(--surface2); color:var(--text); }
  input::placeholder { color:#89849d; }
  input:focus { outline:2px solid rgba(167,139,250,.4); border-color:var(--accent); }
  button { width:100%; padding:15px; border-radius:13px; border:none; background:linear-gradient(110deg,var(--accent),var(--accent2)); color:#191425; font-size:16px; font-weight:800; cursor:pointer; margin-top:8px; }
  .link { text-align:center; margin-top:18px; font-size:14px; color:var(--muted); }
  .link a { color:#d9c8ff; text-decoration:none; font-weight:700; }
  .checkbox-row { display:flex; flex-direction:column; gap:10px; margin-bottom:12px; }
  .checkbox-row label { display:flex; align-items:center; gap:8px; font-size:15px; padding:12px 14px; border:1px solid var(--line); border-radius:12px; background:var(--surface2); color:var(--text); cursor:pointer; }
  .checkbox-row input[type="checkbox"] { width:20px; height:20px; margin:0; flex-shrink:0; accent-color:var(--accent); }
  @media(max-width:480px){body{padding:14px}.wrap{border-radius:20px}}
</style></head><body>
<div class="wrap">
  <h1>Регистрация</h1>
  <input id="first_name" placeholder="Имя">
  <input id="last_name" placeholder="Фамилия">
  <input id="phone" type="tel" placeholder="+7 (___) ___-__-__" maxlength="18">
  <input id="password" type="password" placeholder="Пароль (минимум 6 символов)">
  <div class="checkbox-row">
    <label><input type="checkbox" id="role_client" checked> <span>Я клиент</span></label>
    <label><input type="checkbox" id="role_master"> <span>Я мастер</span></label>
  </div>
  <div id="masterFields" style="display:none;">
    <input id="salon_name" placeholder="Название студии (для мастера)">
  </div>
  <button onclick="register()">Зарегистрироваться</button>
  <div class="link">Уже есть аккаунт? <a href="/login" id="loginFromRegister">Войти</a></div>
</div>
<script>
  let csrfToken = null;
  async function getCsrf() { if (csrfToken) return csrfToken; const r = await fetch('/api/csrf-token'); const d = await r.json(); csrfToken = d.csrf_token; return csrfToken; }
  async function apiFetch(url, options = {}) {
    if (options.method && options.method !== 'GET') {
      const t = await getCsrf();
      options.headers = Object.assign({}, options.headers, {'X-CSRFToken': t});
    }
    return fetch(url, options);
  }
  const el = document.getElementById('phone');
  el.value = '+7 ';
  el.addEventListener('focus', () => { if (!el.value.startsWith('+7')) el.value = '+7 '; });
  el.addEventListener('input', () => {
    let v = el.value.replace(/[^\\d+\\s()\\-]/g, '');
    if (v.startsWith('8')) v = '+7' + v.slice(1);
    if (!v.startsWith('+7')) v = '+7 ' + v;
    el.value = v;
  });
  document.getElementById('role_master').addEventListener('change', (e) => {
    document.getElementById('masterFields').style.display = e.target.checked ? 'block' : 'none';
  });
  function safeReturnTarget() {
    const params=new URLSearchParams(location.search);
    let requested=params.get('next')||'';
    if(!requested){const master=params.get('master_slug')||params.get('master');if(master&&/^[a-zA-Z0-9_-]+$/.test(master))requested='/m/'+master+'#booking';}
    return requested.startsWith('/')&&!requested.startsWith('//')?requested:'/cabinet';
  }
  const returnTarget=safeReturnTarget();
  const loginLink=document.getElementById('loginFromRegister');
  if(loginLink)loginLink.href='/login?next='+encodeURIComponent(returnTarget);
  async function register() {
    const first_name = document.getElementById('first_name').value.trim();
    const last_name = document.getElementById('last_name').value.trim();
    const phone = document.getElementById('phone').value.trim();
    const password = document.getElementById('password').value;
    const is_client = document.getElementById('role_client').checked;
    const is_master = document.getElementById('role_master').checked;
    const salon_name = document.getElementById('salon_name').value.trim();
    if (!is_client && !is_master) { alert('Выберите роль'); return; }
    const res = await apiFetch('/api/auth/register', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({first_name, last_name, phone, password, is_client, is_master, salon_name})});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    const requested = new URLSearchParams(location.search).get('next');
    location.href = requested && requested.startsWith('/') && !requested.startsWith('//') ? requested : '/cabinet';
  }
</script>
<script>if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/static/sw.js').catch(()=>{}));}</script>
</body></html>
"""


@app.route("/profile")
@app.route("/account")
def client_profile_page():
    """Direct, discoverable entry point to the client's personal account."""
    u = current_user()
    if not u:
        return redirect("/login?next=/profile")
    if not u.is_client:
        return redirect("/cabinet")
    return cabinet_page()


@app.route("/cabinet")
def cabinet_page():
    return """
<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="manifest" href="/static/manifest.webmanifest"><meta name="theme-color" content="#101018">
<title>Кабинет</title>
<style>
  :root { color-scheme:dark; --bg:#101018; --surface:#191925; --surface2:#222235; --text:#f6f3ff; --muted:#aaa6bd; --line:#343149; --accent:#a78bfa; --accent2:#f472b6; }
  * { box-sizing:border-box; }
  body { font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif; margin:0; background:radial-gradient(ellipse at 12% 0%,rgba(167,139,250,.15),transparent 36%),radial-gradient(ellipse at 90% 12%,rgba(244,114,182,.10),transparent 32%),var(--bg); color:var(--text); min-height:100vh; }
  .wrap { max-width:1040px; margin:0 auto; padding:22px 18px 48px; }
  .role-switch { display:flex; gap:8px; margin-bottom:16px; padding:5px; background:var(--surface); border:1px solid var(--line); border-radius:16px; }
  .role-switch button { flex:1; padding:12px 10px; border-radius:12px; border:0; background:transparent; color:var(--muted); font-size:14px; font-weight:650; cursor:pointer; }
  .role-switch button.active { background:linear-gradient(110deg,var(--accent),var(--accent2)); color:#171321; }
  .tabs { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin-bottom:18px; }
  .tabs button { padding:12px 10px; border-radius:13px; border:1px solid var(--line); background:var(--surface); color:var(--muted); font-size:14px; font-weight:600; cursor:pointer; transition:.18s ease; }
  .tabs button.active { background:rgba(167,139,250,.16); color:#e8ddff; border-color:var(--accent); box-shadow:inset 0 0 0 1px rgba(167,139,250,.15); }
  .page { display:none; } .page.active { display:block; }
  .card { background:linear-gradient(145deg,rgba(34,34,53,.98),rgba(25,25,37,.98)); border:1px solid var(--line); border-radius:18px; padding:18px; margin-bottom:12px; box-shadow:0 12px 32px rgba(0,0,0,.18); }
  .card b { font-size:16px; }
  input,textarea,select { width:100%; padding:13px 14px; border-radius:12px; border:1px solid var(--line); font-size:16px; margin-bottom:10px; background:var(--surface2); color:var(--text); }
  input:focus,textarea:focus,select:focus { outline:2px solid rgba(167,139,250,.45); border-color:var(--accent); }
  input[type="time"],input[type="date"] { color-scheme:dark; color:#fff!important; font-weight:750; letter-spacing:.035em; min-height:52px; }
  input[type="time"]::-webkit-calendar-picker-indicator,input[type="date"]::-webkit-calendar-picker-indicator { filter:invert(1); opacity:.9; cursor:pointer; }
  #workdays .card { overflow:hidden; }
  #workdays .slot-chip { display:inline-flex; align-items:center; justify-content:center; min-width:58px; min-height:34px; margin:3px; padding:7px 9px; border-radius:9px; font-size:13px; line-height:1; font-weight:800; letter-spacing:.01em; color:#171321; cursor:pointer; border:1px solid transparent; }
  #workdays .slot-chip.open { background:#b9f3d0; border-color:#73d9a1; color:#123d2a; }
  #workdays .slot-chip.closed { background:#343348; border-color:#514d6a; color:#e9e4ff; }
  #workdays .slot-chip.booked { background:#69435f; border-color:#9b5d88; color:#fff; cursor:not-allowed; }
  #workdays .slot-legend { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; color:var(--muted); font-size:12px; }
  #workdays .slot-legend span { display:inline-flex; align-items:center; gap:5px; }
  #workdays .slot-dot { width:9px;height:9px;border-radius:50%;display:inline-block; }
  button.primary { width:100%; padding:14px; border-radius:13px; border:0; background:linear-gradient(110deg,var(--accent),var(--accent2)); color:#171321; font-size:15px; font-weight:750; cursor:pointer; }
  button.primary:disabled { opacity:.45; cursor:not-allowed; }
  button.secondary { width:100%; padding:12px; border-radius:13px; border:1px solid var(--line); background:var(--surface2); color:#e5dcff; font-size:14px; font-weight:650; cursor:pointer; }
  .empty { color:var(--muted); font-size:14px; }
  .section-title { font-size:18px; margin:18px 0 12px; font-weight:750; letter-spacing:-.02em; }
  label { display:block; color:var(--muted); font-size:13px; margin:8px 0 6px; }
  .msg-row { margin-bottom:8px; display:flex; } .msg-row.me { justify-content:flex-end; }
  .msg-bubble { display:inline-block; background:var(--surface2); border:1px solid var(--line); padding:9px 12px; border-radius:14px; max-width:80%; font-size:14px; }
  .msg-row.me .msg-bubble { background:linear-gradient(110deg,#7254bd,#a34e88); color:#fff; border:0; }
  .msg-bubble img { max-width:150px; border-radius:8px; display:block; margin-top:4px; }
  .tag { display:inline-block; background:rgba(167,139,250,.15); color:#e5dcff; border:1px solid rgba(167,139,250,.2); border-radius:999px; padding:4px 10px; font-size:12px; margin:2px; }
  .client-hero { display:flex; align-items:center; gap:16px; padding:20px; background:linear-gradient(120deg,rgba(167,139,250,.22),rgba(244,114,182,.12)),var(--surface); border:1px solid var(--line); border-radius:20px; margin-bottom:14px; }
  .client-avatar { width:76px;height:76px;flex:0 0 76px;border-radius:24px;object-fit:cover;background:linear-gradient(135deg,var(--accent),var(--accent2));border:2px solid rgba(255,255,255,.16); }
  .profile-trigger { display:flex;align-items:center;gap:9px;width:auto!important;padding:7px 12px!important;margin:0 0 14px auto; }
  .profile-trigger img { width:34px;height:34px;border-radius:12px;object-fit:cover; }
  #notificationToast .notification-item { background:#242236; border:1px solid #51456e; }
  @media(max-width:600px){.wrap{padding:14px 12px 34px}.client-hero{align-items:flex-start}.client-avatar{width:62px;height:62px;flex-basis:62px;border-radius:19px}}
  #notificationToast { position:fixed; z-index:9999; right:16px; bottom:16px; width:min(390px,calc(100vw - 32px)); display:grid; gap:8px; pointer-events:none; }
  .notification-item { pointer-events:auto; background:#2f2a26; color:#fff; padding:13px 15px; border-radius:12px; box-shadow:0 5px 24px rgba(0,0,0,.22); font-size:14px; animation:noticeIn .2s ease-out; }
  .notification-item small { display:block; opacity:.7; margin-top:4px; }
  @keyframes noticeIn { from { opacity:0; transform:translateY(8px); } to { opacity:1; transform:translateY(0); } }

  .chat-shell{background:linear-gradient(145deg,#191724,#211b2c);border:1px solid #3c344b;border-radius:20px;padding:14px;box-shadow:0 14px 36px #08061055}
  .chat-messages{display:flex;flex-direction:column;gap:10px;max-height:min(58vh,560px);overflow-y:auto;padding:12px;background:#14121d;border:1px solid #332c40;border-radius:16px;margin-bottom:12px;scroll-behavior:smooth}
  .msg-row{display:flex;justify-content:flex-start;align-items:flex-end}
  .msg-row.me{justify-content:flex-end}
  .msg-bubble{display:inline-block;background:#292538;border:1px solid #413951;padding:10px 14px;border-radius:17px 17px 17px 5px;max-width:min(82%,520px);font-size:15px;line-height:1.45;color:#f7f3ff;overflow-wrap:anywhere}
  .msg-row.me .msg-bubble{background:linear-gradient(120deg,#8b5cf6,#d946a6);color:#fff;border:0;border-radius:17px 17px 5px 17px}
  .msg-bubble img{max-width:min(260px,100%);max-height:300px;object-fit:contain;border-radius:12px;display:block;margin-top:8px}
  .msg-status{display:block;margin-top:5px;font-size:11px;opacity:.78;text-align:right;white-space:nowrap}
  .notification-modal{position:fixed;inset:0;z-index:10020;background:#090711bb;display:none;align-items:center;justify-content:center;padding:16px;backdrop-filter:blur(8px)}
  .notification-modal.open{display:flex}
  .notification-panel{width:min(560px,100%);max-height:min(82vh,760px);overflow:auto;background:#1c1927;border:1px solid #514563;border-radius:22px;padding:18px;color:#f7f3ff;box-shadow:0 24px 80px #0009}
  .notification-card{background:#292536;border:1px solid #40384e;border-radius:15px;padding:13px;margin:9px 0;cursor:pointer}
  .notification-card.unread{border-color:#a78bfa;background:#302740}
  .notification-card small{display:block;color:#aaa0b8;margin-top:6px}
  @media(max-width:600px){.chat-shell{padding:9px}.chat-messages{max-height:55vh}.notification-panel{padding:14px}}
</style></head><body>
<div style="display:flex;justify-content:flex-end;gap:8px;margin:0 0 10px">
  <button type="button" class="secondary" onclick="openNotificationCenter()">🔔 Уведомления <span id="notificationUnreadBadge"></span></button>
</div>
<div id="notificationCenter" class="notification-modal" role="dialog" aria-modal="true" aria-label="История уведомлений" onclick="if(event.target===this)closeNotificationCenter()">
  <section class="notification-panel">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
      <h2 style="margin:0">Уведомления</h2><button class="secondary" style="width:auto" onclick="closeNotificationCenter()">Закрыть ✕</button>
    </div>
    <p class="empty">История за последние 3 дня</p>
    <button class="secondary" style="width:auto" onclick="markAllNotificationsRead()">Отметить все прочитанными</button>
    <div id="notificationHistory"></div>
  </section>
</div>
<div id="notificationToast" aria-live="polite" aria-atomic="false"></div>
<div class="wrap">
  <div class="role-switch">
    <button id="roleClientBtn" onclick="setRole('client')">Я клиент</button>
    <button id="roleMasterBtn" onclick="setRole('master')">Я мастер</button>
  </div>
  <div style="display:flex;justify-content:flex-end;margin:-8px 0 12px;">
    <button type="button" class="secondary" style="width:auto;padding:7px 11px;font-size:12px;" onclick="enableBrowserNotifications()">Включить уведомления браузера</button>
  </div>

  <div id="clientMode" style="display:none;">
    <button type="button" class="secondary profile-trigger" onclick="cTab('profile')" aria-label="Открыть мой профиль">
      <img id="clientTopAvatar" src="" alt=""><span id="clientTopName">Мой профиль</span>
    </button>
    <div class="card" style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
      <div><b id="clientWelcome">Личный кабинет</b><div class="empty">Записи, любимые мастера и переписки — в одном месте</div></div>
      <button class="secondary" style="width:auto;white-space:nowrap" onclick="cTab('my')">Мои записи</button>
    </div>
    <div class="tabs">
      <button id="cTabMyBtn" onclick="cTab('my')">Мои записи</button>
      <button id="cTabBookBtn" onclick="cTab('book')">Записаться</button>
      <button id="cTabMastersBtn" onclick="cTab('masters')">Мои мастера</button>
      <button id="cTabChatBtn" onclick="cTab('chat')">Чат</button>
      <button id="cTabProfileBtn" onclick="cTab('profile')">Мой профиль</button>
    </div>
    <div id="cTabProfile" class="page">
      <div class="client-hero">
        <img id="clientProfileAvatar" class="client-avatar" src="" alt="Аватар профиля">
        <div style="min-width:0;flex:1"><div class="empty">ВАШ АККАУНТ</div><div id="clientProfileName" style="font-size:22px;font-weight:800;letter-spacing:-.03em;margin:3px 0 5px">Мой профиль</div><div id="clientProfileSummary" class="empty"></div></div>
      </div>
      <div class="card" id="becomeMasterCard" style="border:1px solid rgba(167,139,250,.55);background:linear-gradient(145deg,rgba(44,39,67,.96),rgba(28,27,43,.98));margin-bottom:14px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
          <div style="min-width:0;flex:1"><b style="font-size:16px">Вы мастер? Подключите мастерский режим</b><div class="empty" style="margin-top:5px">Создайте страницу, добавьте услуги и принимайте онлайн-записи. Ваш клиентский аккаунт и история сохранятся.</div></div>
          <button type="button" class="primary" id="showBecomeMasterBtn" style="width:auto;white-space:nowrap" onclick="showBecomeMasterForm()">Стать мастером</button>
        </div>
        <div id="becomeMasterForm" style="display:none;margin-top:14px">
          <label for="becomeSalonName">Название студии или имя мастера</label>
          <input id="becomeSalonName" placeholder="Например, Студия Анны">
          <div class="empty" style="margin:8px 0">Выберите направление</div>
          <div id="becomeMasterSpheres" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:7px"></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px"><button type="button" class="primary" style="width:auto" onclick="submitBecomeMaster()">Создать мастерский профиль</button><button type="button" class="secondary" style="width:auto" onclick="hideBecomeMasterForm()">Отмена</button></div>
        </div>
      </div>
      <div class="card">
        <div class="section-title" style="margin-top:0">Личные данные</div>
        <label>Фотография профиля</label><input id="client_avatar_file" type="file" accept="image/*" onchange="uploadClientAvatar(this)">
        <label>Имя</label><input id="c_first" autocomplete="given-name" placeholder="Имя">
        <label>Фамилия</label><input id="c_last" autocomplete="family-name" placeholder="Фамилия">
        <label>Телефон аккаунта</label><input id="c_phone" autocomplete="tel" disabled>
        <button class="primary" onclick="saveClientProfile()">Сохранить изменения</button>
      </div>
      <div class="section-title">Ближайшая запись</div><div id="clientNextAppointment"><div class="card empty">Загружаем ваши записи…</div></div>
      <div class="grid" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px">
        <div class="card"><b>Мои записи</b><div class="empty" style="margin:6px 0 12px">История и предстоящие посещения</div><button class="secondary" onclick="cTab('my')">Открыть записи</button></div>
        <div class="card"><b>Мои мастера</b><div class="empty" style="margin:6px 0 12px">Быстрый доступ к знакомым мастерам</div><button class="secondary" onclick="cTab('masters')">Открыть мастеров</button></div>
        <div class="card"><b>Сообщения</b><div class="empty" style="margin:6px 0 12px">Продолжить общение</div><button class="secondary" onclick="cTab('chat')">Открыть чаты</button></div>
      </div>
    </div>
    <div id="cTabMy" class="page"><div id="myAppointments"></div></div>
    <div id="cTabBook" class="page">
      <div class="section-title">1. Выберите мастера</div>
      <div id="masterChooser"></div>
      <div id="bookingFlow" style="display:none;">
        <div id="masterCard"></div>
        <div class="section-title">2. Услуги</div>
        <div id="services"></div>
        <div class="section-title">3. Дата</div>
        <div id="dates" class="tabs"></div>
        <div class="section-title">4. Время</div>
        <div id="times" class="tabs"></div>
        <div id="total" class="section-title"></div>
        <button id="bookBtn" class="primary" disabled onclick="book()">Записаться</button>
      </div>
    </div>
    <div id="cTabMasters" class="page"><div id="myMasters"></div></div>
    <div id="cTabChat" class="page">
      <div class="section-title">Чат с мастером</div>
      <div id="chatMastersList"></div>
      <div id="clientChatBox" style="display:none;">
        <div id="clientChatMessages" style="max-height:400px;overflow-y:auto;margin-bottom:10px;"></div>
        <input id="client_chat_text" placeholder="Сообщение">
        <input id="client_chat_file" type="file" accept="image/*">
        <button class="primary" onclick="sendClientChat()">Отправить</button>
      </div>
    </div>
  </div>

  <div id="masterMode" style="display:none;">
    <button type="button" class="secondary profile-trigger" onclick="openMyPublicProfile()" aria-label="Посмотреть мою страницу мастера">
      <img id="masterTopAvatar" src="" alt=""><span id="masterTopName">Моя страница мастера ↗</span>
    </button>
    <div class="tabs">
      <button id="mTabDashBtn" onclick="mTab('dash')">Дашборд</button>
      <button id="mTabProfileBtn" onclick="mTab('profile')">Профиль</button>
      <button id="mTabServicesBtn" onclick="mTab('services')">Услуги</button>
      <button id="mTabScheduleBtn" onclick="mTab('schedule')">Расписание</button>
      <button id="mTabApptsBtn" onclick="mTab('appts')">Записи</button>
      <button id="mTabClientsBtn" onclick="mTab('clients')">Клиенты</button>
      <button id="mTabPortfolioBtn" onclick="mTab('portfolio')">Портфолио</button>
      <button id="mTabChatBtn" onclick="mTab('chat')">Чат</button>
      <button id="mTabStatsBtn" onclick="mTab('stats')">Статистика</button>
      <button id="mTabBlocksBtn" onclick="mTab('blocks')">Блоки</button>
    </div>
    <div id="mTabDash" class="page"><div id="linkBox" class="card" style="display:none;"><input id="clientLink" readonly><button class="secondary" onclick="copyLink()">Скопировать</button></div><div id="dashboardContent"></div></div>
    <div id="mTabProfile" class="page">
      <div class="card">
        <input id="p_salon" placeholder="Название студии">
        <input id="p_first" placeholder="Имя">
        <input id="p_last" placeholder="Фамилия">
        <input id="p_address" placeholder="Адрес">
        <input id="p_contacts" placeholder="Контакты">
        <textarea id="p_bio" placeholder="О себе" rows="3"></textarea>
        <div id="p_spheres"></div>
        <div class="setting-field">
          <label for="p_remind"><b>Когда напоминать о клиенте</b></label>
          <input id="p_remind" type="number" min="1" step="1" placeholder="Например, 14">
          <small class="setting-help">Через сколько дней после последнего завершённого визита показать клиента в разделе «Давно не были». Например, 14 дней — мягкое напоминание связаться с клиентом.</small>
        </div>
        <div class="setting-field">
          <label for="p_lost"><b>Когда считать клиента «потеряшкой»</b></label>
          <input id="p_lost" type="number" min="2" step="1" placeholder="Например, 30">
          <small class="setting-help">Через сколько дней без нового завершённого визита перенести клиента в раздел «Потеряшки». Значение должно быть больше срока напоминания.</small>
        </div>
        <button class="primary" onclick="saveProfile()">Сохранить</button>
        <input id="p_avatar" type="file" accept="image/*" onchange="uploadAvatar(this)">
      </div>
    </div>
    <div id="mTabServices" class="page">
      <input id="s_name" placeholder="Название">
      <input id="s_desc" placeholder="Описание">
      <input id="s_price" type="number" placeholder="Цена от">
      <input id="s_price_max" type="number" placeholder="Цена до">
      <input id="s_duration" type="number" placeholder="Минуты">
      <button class="primary" onclick="addService()">Добавить</button>
      <div id="servicesList"></div>
    </div>
    <div id="mTabSchedule" class="page">
      <input id="w_date" type="date">
      <input id="w_start" type="time" value="06:00">
      <input id="w_end" type="time" value="23:00">
      <button class="primary" onclick="addWorkday()">Создать день</button>
      <div id="workdays"></div>
    </div>
    <div id="mTabAppts" class="page"><div id="appointmentsList"></div></div>
    <div id="mTabClients" class="page"><div id="clientsList"></div></div>
    <div id="mTabPortfolio" class="page">
      <input id="port_file" type="file" accept="image/*">
      <input id="port_caption" placeholder="Подпись">
      <button class="primary" onclick="addPortfolio()">Загрузить</button>
      <div id="portfolioList"></div>
    </div>
    <div id="mTabChat" class="page">
      <div id="chatClients"></div>
      <div id="chatBox" style="display:none;">
        <div id="chatMessages" style="max-height:400px;overflow-y:auto;margin-bottom:10px;"></div>
        <input id="chat_text" placeholder="Сообщение">
        <input id="chat_file" type="file" accept="image/*">
        <button class="primary" onclick="sendChat()">Отправить</button>
      </div>
    </div>
    <div id="mTabStats" class="page"><div id="statsContent"></div></div>
    <div id="mTabBlocks" class="page">
      <div class="card">
        <div class="section-title">Оформление страницы мастера</div>
        <label>Фоновое изображение страницы</label>
        <input id="master_bg_file" type="file" accept="image/*">
        <button class="secondary" onclick="uploadMasterBackground()">Установить фон</button>
        <div id="masterBgStatus" class="empty"></div>
        <div class="section-title">Что показывать и в каком порядке</div>
        <div class="empty">Используйте стрелки, чтобы менять последовательность блоков на публичной странице.</div>
        <label><input type="checkbox" id="blk_about" class="block-cb"> О себе</label>
        <label><input type="checkbox" id="blk_address" class="block-cb"> Адрес</label>
        <label><input type="checkbox" id="blk_contacts" class="block-cb"> Контакты</label>
        <label><input type="checkbox" id="blk_portfolio" class="block-cb"> Портфолио</label>
        <label><input type="checkbox" id="blk_reviews" class="block-cb"> Отзывы</label>
        <label><input type="checkbox" id="blk_booking" class="block-cb"> Запись</label>
        <div id="blockOrderControls" style="margin:12px 0"></div>
        <button class="primary" onclick="saveBlocks()">Сохранить оформление</button>
      </div>
    </div>
  </div>

  <button class="secondary" style="margin-top:16px;" onclick="logout()">Выйти</button>
</div>
<script>
  function escapeHtml(s) { return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
  async function compressImage(file, maxSide=1800, quality=.78) {
    if (!file || !file.type.startsWith('image/')) return file;
    try {
      const bitmap = await createImageBitmap(file);
      const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement('canvas'); canvas.width=Math.round(bitmap.width*scale); canvas.height=Math.round(bitmap.height*scale);
      const ctx=canvas.getContext('2d',{alpha:false}); ctx.drawImage(bitmap,0,0,canvas.width,canvas.height); bitmap.close?.();
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/webp',quality));
      return blob && blob.size < file.size ? new File([blob], (file.name||'photo').replace(/\.[^.]+$/,'')+'.webp',{type:'image/webp'}) : file;
    } catch(e) { return file; }
  }
  let csrfToken = null;
  async function getCsrf() { if (csrfToken) return csrfToken; const r = await fetch('/api/csrf-token'); const d = await r.json(); csrfToken = d.csrf_token; return csrfToken; }
  async function apiFetch(url, options = {}) {
    if (options.method && options.method !== 'GET') {
      const t = await getCsrf();
      options.headers = Object.assign({}, options.headers, {'X-CSRFToken': t});
    }
    return fetch(url, options);
  }
  let me = null;
  let role = 'client';
  let selectedServices = new Set();
  let selectedDate = null;
  let selectedTime = null;
  let selectedMaster = null;
  let servicesCache = [];
  let daysCache = [];
  let chatMasterId = null;
  let chatClientId = null;
  let chatTimer = null;
  let chatLastId = 0;
  let notificationTimer = null;
  let notificationCheckRunning = false;
  const shownNotificationIds = new Set();

   function updateNotificationBadges(notes) {
    const unread = notes.filter(n => !n.is_read);
    const count = category => unread.filter(n => { const kind = n.category && n.category !== 'general' ? n.category : (/сообщени/i.test(n.text) ? 'chat' : /запис/i.test(n.text) ? 'appointment' : 'general'); return kind === category; }).length;
    const setLabel = (id, base, n) => {
      const el = document.getElementById(id);
      if (el) el.textContent = n ? `${base} (+${n})` : base;
    };
    if (role === 'client') setLabel('cTabMyBtn', 'Мои записи', count('appointment'));
    if (role === 'master') refreshPendingAppointmentBadge();
    refreshChatBadge();
  }
    // У мастера счётчик записей отражает заявки, ожидающие решения,
    // а не уведомления, которые можно случайно скрыть прочтением.
    if (role === 'master') refreshPendingAppointmentBadge();
  
  async function refreshPendingAppointmentBadge() {
    try {
      const r = await fetch('/api/appointments/pending-count', {cache:'no-store'});
      if (!r.ok) return;
      const d = await r.json();
      const el = document.getElementById('mTabApptsBtn');
      if (el) el.textContent = d.count ? `Записи (+${d.count})` : 'Записи';
    } catch (_) {}
  }

  async function openNotification(note) {
    try {
      await fetch('/api/notifications/' + note.id + '/read', {method:'POST', headers:{'X-CSRFToken': await getCsrf()}});
    } catch (_) {}
    const target = new URL(note.target_url || '/cabinet', location.origin);
    if (target.pathname !== location.pathname || target.search) {
      location.href = target.pathname + target.search;
      return;
    }
    const tab = target.searchParams.get('tab');
    const peer = Number(target.searchParams.get('peer'));
    if (tab === 'chat') {
      if (role === 'master') { mTab('chat'); if (peer) openChat(peer); }
      else { cTab('chat'); if (peer) openClientChat(peer); }
    } else if (tab === 'appts') mTab('appts');
    else if (tab === 'my') cTab('my');
    checkNotifications();
  }

  function showNotificationToast(note) {
    const host = document.getElementById('notificationToast');
    if (!host || shownNotificationIds.has(note.id)) return;
    shownNotificationIds.add(note.id);
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'notification-item';
    item.style.cssText = 'display:block;width:100%;text-align:left;border:0;cursor:pointer;';
    item.textContent = note.text || 'Новое уведомление';
    const hint = document.createElement('small');
    hint.textContent = 'Нажмите, чтобы открыть';
    item.appendChild(hint);
    item.addEventListener('click', () => openNotification(note));
    host.appendChild(item);
    setTimeout(() => item.remove(), 9000);
    if ('Notification' in window && Notification.permission === 'granted' && document.hidden) {
      try { new Notification('gelchapp', { body: note.text || 'Новое уведомление', icon: '/static/app-icon.svg', tag: 'gelchapp-' + note.id }); } catch (_) {}
    }
  }

  async function checkNotifications() {
    if (notificationCheckRunning || !me) return;
    notificationCheckRunning = true;
    try {
      const res = await fetch('/api/notifications', {cache:'no-store'});
      if (!res.ok) return;
      const notes = await res.json();
      updateNotificationBadges(notes);
      for (const note of notes) if (!note.is_read) showNotificationToast(note);
    } catch (_) {} finally { notificationCheckRunning = false; }
  }

  function formatNotificationDate(value) {
    const d=new Date(value);
    return Number.isNaN(d.getTime())?'':d.toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
  }
  async function openNotificationCenter() {
    document.getElementById('notificationCenter').classList.add('open');
    await loadNotificationHistory();
  }
  function closeNotificationCenter(){document.getElementById('notificationCenter').classList.remove('open');}
  async function loadNotificationHistory(){
    const host=document.getElementById('notificationHistory');
    host.innerHTML='<div class="empty">Загрузка…</div>';
    const res=await fetch('/api/notifications?history=1',{cache:'no-store'});
    if(!res.ok){host.innerHTML='<div class="empty">Не удалось загрузить уведомления</div>';return;}
    const notes=await res.json();
    const unread=notes.filter(n=>!n.is_read).length;
    const badge=document.getElementById('notificationUnreadBadge');
    if(badge)badge.textContent=unread?`(${unread})`:'';
    host.innerHTML=notes.length?notes.map(n=>`<button type="button" class="notification-card ${n.is_read?'':'unread'}" style="display:block;width:100%;text-align:left;color:inherit" onclick="openNotificationById(${n.id})"><b>${escapeHtml(n.category==='chat'?'Сообщение':n.category==='appointment'?'Запись':'Уведомление')}</b><div>${escapeHtml(n.text)}</div><small>${formatNotificationDate(n.created)} ${n.is_read?'· Прочитано':'· Новое'}</small></button>`).join(''):'<div class="empty">За последние три дня уведомлений нет</div>';
    window._notificationHistory=notes;
  }
  async function openNotificationById(id){
    const note=(window._notificationHistory||[]).find(n=>n.id===id);
    if(note) await openNotification(note);
    closeNotificationCenter();
    await loadNotificationHistory();
  }
  async function markAllNotificationsRead(){
    await apiFetch('/api/notifications/read-all',{method:'POST'});
    await checkNotifications();
    await loadNotificationHistory();
  }

  async function enableBrowserNotifications() {
    if (!('Notification' in window)) { alert('Браузер не поддерживает системные уведомления.'); return; }
    try {
      const permission = await Notification.requestPermission();
      alert(permission === 'granted' ? 'Системные уведомления включены.' : 'Разрешение на уведомления не предоставлено.');
    } catch (_) { alert('Не удалось включить системные уведомления.'); }
  }

  async function init() {
    const res = await fetch('/api/auth/me');
    if (!res.ok) { location.href = '/login'; return; }
    me = await res.json();
    const welcome = document.getElementById('clientWelcome');
    if (welcome) welcome.textContent = `Здравствуйте, ${me.first_name || 'рады вас видеть'}!`;
    document.getElementById('roleClientBtn').style.display = me.is_client ? 'inline-block' : 'none';
    document.getElementById('roleMasterBtn').style.display = me.is_master ? 'inline-block' : 'none';
    setRole(me.is_master && !me.is_client ? 'master' : 'client');
    updateClientAvatar();
    updateMasterProfileShortcut();
    const params = new URLSearchParams(location.search);
    const requestedTab = params.get('tab');
    const peerId = Number(params.get('peer'));
    if (requestedTab === 'chat') {
      if (role === 'master') { mTab('chat'); if (peerId) openChat(peerId); }
      else { cTab('chat'); if (peerId) openClientChat(peerId); }
    } else if (requestedTab === 'appts' && role === 'master') mTab('appts');
    else if (requestedTab === 'my' && role === 'client') cTab('my');
    await checkNotifications();
    if (notificationTimer) clearInterval(notificationTimer);
    notificationTimer = setInterval(checkNotifications, 10000);
    if (location.pathname === '/profile' || location.pathname === '/account') cTab('profile');
  }

  function setRole(r) {
    role = r;
    document.getElementById('clientMode').style.display = r === 'client' ? 'block' : 'none';
    document.getElementById('masterMode').style.display = r === 'master' ? 'block' : 'none';
    document.getElementById('roleClientBtn').classList.toggle('active', r === 'client');
    document.getElementById('roleMasterBtn').classList.toggle('active', r === 'master');
    if (r === 'client') cTab('my');
    if (r === 'master') mTab('dash');
  }

  function cTab(tab) {
    ['my','book','masters','chat','profile'].forEach(t => {
      const page = document.getElementById('cTab' + t.charAt(0).toUpperCase() + t.slice(1));
      page.classList.toggle('active', t === tab);
      const btn = document.getElementById('cTab' + t.charAt(0).toUpperCase() + t.slice(1) + 'Btn');
      if (btn) btn.classList.toggle('active', t === tab);
    });
    if (tab === 'my') loadMyAppointments();
    if (tab === 'book') loadMastersForBooking();
    if (tab === 'masters') loadMyMasters();
    if (tab === 'chat') loadChatMasters();
    if (tab === 'profile') loadClientProfile();
  }

  function mTab(tab) {
    ['dash','profile','services','schedule','appts','clients','portfolio','chat','stats','blocks'].forEach(t => {
      const page = document.getElementById('mTab' + t.charAt(0).toUpperCase() + t.slice(1));
      page.classList.toggle('active', t === tab);
      const btn = document.getElementById('mTab' + t.charAt(0).toUpperCase() + t.slice(1) + 'Btn');
      if (btn) btn.classList.toggle('active', t === tab);
    });
    if (tab === 'dash') loadDashboard();
    if (tab === 'profile') loadProfile();
    if (tab === 'services') loadServices();
    if (tab === 'schedule') loadWorkdays();
    if (tab === 'appts') loadAppointments();
    if (tab === 'clients') loadClients();
    if (tab === 'portfolio') loadPortfolio();
    if (tab === 'chat') loadChatClients();
    if (tab === 'stats') loadStats();
    if (tab === 'blocks') loadBlocks();
  }

  function updateMasterProfileShortcut() {
    const avatar = document.getElementById('masterTopAvatar');
    const name = document.getElementById('masterTopName');
    if (avatar) {
      const initials = ((me.first_name || '').charAt(0) + (me.last_name || '').charAt(0)).toUpperCase() || '✦';
      const fallback = 'data:image/svg+xml;charset=UTF-8,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><defs><linearGradient id="g"><stop stop-color="#a78bfa"/><stop offset="1" stop-color="#f472b6"/></linearGradient></defs><rect width="100" height="100" rx="24" fill="url(#g)"/><text x="50" y="63" font-size="38" text-anchor="middle" fill="#21172e" font-family="Arial" font-weight="700">${initials}</text></svg>`);
      avatar.src = me.avatar || fallback;
    }
    if (name) name.textContent = (me.salon_name || [me.first_name, me.last_name].filter(Boolean).join(' ') || 'Моя страница') + ' ↗';
  }
  function openMyPublicProfile() {
    if (!me || !me.slug) { alert('Сначала заполните профиль мастера и сохраните название студии.'); mTab('profile'); return; }
    window.open('/m/' + encodeURIComponent(me.slug), '_blank', 'noopener');
  }

  function clientInitials() { return ((me.first_name||'').charAt(0)+(me.last_name||'').charAt(0)).toUpperCase() || '♡'; }
  function updateClientAvatar() {
    const avatar = me.avatar || '';
    const fallback = 'data:image/svg+xml;charset=UTF-8,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160"><defs><linearGradient id="g"><stop stop-color="#a78bfa"/><stop offset="1" stop-color="#f472b6"/></linearGradient></defs><rect width="160" height="160" rx="34" fill="url(#g)"/><text x="80" y="99" font-size="58" text-anchor="middle" fill="#21172e" font-family="Arial" font-weight="700">${clientInitials()}</text></svg>`);
    ['clientTopAvatar','clientProfileAvatar'].forEach(id => { const el=document.getElementById(id); if(el) el.src=avatar || fallback; });
    const name = [me.first_name,me.last_name].filter(Boolean).join(' ') || 'Мой профиль';
    const top=document.getElementById('clientTopName'); if(top) top.textContent=name;
    const heading=document.getElementById('clientProfileName'); if(heading) heading.textContent=name;
  }
  function showBecomeMasterForm() {
    const form=document.getElementById('becomeMasterForm');
    if(!form)return;
    form.style.display='block';
    document.getElementById('becomeSalonName').value=me.salon_name||[me.first_name,me.last_name].filter(Boolean).join(' ');
    const options=["Маникюр","Педикюр","Ресницы","Брови","Макияж","Парикмахер мужской","Парикмахер женский","Косметолог","Тату","Массаж","Эпиляция","Депиляция"];
    document.getElementById('becomeMasterSpheres').innerHTML=options.map((name,i)=>`<label style="display:flex;align-items:center;gap:7px;padding:9px;border:1px solid var(--line,#39354f);border-radius:10px;background:rgba(255,255,255,.03);font-size:13px"><input type="checkbox" value="${name}" class="become-sphere" style="width:16px;height:16px;margin:0" ${((me.sphere||[]).includes(name))?'checked':''}>${name}</label>`).join('');
    document.getElementById('showBecomeMasterBtn').style.display='none';
  }
  function hideBecomeMasterForm() { document.getElementById('becomeMasterForm').style.display='none'; document.getElementById('showBecomeMasterBtn').style.display='inline-block'; }
  async function submitBecomeMaster() {
    const salon_name=document.getElementById('becomeSalonName').value.trim();
    const sphere=[...document.querySelectorAll('.become-sphere:checked')].map(x=>x.value);
    if(!salon_name){alert('Укажите название студии или имя мастера');return;}
    if(!sphere.length){alert('Выберите хотя бы одно направление');return;}
    const res=await apiFetch('/api/master/become',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({salon_name,sphere})});
    const data=await res.json();
    if(!res.ok){alert(data.error||'Не удалось создать мастерский профиль');return;}
    me=data;
    const masterBtn=document.getElementById('roleMasterBtn'); if(masterBtn)masterBtn.style.display='inline-block';
    updateClientAvatar();
    setRole('master');
    mTab('profile');
    alert('Мастерский профиль создан. Теперь заполните данные и добавьте услуги.');
  }
  async function loadClientProfile() {
    document.getElementById('c_first').value = me.first_name || '';
    document.getElementById('c_last').value = me.last_name || '';
    document.getElementById('c_phone').value = me.phone || '';
    const summary = document.getElementById('clientProfileSummary');
    if (summary) summary.textContent = me.phone || 'Телефон не указан';
    updateClientAvatar();
    await loadMyAppointments();
  }
  async function uploadClientAvatar(input) {
    if (!input.files || !input.files.length) return;
    const fd = new FormData(); fd.append('file', await compressImage(input.files[0], 900, .78));
    const token = await getCsrf();
    const res = await fetch('/api/upload/avatar', {method:'POST',headers:{'X-CSRFToken':token},body:fd});
    const data = await res.json();
    if (!res.ok) { alert(data.error || 'Не удалось загрузить аватар'); return; }
    me.avatar = data.avatar; updateClientAvatar(); input.value='';
  }
  async function saveClientProfile() {
    const res = await apiFetch('/api/profile', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({first_name:document.getElementById('c_first').value.trim(),last_name:document.getElementById('c_last').value.trim()})});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Не удалось сохранить профиль'); return; }
    me = d; updateClientAvatar(); alert('Личный профиль сохранён');
  }

  async function loadMyAppointments() {
    const res = await fetch('/api/appointments?as=client');
    if (!res.ok) return;
    const appts = await res.json();
    const el = document.getElementById('myAppointments');
    const upcoming = appts.filter(a => new Date(a.start) >= new Date() && !['cancelled','canceled'].includes(a.status)).sort((a,b)=>new Date(a.start)-new Date(b.start));
    const nextBox=document.getElementById('clientNextAppointment');
    if(nextBox) nextBox.innerHTML = upcoming.length ? (()=>{const a=upcoming[0];const label=a.status==='pending'?'Ожидает подтверждения':a.status==='confirmed'?'Подтверждена':'Запись';return `<div class="card"><div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap"><div><div class="empty">${label}</div><b style="font-size:19px">${a.start.slice(0,10)} · ${a.start.slice(11,16)}</b><div style="margin-top:8px">${a.services.map(x=>escapeHtml(x.name)).join(', ')}</div></div><div style="font-weight:800;color:#d8c5ff">${a.total_price} ₽</div></div><button class="secondary" style="margin-top:14px" onclick="cTab('my')">Все мои записи</button></div>`})() : '<div class="card empty">Пока нет предстоящих записей. Самое время выбрать мастера ✨</div>';
    if (!appts.length) { el.innerHTML = '<div class="empty">У вас пока нет записей</div>'; return; }
    el.innerHTML = appts.map(a => {
      const label = a.status === 'pending' ? 'Ожидает подтверждения' : a.status === 'confirmed' ? 'Подтверждена' : '';
      const canCancel = !['cancelled','canceled'].includes(a.status) && new Date(a.start) > new Date();
      const cancelBtn = canCancel ? `<button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;color:#e57373;border-color:#e57373;margin-top:8px;" onclick="cancelMyAppointment(${a.id})">Отменить запись</button>` : '';
      return `<div class="card"><b>${a.start.slice(0,10)} ${a.start.slice(11,16)}</b> <span class="empty">(${label})</span><br>
        <span class="empty">${a.services.map(x => escapeHtml(x.name)).join(', ')}</span><br>
        <span style="color:#d8c5ff;font-weight:700">${a.total_price} ₽</span><br>${cancelBtn}</div>`;
    }).join('');
  }

  async function cancelMyAppointment(id) {
    if (!confirm('Отменить запись?')) return;
    const res = await apiFetch('/api/appointments/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось отменить запись'); return; }
    loadMyAppointments();
  }
  async function loadMastersForBooking() {
    const studios = await (await fetch('/api/clients/studios')).json();
    const el = document.getElementById('masterChooser');
    if (!studios.length) { el.innerHTML = '<div class="empty">У вас пока нет мастеров</div>'; return; }
    el.innerHTML = studios.map(s => `<div class="card" onclick="chooseMaster(${s.id})"><b>${escapeHtml(s.salon_name)}</b></div>`).join('');
  }
  async function chooseMaster(masterId) {
    const studios = await (await fetch('/api/clients/studios')).json();
    selectedMaster = studios.find(s => s.id === masterId);
    if (!selectedMaster) return;
    document.getElementById('masterChooser').style.display = 'none';
    document.getElementById('bookingFlow').style.display = 'block';
    document.getElementById('masterCard').innerHTML = `<div class="card"><b>${escapeHtml(selectedMaster.salon_name)}</b></div>`;
    servicesCache = await (await fetch('/api/services?master_slug=' + encodeURIComponent(selectedMaster.slug))).json();
    document.getElementById('services').innerHTML = servicesCache.map(s => `<div class="card" data-id="${s.id}" onclick="toggleService(${s.id})"><b>${escapeHtml(s.name)}</b><div style="display:flex;justify-content:space-between;font-size:14px;"><span>${escapeHtml(s.duration_text)}</span><span style="color:#b07d4f;font-weight:600;">${escapeHtml(s.price_text)}</span></div></div>`).join('');
    daysCache = await (await fetch('/api/workdays?master_slug=' + encodeURIComponent(selectedMaster.slug))).json();
    renderDates();
    selectedServices.clear(); selectedDate = null; selectedTime = null;
    updateTotal();
  }
  function renderDates() {
    document.getElementById('dates').innerHTML = daysCache.map(d => {
      const cls = selectedDate === d.date ? 'active' : '';
      return `<button class="${cls}" onclick="selectDate('${d.date}')">${d.date.slice(5)}</button>`;
    }).join('');
  }
  function renderTimes(available) {
    document.getElementById('times').innerHTML = (available || []).map(t => {
      const cls = selectedTime === t ? 'active' : '';
      return `<button class="${cls}" onclick="selectTime('${t}')">${t}</button>`;
    }).join('') || '<div class="empty">Нет свободного времени</div>';
  }
  function toggleService(id) {
    if (selectedServices.has(id)) selectedServices.delete(id); else selectedServices.add(id);
    document.querySelectorAll('#services .card[data-id]').forEach(c => c.style.border = selectedServices.has(+c.dataset.id) ? '2px solid #c9a27e' : '');
    selectedTime = null; loadTimes(); updateTotal();
  }
  function selectDate(date) { selectedDate = date; selectedTime = null; renderDates(); loadTimes(); updateTotal(); }
  async function loadTimes() {
    if (!selectedServices.size || !selectedDate || !selectedMaster) { renderTimes([]); return; }
    const ids = [...selectedServices].join(',');
    const res = await fetch(`/api/available-starts?service_ids=${ids}&date=${selectedDate}&master_slug=${encodeURIComponent(selectedMaster.slug)}`);
    const data = await res.json();
    renderTimes(data.available);
  }
  function selectTime(t) { selectedTime = t; loadTimes(); updateTotal(); }
  function updateTotal() {
    const el = document.getElementById('total');
    if (!selectedServices.size) { el.textContent = ''; document.getElementById('bookBtn').disabled = true; return; }
    const chosen = servicesCache.filter(s => selectedServices.has(s.id));
    const dur = chosen.reduce((a,s) => a + s.duration, 0);
    const price = chosen.reduce((a,s) => a + s.price, 0);
    el.textContent = `Итого: ${dur} мин · ${price} ₽`;
    document.getElementById('bookBtn').disabled = !(selectedDate && selectedTime);
  }
  async function book() {
    if (!selectedMaster) { alert('Выберите мастера'); return; }
    await fetch('/m/' + selectedMaster.slug);
    const res = await apiFetch('/api/appointments', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({service_ids: [...selectedServices], date: selectedDate, start_time: selectedTime})});
    const data = await res.json();
    if (!res.ok) { alert(data.error || 'Ошибка'); return; }
    alert('Вы записаны!');
    cTab('my');
  }
  async function loadMyMasters() {
    const studios = await (await fetch('/api/clients/studios')).json();
    document.getElementById('myMasters').innerHTML = studios.map(s => `<div class="card"><b>${escapeHtml(s.salon_name)}</b>
      <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;">
        <button class="secondary" style="width:auto;padding:8px 12px;font-size:14px;" onclick="location.href='/m/${s.slug}'">Перейти</button>
        <button class="secondary" style="width:auto;padding:8px 12px;font-size:14px;color:#e57373;border-color:#e57373;" onclick="removeMaster(${s.id})">Удалить</button>
      </div></div>`).join('') || '<div class="empty">Нет мастеров</div>';
  }
  async function removeMaster(id) {
    if (!confirm('Удалить мастера из списка «Мои мастера»? Это не отменит ваши записи.')) return;
    const res = await apiFetch('/api/clients/studios/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось удалить мастера'); return; }
    loadMyMasters();
  }
  async function loadChatMasters() {
    const studios = await (await fetch('/api/clients/studios')).json();
    document.getElementById('chatMastersList').innerHTML = studios.map(s =>
      `<div class="card" onclick="openClientChat(${s.id})"><b>${escapeHtml(s.salon_name)}</b></div>`
    ).join('') || '<div class="empty">Нет мастеров</div>';
  }
  async function openClientChat(masterId) {
    chatMasterId = masterId; chatLastId = 0;
    document.getElementById('clientChatMessages').innerHTML = '';
    document.getElementById('clientChatBox').style.display = 'block';
    await loadClientChatMessages();
    if (chatTimer) clearInterval(chatTimer);
    chatTimer = setInterval(()=>{if(!document.hidden && role==='client' && document.getElementById('cTabChat').classList.contains('active'))loadClientChatMessages()}, 3000);
  }
  async function loadClientChatMessages() {
    if (!chatMasterId) return;
    const msgs = await (await fetch('/api/chat/' + chatMasterId + '?after_id=' + chatLastId)).json();
    const el = document.getElementById('clientChatMessages');
    msgs.forEach(m=>{
      chatLastId=Math.max(chatLastId,m.id);
      const status = m.read_at ? 'Прочитано' : (m.delivered_at ? 'Доставлено' : 'Отправлено');
      const html=`<div class="msg-row ${m.sender_id === me.id ? 'me' : ''}" data-message-id="${m.id}"><div class="msg-bubble">${escapeHtml(m.text)}${m.image ? `<img src="${m.image}" loading="lazy" decoding="async">` : ''}${m.sender_id === me.id ? `<small class="msg-status">${status}</small>` : ''}</div></div>`;
      const existing=el.querySelector(`[data-message-id="${m.id}"]`);
      if(existing){const st=existing.querySelector('.msg-status');if(st&&m.sender_id===me.id)st.textContent=status;}
      else el.insertAdjacentHTML('beforeend',html);
    });
    if(msgs.length)el.scrollTop = el.scrollHeight;
    await fetch('/api/chat/' + chatMasterId + '/read', {method:'POST',headers:{'X-CSRFToken':await getCsrf()}}).catch(()=>{});
    checkNotifications();
  }
  async function sendClientChat() {
    const text = document.getElementById('client_chat_text').value.trim();
    const fileInput = document.getElementById('client_chat_file');
    if (!text && !fileInput.files.length) return;
    const fd = new FormData();
    fd.append('text', text);
    if (fileInput.files.length) fd.append('file', await compressImage(fileInput.files[0], 1400, .76));
    const t = await getCsrf();
    const res = await fetch('/api/chat/' + chatMasterId, {method:'POST', headers:{'X-CSRFToken': t}, body: fd});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    document.getElementById('client_chat_text').value = '';
    fileInput.value = '';
    loadClientChatMessages();
  }

  async function loadDashboard() {
    const appts = await (await fetch('/api/appointments?as=master')).json();
    const clients = await (await fetch('/api/master/clients')).json();
    const days = await (await fetch('/api/workdays')).json();
    const now = new Date();
    const done = appts.filter(a => new Date(a.end) <= now && a.status === 'confirmed');
    const upcoming = appts.filter(a => new Date(a.end) > now);
    const pending = appts.filter(a => a.status === 'pending');
    const sum = arr => arr.reduce((s,a) => s + a.total_price, 0);
    document.getElementById('dashboardContent').innerHTML = `
      <div class="card"><b>Выполнено сегодня:</b> ${sum(done.filter(a => a.start.startsWith(now.toISOString().slice(0,10))))} ₽</div>
      <div class="card"><b>Выручка за месяц:</b> ${sum(done.filter(a => a.start.startsWith(now.toISOString().slice(0,7))))} ₽</div>
      <div class="card"><b>В приоритете:</b> ${upcoming.length} на сумму ${sum(upcoming)} ₽</div>
      <div class="card"><b>Ожидают подтверждения:</b> ${pending.length}</div>
      <div class="card"><b>Клиентов:</b> ${clients.length}</div>
      <div class="card"><b>Открытых дней:</b> ${days.length}</div>
    `;
    const link = location.origin + '/m/' + me.slug;
    document.getElementById('clientLink').value = link;
    document.getElementById('linkBox').style.display = 'block';
  }
  async function copyLink() {
    const input = document.getElementById('clientLink');
    try { await navigator.clipboard.writeText(input.value); alert('Скопировано'); } catch(e) { input.select(); document.execCommand('copy'); alert('Скопировано'); }
  }
  async function loadProfile() {
    document.getElementById('p_salon').value = me.salon_name || '';
    document.getElementById('p_first').value = me.first_name || '';
    document.getElementById('p_last').value = me.last_name || '';
    document.getElementById('p_address').value = me.address || '';
    document.getElementById('p_contacts').value = me.contacts || '';
    document.getElementById('p_bio').value = me.bio || '';
    document.getElementById('p_remind').value = me.remind_days;
    document.getElementById('p_lost').value = me.lost_days;
    const SPHERES = ["Маникюр","Педикюр","Ресницы","Брови","Макияж","Парикмахер мужской","Парикмахер женский","Косметолог","Тату","Массаж","Эпиляция","Депиляция"];
    document.getElementById('p_spheres').innerHTML = SPHERES.map(s => {
      const checked = (me.sphere || []).includes(s) ? 'checked' : '';
      return `<label style="display:flex;align-items:center;gap:8px;padding:8px 10px;border:1px solid #ddd;border-radius:10px;margin-bottom:6px;cursor:pointer;"><input type="checkbox" value="${s}" class="sphere-cb" ${checked} style="width:18px;height:18px;margin:0;flex-shrink:0;"><span>${s}</span></label>`;
    }).join('');
  }
  async function saveProfile() {
    const sphere = [...document.querySelectorAll('.sphere-cb:checked')].map(x => x.value);
    const res = await apiFetch('/api/master/profile', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        salon_name: document.getElementById('p_salon').value.trim(),
        first_name: document.getElementById('p_first').value.trim(),
        last_name: document.getElementById('p_last').value.trim(),
        address: document.getElementById('p_address').value.trim(),
        contacts: document.getElementById('p_contacts').value.trim(),
        bio: document.getElementById('p_bio').value.trim(),
        sphere,
        remind_days: +document.getElementById('p_remind').value,
        lost_days: +document.getElementById('p_lost').value,
      })});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    me = d;
    updateMasterProfileShortcut();
    alert('Профиль сохранён');
  }
  async function uploadAvatar(input) {
    if (!input.files.length) return;
    const fd = new FormData();
    fd.append('file', await compressImage(input.files[0], 1400, .76));
    const t = await getCsrf();
    const res = await fetch('/api/upload/avatar', {method:'POST', headers:{'X-CSRFToken': t}, body: fd});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    alert('Аватар загружен');
  }
  async function loadServices() {
    const services = await (await fetch('/api/services')).json();
    document.getElementById('servicesList').innerHTML = services.map(s =>
      `<div class="card">
        <b>${escapeHtml(s.name)}</b> — ${escapeHtml(s.price_text)}, ${escapeHtml(s.duration_text)}
        <div class="empty" style="margin:4px 0 8px">${escapeHtml(s.description || '')}</div>
        <button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;" onclick="editService(${s.id})">Редактировать</button>
        <button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;color:#e57373;border-color:#e57373;" onclick="delService(${s.id})">Удалить</button>
      </div>`).join('') || '<div class="empty">Услуг пока нет</div>';
    window._servicesCache = services;
  }

  function editService(id) {
    const s = (window._servicesCache || []).find(x => x.id === id);
    if (!s) return;
    const name = prompt('Название услуги', s.name);
    if (name === null) return;
    const description = prompt('Описание', s.description || '');
    if (description === null) return;
    const price = prompt('Цена от', s.price);
    if (price === null) return;
    const price_max = prompt('Цена до (пусто — без диапазона)', s.price_max ?? '');
    if (price_max === null) return;
    const duration = prompt('Длительность (минуты)', s.duration);
    if (duration === null) return;

    apiFetch('/api/services/' + id, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        name: name.trim(),
        description: description.trim(),
        price: +price,
        price_max: price_max === '' ? '' : +price_max,
        duration: +duration,
      })
    }).then(async r => {
      if (!r.ok) {
        const d = await r.json().catch(()=>({}));
        alert(d.error || 'Не удалось сохранить');
        return;
      }
      loadServices();
    });
  }
  async function addService() {
    const res = await apiFetch('/api/services', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        name: document.getElementById('s_name').value,
        description: document.getElementById('s_desc').value,
        price: +document.getElementById('s_price').value,
        price_max: document.getElementById('s_price_max').value ? +document.getElementById('s_price_max').value : null,
        duration: +document.getElementById('s_duration').value,
      })});
    const d = await res.json();
    if (!res.ok) alert(d.error || 'Ошибка');
    loadServices();
  }
  async function delService(id) {
    if (!confirm('Удалить эту услугу? Новые клиенты больше не смогут выбрать её.')) return;
    const res = await apiFetch('/api/services/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось удалить услугу'); return; }
    loadServices();
  }
  async function loadWorkdays() {
    const data = await (await fetch('/api/workdays/grids')).json();
    const wdEl = document.getElementById('workdays');
    if (!data.length) { wdEl.innerHTML = '<div class="empty">Нет открытых дней</div>'; return; }
    let html = '';
    data.forEach(d => {
      html += `<div class="card"><b>${d.date}</b><br>`;
      html += '<div class="slot-grid">' + d.grid.map(g => {
        if (g.is_booked) return `<span class="slot-chip booked" title="Время занято">${g.time} 🔒</span>`;
        const open = g.slot_id !== null;
        const fn = open ? `delSlot(${g.slot_id})` : `addSlot('${d.date}','${g.time}')`;
        return `<button type="button" class="slot-chip ${open ? 'open' : 'closed'}" onclick="${fn}" title="${open ? 'Нажмите, чтобы закрыть время' : 'Нажмите, чтобы открыть время'}">${g.time}</button>`;
      }).join('') + '</div>';
      html += '<div class="slot-legend"><span><i class="slot-dot" style="background:#b9f3d0"></i> Свободно</span><span><i class="slot-dot" style="background:#343348"></i> Закрыто</span><span><i class="slot-dot" style="background:#9b5d88"></i> Запись</span></div>';
      html += '</div>';
    });
    wdEl.innerHTML = html;
  }
  async function addWorkday() {
    const res = await apiFetch('/api/workdays', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({date: document.getElementById('w_date').value, start_time: document.getElementById('w_start').value, end_time: document.getElementById('w_end').value})});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    alert('День открыт!');
    loadWorkdays();
  }
  async function addSlot(date, time) {
    const res = await apiFetch('/api/slots', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({date, time})});
    const d = await res.json();
    if (!res.ok) alert(d.error || 'Ошибка');
    loadWorkdays();
  }
  async function delSlot(id) {
    if (!confirm('Закрыть это свободное время?')) return;
    const res = await apiFetch('/api/slots/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось изменить расписание'); return; }
    loadWorkdays();
  }
  async function loadAppointments() {
    const appts = await (await fetch('/api/appointments?as=master')).json();
    document.getElementById('appointmentsList').innerHTML = appts.map(a => {
      const statusLabel = a.status === 'pending' ? '⏳ Ожидает' : a.status === 'confirmed' ? '✅ Подтверждена' : '';
      const confirmBtn = a.status === 'pending' ? `<button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;" onclick="confirmAppt(${a.id})">Подтвердить</button>` : '';
      const photo = a.client_photo ? `<img src="${a.client_photo}" style="max-width:100px;border-radius:8px;">` : '';
      return `<div class="card"><b>${a.start.slice(0,10)} ${a.start.slice(11,16)}</b> — ${escapeHtml(a.client_name)}<br>
        ${a.services.map(s=>escapeHtml(s.name)).join(', ')} — ${a.total_price} ₽ ${photo}<br>
        <span style="color:#888;font-size:13px;">${statusLabel}</span> ${confirmBtn}
        <button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;color:#e57373;border-color:#e57373;" onclick="delAppt(${a.id})">Отменить</button></div>`;
    }).join('') || '<div class="empty">Записей нет</div>';
  }
  async function confirmAppt(id) { await apiFetch(`/api/appointments/${id}/confirm`, {method:'POST'}); await loadAppointments(); refreshPendingAppointmentBadge(); checkNotifications(); }
  async function delAppt(id) {
    const card = [...document.querySelectorAll('#appointmentsList .card')].find(el => el.querySelector(`[onclick="delAppt(${id})"]`));
    const details = card ? card.innerText.replace('Отменить','').trim() : 'Выбранная запись';
    if (!confirm(`Отменить запись?\n\n${details}\n\nКлиент получит уведомление, а время снова станет свободным.`)) return;
    const res = await apiFetch('/api/appointments/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось отменить запись'); return; }
    loadAppointments();
  }
  async function loadClients() {
    const clients = await (await fetch('/api/master/clients')).json();
    document.getElementById('clientsList').innerHTML = clients.map(c =>
      `<div class="card"><b>${escapeHtml(c.first_name)} ${escapeHtml(c.last_name)}</b> — ${escapeHtml(c.phone)}
        <input id="comment_${c.id}" placeholder="Комментарий" value="${escapeHtml(c.comment || '')}">
        <button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;" onclick="saveComment(${c.id})">Сохранить</button></div>`
    ).join('') || '<div class="empty">Клиентов нет</div>';
  }
  async function saveComment(id) {
    const comment = document.getElementById('comment_' + id).value;
    await apiFetch(`/api/master/clients/${id}/comment`, {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({comment})});
    alert('Сохранено');
  }
  async function loadPortfolio() {
    const list = await (await fetch('/api/master/portfolio')).json();
    document.getElementById('portfolioList').innerHTML = list.map(p =>
      `<div class="card"><img src="${p.image}" style="max-width:150px;border-radius:8px;"><br>${escapeHtml(p.caption || '')}
        <button class="secondary" style="width:auto;padding:6px 10px;font-size:13px;" onclick="delPortfolio(${p.id})">Удалить</button></div>`
    ).join('') || '<div class="empty">Нет работ</div>';
  }
  async function addPortfolio() {
    const fileInput = document.getElementById('port_file');
    if (!fileInput.files.length) { alert('Выберите файл'); return; }
    const fd = new FormData();
    fd.append('file', await compressImage(fileInput.files[0], 1800, .78));
    fd.append('caption', document.getElementById('port_caption').value);
    const t = await getCsrf();
    const res = await fetch('/api/master/portfolio', {method:'POST', headers:{'X-CSRFToken': t}, body: fd});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    loadPortfolio();
  }
  async function delPortfolio(id) {
    if (!confirm('Удалить эту фотографию из портфолио? Действие нельзя отменить.')) return;
    const res = await apiFetch('/api/master/portfolio/' + id, {method:'DELETE'});
    if (!res.ok) { const d = await res.json().catch(()=>({})); alert(d.error || 'Не удалось удалить фотографию'); return; }
    loadPortfolio();
  }
  async function loadChatClients() {
    const clients = await (await fetch('/api/master/clients')).json();
    document.getElementById('chatClients').innerHTML = clients.map(c =>
      `<div class="card" onclick="openChat(${c.id})"><b>${escapeHtml(c.first_name)} ${escapeHtml(c.last_name)}</b> — ${escapeHtml(c.phone)}</div>`
    ).join('') || '<div class="empty">Клиентов нет</div>';
  }
  async function openChat(clientId) {
    chatClientId = clientId; chatLastId = 0;
    document.getElementById('chatMessages').innerHTML = '';
    document.getElementById('chatBox').style.display = 'block';
    await loadChatMessages();
    if (chatTimer) clearInterval(chatTimer);
    chatTimer = setInterval(()=>{if(!document.hidden && role==='master' && document.getElementById('mTabChat').classList.contains('active'))loadChatMessages()}, 3000);
  }
  async function loadChatMessages() {
    if (!chatClientId) return;
    const msgs = await (await fetch('/api/chat/' + chatClientId + '?after_id=' + chatLastId)).json();
    const el = document.getElementById('chatMessages');
    msgs.forEach(m=>{
      chatLastId=Math.max(chatLastId,m.id);
      const status = m.read_at ? 'Прочитано' : (m.delivered_at ? 'Доставлено' : 'Отправлено');
      const html=`<div class="msg-row ${m.sender_id === me.id ? 'me' : ''}" data-message-id="${m.id}"><div class="msg-bubble">${escapeHtml(m.text)}${m.image ? `<img src="${m.image}" loading="lazy" decoding="async">` : ''}${m.sender_id === me.id ? `<small class="msg-status">${status}</small>` : ''}</div></div>`;
      const existing=el.querySelector(`[data-message-id="${m.id}"]`);
      if(existing){const st=existing.querySelector('.msg-status');if(st&&m.sender_id===me.id)st.textContent=status;}
      else el.insertAdjacentHTML('beforeend',html);
    });
    if(msgs.length)el.scrollTop = el.scrollHeight;
    await fetch('/api/chat/' + chatClientId + '/read', {method:'POST',headers:{'X-CSRFToken':await getCsrf()}}).catch(()=>{});
    checkNotifications();
  }
  async function sendChat() {
    const text = document.getElementById('chat_text').value.trim();
    const fileInput = document.getElementById('chat_file');
    if (!text && !fileInput.files.length) return;
    const fd = new FormData();
    fd.append('text', text);
    if (fileInput.files.length) fd.append('file', await compressImage(fileInput.files[0], 1400, .76));
    const t = await getCsrf();
    const res = await fetch('/api/chat/' + chatClientId, {method:'POST', headers:{'X-CSRFToken': t}, body: fd});
    const d = await res.json();
    if (!res.ok) { alert(d.error || 'Ошибка'); return; }
    document.getElementById('chat_text').value = '';
    fileInput.value = '';
    loadChatMessages();
  }
  async function loadStats() {
    const data = await (await fetch('/api/master/client_stats')).json();
    const render = (arr, empty) => arr.length ? arr.map(x =>
      `<div class="card"><b>${escapeHtml(x.name)}</b> — ${escapeHtml(x.phone)}<br>
        ${x.last_visit ? 'Последний визит: ' + x.last_visit.slice(0,10) + ' (дней назад: ' + x.days + ')<br>' : ''}
        ${x.comment ? 'Комментарий: ' + escapeHtml(x.comment) : ''}</div>`).join('') : `<div class="empty">${empty}</div>`;
    document.getElementById('statsContent').innerHTML = `
      <div class="section-title">Давно не были</div>${render(data.remind, 'Таких нет')}
      <div class="section-title">Потеряшки</div>${render(data.lost, 'Таких нет')}
      <div class="section-title">Удалили студию</div>${render(data.removed, 'Таких нет')}
    `;
  }
  let blockOrder = ['booking','about','portfolio','reviews','address','contacts'];
  const blockLabels = {booking:'Запись',about:'О себе',portfolio:'Портфолио',reviews:'Отзывы',address:'Адрес',contacts:'Контакты'};
  function renderBlockOrder() {
    document.getElementById('blockOrderControls').innerHTML = blockOrder.map((k,i)=>`<div class="card" style="display:flex;align-items:center;gap:8px;padding:9px"><b style="flex:1">${blockLabels[k]}</b><button class="secondary" style="width:auto;padding:6px 12px" onclick="moveBlock(${i},-1)" ${i===0?'disabled':''}>↑</button><button class="secondary" style="width:auto;padding:6px 12px" onclick="moveBlock(${i},1)" ${i===blockOrder.length-1?'disabled':''}>↓</button></div>`).join('');
  }
  function moveBlock(i,delta){const j=i+delta;if(j<0||j>=blockOrder.length)return;[blockOrder[i],blockOrder[j]]=[blockOrder[j],blockOrder[i]];renderBlockOrder()}
  async function loadBlocks() {
    const res = await fetch('/api/public/master/' + me.slug); const d = await res.json(); const b = d.settings || {};
    ['about','address','contacts','portfolio','reviews','booking'].forEach(k => {const el=document.getElementById('blk_'+k);if(el)el.checked=b[k]!==false;});
    blockOrder = Array.isArray(b.order) ? b.order.filter(k=>blockLabels[k]).concat(Object.keys(blockLabels).filter(k=>!b.order.includes(k))) : blockOrder;
    document.getElementById('masterBgStatus').textContent = b.background ? 'Фон установлен. Можно загрузить другое изображение.' : 'Фон пока не установлен.';
    renderBlockOrder();
  }
  async function saveBlocks() {
    const blocks = {order:blockOrder};
    ['about','address','contacts','portfolio','reviews','booking'].forEach(k => {const el=document.getElementById('blk_'+k);if(el)blocks[k]=el.checked;});
    const res=await apiFetch('/api/master/settings_blocks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({blocks})});
    if(!res.ok){alert('Не удалось сохранить настройки');return;} alert('Оформление сохранено');
  }
  async function uploadMasterBackground(){const input=document.getElementById('master_bg_file');if(!input.files.length){alert('Выберите изображение');return;}const fd=new FormData();fd.append('file',await compressImage(input.files[0],2000,.8));const t=await getCsrf();const res=await fetch('/api/master/background',{method:'POST',headers:{'X-CSRFToken':t},body:fd});const d=await res.json();if(!res.ok){alert(d.error||'Ошибка загрузки');return;}document.getElementById('masterBgStatus').textContent='Фон загружен и сохранён.';}
  async function logout() { await apiFetch('/api/auth/logout', {method:'POST'}); location.href = '/'; }

  init();
</script>
<script>if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/static/sw.js').catch(()=>{}));}</script>
</body></html>
"""


@app.route("/m/<slug>")
def public_master_page(slug):
    return """
<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="manifest" href="/static/manifest.webmanifest"><meta name="theme-color" content="#101018">
<meta name="theme-color" content="#141218"><title>Страница мастера</title>
<style>
  *{box-sizing:border-box} body{font-family:-apple-system,BlinkMacSystemFont,Arial,sans-serif;margin:0;background:#141218;color:#fff;background-size:cover;background-position:center;background-attachment:fixed} body:before{content:"";position:fixed;inset:0;background:rgba(20,18,24,.82);z-index:-1}
  .wrap{max-width:1000px;margin:0 auto;padding:16px}.header-card,.panel,.review{background:#1c1a22;border-radius:16px;padding:16px;margin-bottom:14px}
  .header-card{display:flex;align-items:flex-start;gap:16px}.avatar{width:88px;height:88px;flex:0 0 88px;border-radius:18px;object-fit:cover;background:#333}
  h1{margin:0 0 7px;font-size:25px}.meta{color:#aaa6b3;font-size:13px;margin:5px 0}.bio{color:#d0cdd8;font-size:14px;line-height:1.5}.stars{color:#f5b301}
  .btn{padding:12px 17px;border-radius:11px;border:0;background:#fff;color:#141218;font-size:15px;font-weight:650;cursor:pointer}
  .btn.secondary{background:#2a2733;color:#fff;border:1px solid #403b4b}.btn:disabled{opacity:.45;cursor:not-allowed}
  .section-title{font-size:18px;margin:24px 0 12px;font-weight:650}.grid{display:grid;gap:10px}.work{border-radius:12px;width:100%;aspect-ratio:1/1;object-fit:cover;background:#2a2733}
  .review{font-size:14px;line-height:1.45}.review .author{color:#aaa6b3;font-size:12px;margin-top:7px}.tag{display:inline-block;background:#2a2733;border-radius:8px;padding:5px 9px;font-size:12px;margin:2px}
  .booking{scroll-margin-top:12px}.service{display:flex;justify-content:space-between;gap:12px;align-items:center;text-align:left;width:100%;padding:13px;border:1px solid #393541;border-radius:12px;background:#24212b;color:#fff;cursor:pointer;margin:6px 0}
  .service.selected,.time.selected,.date.selected{border-color:#c9a27e;background:#392e27}.service small{display:block;color:#aaa6b3;margin-top:4px}.price{color:#e4b98e;font-weight:650;white-space:nowrap}
  .dates,.times{display:flex;flex-wrap:wrap;gap:8px}.date,.time{background:#24212b;border:1px solid #393541;color:#fff;border-radius:9px;padding:10px 13px;cursor:pointer}
  .muted{color:#aaa6b3;font-size:13px}.summary{padding:12px;background:#24212b;border-radius:10px;margin:12px 0;color:#e9d3bf}.status{font-size:13px;color:#e4b98e;min-height:20px}
  .auth-box{display:none;background:#24212b;padding:14px;border-radius:12px;margin-top:12px}.auth-box input{width:100%;padding:12px;margin:5px 0 9px;border-radius:9px;border:1px solid #494451;background:#17151c;color:#fff;font-size:16px}
  @media(max-width:650px){.wrap{padding:10px}.header-card{flex-wrap:wrap}.avatar{width:72px;height:72px;flex-basis:72px}.header-actions{display:flex!important;flex-direction:row!important;width:100%}.header-actions .btn{flex:1}.grid.portfolio{grid-template-columns:repeat(2,minmax(0,1fr))!important}h1{font-size:21px}}
</style></head><body>
<div class="wrap"><div style="display:flex;justify-content:flex-end;margin:0 0 10px"><a href="/profile" style="color:#e4b98e;text-decoration:none;font-size:14px;padding:9px 12px;border:1px solid #403b4b;border-radius:10px;background:#1c1a22">Личный кабинет</a></div><div id="content">Загрузка страницы мастера…</div></div>
<script>
  const slug=location.pathname.split('/')[2];
  const state={master:null,services:[],days:[],selected:new Set(),date:null,time:null,request:0,csrf:null};
  const $=id=>document.getElementById(id);
  function esc(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;')}
  async function getCsrf(){if(state.csrf)return state.csrf;const r=await fetch('/api/csrf-token');const d=await r.json();state.csrf=d.csrf_token;return state.csrf}
  async function post(url,body){const token=await getCsrf();return fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':token},body:JSON.stringify(body)})}
  const bookingStorageKey='gelchapp_booking_'+slug;
  function registrationTarget(){return location.pathname+'#booking'}
  function savePendingBooking(){
    try{sessionStorage.setItem(bookingStorageKey,JSON.stringify({selected:[...state.selected],date:state.date,time:state.time}));}catch(_){}
  }
  function restorePendingBooking(){
    try{const raw=sessionStorage.getItem(bookingStorageKey);if(!raw)return;const saved=JSON.parse(raw);sessionStorage.removeItem(bookingStorageKey);
      state.selected=new Set((saved.selected||[]).map(Number).filter(id=>state.services.some(s=>s.id===id)));
      state.date=saved.date||null;state.time=saved.time||null;
      document.querySelectorAll('.service').forEach(el=>el.classList.toggle('selected',state.selected.has(+el.dataset.id)));
      if(state.date)renderDates();
      if(state.selected.size&&state.date){loadTimes().then(()=>{if(state.time){const timeButtons=[...document.querySelectorAll('.time')];if(timeButtons.some(el=>el.textContent===state.time)){chooseTime(state.time)}else{state.time=null;total();}}});}
      total();
      if(location.hash==='#booking')setTimeout(openBooking,250);
    }catch(_){}
  }
  function render(d){
    const b=d.settings||{};state.master=d;state.services=d.services||[];
    let html=`<div class="header-card"><img class="avatar" src="${esc(d.avatar||'')}" alt="" fetchpriority="high" decoding="async"><div style="flex:1;min-width:180px"><h1>${esc(d.salon_name||d.first_name)}</h1><div class="meta"><span class="stars">${'★'.repeat(Math.round(d.rating||0))}</span> ${d.rating||0} · ${d.reviews_count||0} оценок</div><div style="margin-top:8px">${(d.sphere||[]).map(x=>`<span class="tag">${esc(x)}</span>`).join('')}</div></div><div class="header-actions" style="display:flex;flex-direction:column;gap:8px"><button class="btn" onclick="openBooking()">Записаться</button><button class="btn secondary" onclick="openBooking()">Выбрать время</button></div></div>`;
    const blockHtml={
      booking:b.booking===false?'':`<section id="booking" class="panel booking"><div class="section-title" style="margin-top:0">Онлайн-запись</div><div class="muted">1. Выберите одну или несколько услуг</div><div id="services">${state.services.length?state.services.map(s=>`<button class="service" data-id="${s.id}" onclick="toggleService(${s.id})"><span><b>${esc(s.name)}</b><small>${esc(s.description || '')}${s.description ? ' · ' : ''}${esc(s.duration_text)}</small></span><span class="price">${esc(s.price_text)}</span></button>`).join(''):'<div class="muted">Услуги пока не добавлены</div>'}</div><div class="muted" style="margin:16px 0 8px">2. Выберите дату</div><div id="dates" class="dates">Загружаем даты…</div><div class="muted" style="margin:16px 0 8px">3. Выберите свободное время</div><div id="times" class="times"><span class="muted">Сначала выберите услугу и дату</span></div><div id="summary" class="summary" style="display:none"></div><button id="bookBtn" class="btn" style="width:100%" disabled onclick="book()">Подтвердить запись</button><div id="bookingStatus" class="status" role="status"></div><div id="authBox" class="auth-box"><b>Войдите, чтобы подтвердить запись</b><input id="phone" type="tel" placeholder="Телефон +7…" autocomplete="tel"><input id="password" type="password" placeholder="Пароль" autocomplete="current-password"><button class="btn" style="width:100%" onclick="loginAndBook()">Войти и записаться</button><div class="muted" style="margin-top:9px">Нет аккаунта? <a href="/register" id="registerFromMaster" style="color:#e4b98e">Зарегистрироваться</a></div></div></section>`,
      about:b.about===false||!d.bio?'':`<div class="panel"><div class="section-title">О мастере</div>${esc(d.bio)}</div>`,
      portfolio:b.portfolio===false||!d.portfolio?.length?'':`<div class="section-title">Работы ${d.portfolio.length}</div><div class="grid portfolio" style="grid-template-columns:repeat(auto-fill,minmax(140px,1fr))">${d.portfolio.map(p=>`<img class="work" src="${esc(p.image)}" alt="Работа мастера" loading="lazy" decoding="async">`).join('')}</div>`,
      reviews:b.reviews===false||!d.reviews?.length?'':`<div class="section-title">Что говорят клиенты</div><div class="grid" style="grid-template-columns:repeat(auto-fill,minmax(240px,1fr))">${d.reviews.map(r=>`<div class="review"><div class="stars">${'★'.repeat(r.rating)}${'☆'.repeat(5-r.rating)}</div><div>${esc(r.text)}</div><div class="author">${esc(r.author_name)}</div></div>`).join('')}</div>`,
      address:b.address===false||!d.address?'':`<div class="panel"><b>Адрес</b><div>${esc(d.address)}</div></div>`,
      contacts:b.contacts===false||!d.contacts?'':`<div class="panel"><b>Контакты</b><div>${esc(d.contacts)}</div></div>`
    };
    const order=Array.isArray(b.order)?b.order:['booking','about','portfolio','reviews','address','contacts'];
    for(const key of order){if(blockHtml[key])html+=blockHtml[key];}
    for(const key of Object.keys(blockHtml)){if(!order.includes(key)&&blockHtml[key])html+=blockHtml[key];}
    $('content').innerHTML=html;
    const registerLink=$('registerFromMaster');
    if(registerLink)registerLink.href='/register?next='+encodeURIComponent(registrationTarget());
    if(b.background)document.body.style.backgroundImage=`linear-gradient(rgba(20,18,24,.78),rgba(20,18,24,.88)),url("${String(b.background).replace(/"/g,'%22')}")`;
  }
  function openBooking(){const el=$('booking');if(el)el.scrollIntoView({behavior:'smooth',block:'start'});else alert('Запись временно недоступна')}
  function renderDates(){const el=$('dates');if(!el)return;el.innerHTML=state.days.length?state.days.map(d=>`<button class="date ${state.date===d.date?'selected':''}" onclick="chooseDate('${d.date}')">${new Date(d.date+'T12:00:00').toLocaleDateString('ru-RU',{day:'numeric',month:'short',weekday:'short'})}</button>`).join(''):'<span class="muted">Свободные даты пока не добавлены</span>'}
  function total(){const list=state.services.filter(s=>state.selected.has(s.id));const dur=list.reduce((n,s)=>n+s.duration,0),price=list.reduce((n,s)=>n+s.price,0);$('summary').style.display=list.length?'block':'none';$('summary').textContent=list.length?`Выбрано: ${list.length} · ${dur} мин · ${price.toLocaleString('ru-RU')} ₽`:'';$('bookBtn').disabled=!(list.length&&state.date&&state.time)}
  function toggleService(id){if(state.selected.has(id))state.selected.delete(id);else state.selected.add(id);document.querySelectorAll('.service').forEach(el=>el.classList.toggle('selected',state.selected.has(+el.dataset.id)));state.time=null;renderTimes([],'Выберите дату');loadTimes();total()}
  function chooseDate(date){state.date=date;state.time=null;renderDates();renderTimes([],'Ищем свободное время…');loadTimes();total()}
  function renderTimes(times,message){const el=$('times');if(!el)return;el.innerHTML=times?.length?times.map(t=>`<button class="time ${state.time===t?'selected':''}" onclick="chooseTime('${t}')">${t}</button>`).join(''):`<span class="muted">${message||'Нет свободного времени на эту дату'}</span>`}
  async function loadTimes(){const req=++state.request;if(!state.selected.size||!state.date){renderTimes([],'Сначала выберите услугу и дату');return}const ids=[...state.selected].join(',');try{const r=await fetch(`/api/available-starts?service_ids=${ids}&date=${state.date}&master_slug=${encodeURIComponent(slug)}`);const d=await r.json();if(req===state.request)renderTimes(d.available||[])}catch(e){if(req===state.request)renderTimes([],'Не удалось загрузить время. Проверьте соединение и повторите.') }}
  function chooseTime(t){state.time=t;document.querySelectorAll('.time').forEach(el=>el.classList.toggle('selected',el.textContent===t));total()}
  async function book(){if(!state.selected.size||!state.date||!state.time)return;try{const me=await fetch('/api/auth/me');if(!me.ok){savePendingBooking();const link=$('registerFromMaster');if(link)link.href='/register?next='+encodeURIComponent(registrationTarget());$('authBox').style.display='block';$('bookingStatus').textContent='Войдите или зарегистрируйтесь, чтобы завершить запись.';$('authBox').scrollIntoView({behavior:'smooth',block:'nearest'});return}await submitBooking()}catch(e){$('bookingStatus').textContent='Проблема с соединением. Попробуйте ещё раз.'}}
  async function loginAndBook(){const r=await post('/api/auth/login',{phone:$('phone').value,password:$('password').value});const d=await r.json();if(!r.ok){$('bookingStatus').textContent=d.error||'Не удалось войти';return}await submitBooking()}
  async function submitBooking(){const r=await post('/api/appointments',{master_slug:slug,service_ids:[...state.selected],date:state.date,start_time:state.time});const d=await r.json();if(!r.ok){$('bookingStatus').textContent=d.error||'Не удалось записаться';if(r.status===409)loadTimes();return}$('bookingStatus').innerHTML='Вы записаны! Мастер увидит вашу заявку. <a href="/profile" style="color:#e4b98e">Перейти в личный кабинет</a>';$('bookBtn').disabled=true;$('authBox').style.display='none'}
  async function load(){try{const r=await fetch('/api/public/master/'+encodeURIComponent(slug));if(!r.ok){$('content').textContent='Мастер не найден';return}const d=await r.json();render(d);if(d.settings?.booking!==false){const dr=await fetch('/api/workdays?master_slug='+encodeURIComponent(slug));state.days=await dr.json();renderDates();restorePendingBooking()}}catch(e){$('content').textContent='Не удалось загрузить страницу. Проверьте интернет и обновите страницу.'}}
  load();
</script><script>if('serviceWorker' in navigator){window.addEventListener('load',()=>navigator.serviceWorker.register('/static/sw.js').catch(()=>{}));}</script></body></html>
"""


if __name__ == "__main__":
    from waitress import serve
    with app.app_context():
        enable_wal()
        db.create_all()
        # Совместимая миграция старой SQLite-базы: добавляем поля перехода из уведомлений.
        columns = {row[1] for row in db.session.execute(text("PRAGMA table_info(notification)")).fetchall()}
        if "category" not in columns:
            db.session.execute(text("ALTER TABLE notification ADD COLUMN category VARCHAR(30) NOT NULL DEFAULT 'general'"))
        if "target_url" not in columns:
            db.session.execute(text("ALTER TABLE notification ADD COLUMN target_url VARCHAR(500) NOT NULL DEFAULT '/cabinet'"))
        message_columns = {row[1] for row in db.session.execute(text("PRAGMA table_info(message)")).fetchall()}
        if "delivered_at" not in message_columns:
            db.session.execute(text("ALTER TABLE message ADD COLUMN delivered_at DATETIME"))
        if "read_at" not in message_columns:
            db.session.execute(text("ALTER TABLE message ADD COLUMN read_at DATETIME"))
        # Старые прочитанные сообщения получают дату прочтения для корректных статусов.
        db.session.execute(text("UPDATE message SET read_at = created_at WHERE is_read = 1 AND read_at IS NULL"))
        db.session.commit()
    serve(app, host="0.0.0.0", port=5000, threads=8)