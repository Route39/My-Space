import asyncio
import calendar
from dotenv import load_dotenv
from pathlib import Path
import os

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, File, UploadFile
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import logging
import base64
import mimetypes
from pydantic import BaseModel, Field
from typing import List, Optional, Literal
import uuid
import bcrypt
import jwt
import re
import math
from pymongo.errors import DuplicateKeyError
from datetime import datetime, timezone, timedelta, date
import certifi

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(
    mongo_url,
    tlsCAFile=certifi.where(),
    maxPoolSize=100,          # Handles high concurrent staff punch-ins simultaneously
    minPoolSize=10,           # Keep warm connections ready for instant responses
    maxIdleTimeMS=45000,
    serverSelectionTimeoutMS=5000,
)
db = client[os.environ['DB_NAME']]

JWT_SECRET = os.environ['JWT_SECRET']
JWT_ALG = "HS256"

app = FastAPI()
api = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("attendy")


# ---------------- helpers ----------------
def uid() -> str:
    return str(uuid.uuid4())


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    return datetime.now(IST)


def today_str() -> str:
    return now_ist().date().isoformat()


def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()


def verify_password(p: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(p.encode(), h.encode())
    except Exception:
        return False


def create_token(user_id: str, email: str, role: str, org_id: Optional[str] = None, tv: int = 0) -> str:
    payload = {"sub": user_id, "email": email, "role": role, "org_id": org_id,
               "exp": now_utc() + timedelta(days=7), "tv": tv}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


async def get_current_user(request: Request) -> dict:
    token = None
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    user.pop("password_hash", None)
    if payload.get("tv", 0) != user.get("token_version", 0):
        raise HTTPException(status_code=401, detail="Session expired. Please log in again.")
    if user.get("role") != "super_admin":
        company = await db.companies.find_one({"id": user.get("org_id")}, {"_id": 0, "active": 1})
        if company is None or not company.get("active", True):
            raise HTTPException(status_code=401, detail="This workspace is inactive. Please contact support.")
    await ensure_emp_active(user, request.url.path, request.method)
    return user


def require_roles(*roles):
    async def dep(user: dict = Depends(get_current_user)):
        allowed = list(roles)
        if "admin" in allowed and "admin_staff" not in allowed:
            allowed.append("admin_staff")
        if user["role"] not in allowed:
            raise HTTPException(status_code=403, detail="Not allowed")
        return user
    return dep


async def create_notification(user_id: str, ntype: str, message: str):
    await db.notifications.insert_one({
        "id": uid(), "user_id": user_id, "type": ntype,
        "message": message, "read": False,
        "created_at": now_utc().isoformat(),
    })


async def log_activity(org_id: str, message: str):
    await db.activities.insert_one({
        "id": uid(), "org_id": org_id, "message": message,
        "created_at": now_utc().isoformat(),
    })


# ---------------- models ----------------
class LoginIn(BaseModel):
    username: str
    password: str
    tenant_slug: Optional[str] = None


class SignupIn(BaseModel):
    company_name: str
    slug: str
    admin_name: str
    admin_email: str
    password: str


class PlatformStatusIn(BaseModel):
    active: bool


class EmployeeIn(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    department: str = ""
    designation: str = ""
    joining_date: str = ""
    team_leader_id: Optional[str] = None
    photo: str = ""
    monthly_salary: float = 0
    salary_type: str = "Monthly"
    shift_id: Optional[str] = None
    location: str = ""
    work_mode: str = "Office"
    role: Literal["staff", "team_leader", "admin_staff", "admin"] = "staff"
    password: Optional[str] = None


class UserProfileUpdateIn(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    designation: Optional[str] = None
    location: Optional[str] = None
    joining_date: Optional[str] = None
    salary_type: Optional[str] = None


class AnnouncementIn(BaseModel):
    title: str
    type: str
    message: str
    link_url: Optional[str] = None
    image_data: Optional[str] = None
    duration_days: int = 2
    expiry_date: Optional[str] = None
    expiry_time: Optional[str] = None

class NoticeIn(BaseModel):
    message: str
    duration_hours: int = 24
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    from_time: Optional[str] = None
    to_time: Optional[str] = None



class LocationIn(BaseModel):
    name: str

class DepartmentIn(BaseModel):
    name: str


class DesignationIn(BaseModel):
    name: str


class ShiftIn(BaseModel):
    name: str
    start_time: str
    end_time: str
    grace_minutes: int = 10
    auto_checkout_hours: float = 10


class AttendanceEditIn(BaseModel):
    check_in: Optional[str] = None
    check_out: Optional[str] = None
    status: Optional[str] = None


class LeaveIn(BaseModel):
    leave_type: str
    from_date: str
    to_date: str
    reason: str = ""
    category: str = "Full Day"
    half_day_type: Optional[str] = None
    permission_hours: Optional[str] = None
    permission_minutes: Optional[str] = None
    permission_from: Optional[str] = None
    permission_to: Optional[str] = None
class ChatMsgIn(BaseModel):
    message: str = ""
    attachment_url: Optional[str] = None
    attachment_name: Optional[str] = None
    attachment_type: Optional[str] = None
    mentions: List[str] = []
    recipient_id: str = "group"

class TaskIn(BaseModel):
    title: str
    description: str = ""
    assignee_id: Optional[str] = None
    due_date: Optional[str] = None
    priority: str = "Medium"
    checklist: List[str] = []
    status: str = "todo"


class TaskUpdateIn(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    assignee_id: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None


class StatusIn(BaseModel):
    status: str


class ChecklistToggleIn(BaseModel):
    item_id: str
    done: bool


class ChecklistAddIn(BaseModel):
    text: str


class CommentIn(BaseModel):
    text: str


class CompanyIn(BaseModel):
    late_excuses_per_month: int | None = None
    late_penalty: Optional[str] = None
    half_day_after: Optional[str] = None
    permissions_per_month: int | None = None
    name: Optional[str] = None
    address: Optional[str] = None
    logo: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    brand_color: Optional[str] = None
    geofence_enabled: Optional[bool] = None
    office_lat: Optional[float] = None
    office_lng: Optional[float] = None
    office_radius_m: Optional[int] = None


class PayrollStatusIn(BaseModel):
    status: str


class SalaryIn(BaseModel):
    monthly_salary: float
    salary_type: str = "Monthly"


# ---------------- shift/attendance logic ----------------
def parse_hm(t: str):
    h, m = t.split(":")
    return int(h), int(m)


async def get_employee_for_user(user: dict) -> Optional[dict]:
    if user.get("employee_id_ref"):
        return await db.employees.find_one({"id": user["employee_id_ref"]}, {"_id": 0})
    return await db.employees.find_one({"user_id": user["id"]}, {"_id": 0})


INACTIVE_EXEMPT_ROLES = ("admin", "super_admin")
# Inactive staff can still log in and view only these (their old payslips)
INACTIVE_ALLOWED_PATHS = ("/api/auth/", "/api/payroll/me", "/api/payslip/")


async def refresh_rejoins(org_id: Optional[str] = None):
    """Auto-activate inactive staff whose rejoin date has arrived."""
    q = {"status": "Inactive", "rejoin_date": {"$ne": None, "$lte": today_str()}}
    if org_id:
        q["org_id"] = org_id
    async for e in db.employees.find(q, {"_id": 0, "id": 1, "rejoin_date": 1}):
        await db.employees.update_one({"id": e["id"]}, {
            "$set": {"status": "Active", "rejoined_on": e["rejoin_date"]},
            "$push": {"status_history": {"action": "Rejoined", "date": e["rejoin_date"],
                                         "by": "System", "at": now_utc().isoformat()}}})


async def ensure_emp_active(user: dict, path: str = "", method: str = "GET"):
    """Inactive staff: block everything (check-in, chat, notices, leave...) except old payslips."""
    if user.get("role") in INACTIVE_EXEMPT_ROLES:
        return
    if path.startswith(INACTIVE_ALLOWED_PATHS) or method == "GET":
        return  # view-only: can see previous records
    emp = await get_employee_for_user(user)
    if not emp or emp.get("status", "Active") != "Inactive":
        return
    rd = emp.get("rejoin_date")
    if rd and rd <= today_str():
        await refresh_rejoins(emp.get("org_id"))
        return
    raise HTTPException(status_code=403, detail="Your account is inactive. You can only view your previous records.")


async def inactive_cutoff(user: dict) -> Optional[datetime]:
    """Inactive staff: nothing created after this moment reaches them."""
    if user.get("role") in INACTIVE_EXEMPT_ROLES:
        return None
    emp = await get_employee_for_user(user)
    if not emp or emp.get("status") != "Inactive":
        return None
    try:
        return datetime.fromisoformat(emp["inactive_at"])
    except Exception:
        return datetime.fromisoformat(f"{emp.get('relieving_date') or today_str()}T00:00:00").replace(tzinfo=IST)


def _cut(c: Optional[datetime], ist: bool = False) -> Optional[str]:
    return None if c is None else (c.astimezone(IST) if ist else c.astimezone(timezone.utc)).isoformat()


AUTO_CHECKOUT_HOURS = 11  # default: auto checkout after 10 hrs from check-in


def shift_auto_hours(shift: Optional[dict]) -> float:
    try:
        h = float((shift or {}).get("auto_checkout_hours") or AUTO_CHECKOUT_HOURS)
        return h if h > 0 else AUTO_CHECKOUT_HOURS
    except (TypeError, ValueError):
        return AUTO_CHECKOUT_HOURS


from pathlib import Path
SELFIE_DIR = Path(__file__).parent / "uploads" / "selfies"

# ---------------- upload checks ----------------
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"                 # old Office files (also password-protected new ones)
_ZIP = (b"PK\x03\x04", b"PK\x05\x06")
FILE_SIGNATURES = {
    ".pdf": (b"%PDF",), ".rtf": (b"{\\rtf",), ".rar": (b"Rar!\x1a\x07",), ".zip": _ZIP, ".odt": _ZIP,
    ".doc": (_OLE,), ".xls": (_OLE,), ".ppt": (_OLE,),
    ".docx": _ZIP + (_OLE,), ".xlsx": _ZIP + (_OLE,), ".pptx": _ZIP + (_OLE,),
}
TEXT_EXTS = (".txt", ".csv", ".json")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")

def image_mime(data: bytes) -> Optional[str]:
    """Real image type, read from the first bytes of the file."""
    if data.startswith(b"\xff\xd8\xff"): return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"): return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")): return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return "image/webp"
    return None

async def read_upload(file: UploadFile, max_bytes: int, too_big: str) -> bytes:
    """Read in pieces and stop as soon as the limit is crossed."""
    data = bytearray()
    while chunk := await file.read(64 * 1024):
        data.extend(chunk)
        if len(data) > max_bytes:
            raise HTTPException(status_code=400, detail=too_big)
    return bytes(data)

def check_file_type(filename: str, data: bytes) -> str:
    """Allow only listed extensions whose content matches. Returns the content type to store."""
    ext = Path(filename or "").suffix.lower()
    mime = None
    if ext in IMAGE_EXTS:
        mime = image_mime(data)
    elif ext in TEXT_EXTS:
        if b"\x00" not in data or data.startswith((b"\xff\xfe", b"\xfe\xff")):
            mime = {".txt": "text/plain", ".csv": "text/csv", ".json": "application/json"}[ext]
    elif ext in FILE_SIGNATURES and data.startswith(FILE_SIGNATURES[ext]):
        mime = mimetypes.guess_type("f" + ext)[0] or "application/octet-stream"
    if not mime:
        raise HTTPException(status_code=400, detail="File type not allowed")
    return mime

def check_image_data_url(value: str, max_bytes: int, allowed: tuple, error: str):
    """For images sent as data:image/...;base64 text."""
    try:
        head, b64 = value.split(",", 1)
        if not head.startswith("data:image/") or not head.endswith(";base64") or len(b64) > max_bytes * 4 // 3 + 4:
            raise ValueError
        ok = image_mime(base64.b64decode(b64, validate=True)) in allowed
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(status_code=400, detail=error)

FIRST_HALF_LEAVE_START = "13:30"  # 1st-half leave: check in by 13:30 (+ shift grace)


def compute_status(check_in_iso: str, shift: Optional[dict]) -> str:
    ci = datetime.fromisoformat(check_in_iso)
    if shift and shift.get("start_time"):
        sh, sm = parse_hm(shift["start_time"])
        grace = shift.get("grace_minutes", 10)
    else:
        sh, sm = 9, 30
        grace = 10
        
    start = ci.replace(hour=sh, minute=sm, second=0, microsecond=0)
    if ci.replace(second=0, microsecond=0) > start + timedelta(minutes=grace):
        return "Late"
    return "Present"


LATE_EXCUSES_PER_MONTH = 2
PERMISSIONS_PER_MONTH = 2


async def get_policy(org_id: str) -> tuple:
    """Admin-set monthly limits per company; falls back to defaults above."""
    c = await db.companies.find_one({"id": org_id}, {"_id": 0, "late_excuses_per_month": 1, "permissions_per_month": 1}) or {}
    return (int(c.get("late_excuses_per_month", LATE_EXCUSES_PER_MONTH)),
            int(c.get("permissions_per_month", PERMISSIONS_PER_MONTH)))


LATE_PENALTY = "Half Day"
HALF_DAY_AFTER = "11:30"


async def get_late_rules(org_id: str) -> tuple:
    """Status after excuses run out, and the time after which check-in is Half Day."""
    c = await db.companies.find_one({"id": org_id}, {"_id": 0, "late_penalty": 1, "half_day_after": 1}) or {}
    return (c.get("late_penalty") or LATE_PENALTY, c.get("half_day_after") or HALF_DAY_AFTER)


def permission_covers(leave: dict, check_in: str, shift: Optional[dict]) -> bool:
    """True if this permission covers the shift start and the employee came by its end (+ grace)."""
    if not (leave.get("permission_from") and leave.get("permission_to")):
        return False
    s = shift or {}
    sh, sm = parse_hm(s.get("start_time") or "09:30")
    fh, fm = parse_hm(leave["permission_from"])
    th, tm = parse_hm(leave["permission_to"])
    grace = s.get("grace_minutes", 10)
    ci = datetime.fromisoformat(check_in)
    return fh * 60 + fm <= sh * 60 + sm + grace and ci.hour * 60 + ci.minute <= th * 60 + tm + grace


async def refresh_month_lates(employee_id: str, org_id: str, month: str):
    """Lates covered by a pending/approved permission don't count; later lates are renumbered. Admin-set statuses stay."""
    emp = await db.employees.find_one({"id": employee_id, "org_id": org_id}, {"_id": 0}) or {}
    shift = await db.shifts.find_one({"id": emp.get("shift_id")}, {"_id": 0}) if emp.get("shift_id") else None
    limit, _ = await get_policy(org_id)
    penalty, _ = await get_late_rules(org_id)
    perms = {}
    for l in await db.leaves.find({"employee_id": employee_id, "org_id": org_id, "category": "Permission",
                                   "status": {"$in": ["Pending", "Approved"]}, "from_date": {"$regex": f"^{month}"}}, {"_id": 0}).to_list(100):
        perms.setdefault(l["from_date"][:10], []).append(l)
    rows = await db.attendance.find({"employee_id": employee_id, "org_id": org_id, "date": {"$regex": f"^{month}"},
                                     "check_in": {"$nin": [None, ""]}}, {"_id": 0}).sort("date", 1).to_list(100)
    count, changed = 0, False
    for a in rows:
        st, manual = a.get("status"), bool(a.get("is_manual"))
        today_perms = perms.get(a["date"][:10], [])
        covered = any(permission_covers(l, a["check_in"], shift) for l in today_perms)
        late = st == "Late" or bool(a.get("late_checkin"))
        by_late = not manual and (st == "Late" or (st == penalty and str(a.get("status_reason") or "").startswith("Late check-in no.")))
        sets, clear_reason = {}, False
        if late and covered and not (manual and st == "Late"):
            late, changed = False, True
            sets = {"late_checkin": False, "late_excused": True}
            if by_late:
                sets["status"], clear_reason = "Present", True
        elif a.get("late_excused") and not covered and not manual:  # permission was rejected or moved
            late, changed = True, True
            sets = {"late_checkin": True, "late_excused": False}
            by_late = st in ("Present", "Permission", "Late")
        elif st == "Permission" and not today_perms and not manual:
            if late:
                by_late = changed = True
            else:
                sets["status"] = "Present"
        if late:
            count += 1
            if changed and by_late:
                sets["status"] = penalty if count > limit else "Late"
                if sets["status"] == "Late":
                    clear_reason = True
                else:
                    sets.update(status_reason=f"Late check-in no. {count} this month (only {limit} allowed)", status_reason_by="System")
        if sets:
            upd = {"$set": sets}
            if clear_reason:
                upd["$unset"] = {"status_reason": "", "status_reason_by": "", "status_reason_at": ""}
            await db.attendance.update_one({"id": a["id"]}, upd)


async def safe_refresh_lates(employee_id: str, org_id: str, month: str):
    try:
        await refresh_month_lates(employee_id, org_id, month)
    except Exception as e:  # never block check-in or leave approval
        print("late refresh failed:", e)


def is_week_off(date_str: str) -> bool:
    return date.fromisoformat(date_str).weekday() == 6


def hours_between(ci: str, co: str) -> float:
    a = datetime.fromisoformat(ci)
    b = datetime.fromisoformat(co)
    return round(max(0.0, (b - a).total_seconds() / 3600), 2)


# ---------------- multi-tenant helpers ----------------
RESERVED_SLUGS = {"www", "app", "admin", "api", "support", "billing", "help", "status",
                  "mail", "assets", "cdn", "static", "platform", "dashboard", "login",
                  "signup", "register", "onboarding", "super", "root", "system", "attendy"}
SLUG_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$')


def validate_slug(slug: str) -> str:
    s = (slug or "").lower().strip()
    if not SLUG_RE.match(s):
        raise HTTPException(status_code=400, detail="Slug must be 3-32 chars: lowercase letters, numbers or hyphens")
    if s in RESERVED_SLUGS:
        raise HTTPException(status_code=400, detail="This workspace name is reserved")
    return s


async def create_organization(name, slug, admin_name, admin_email, password,
                              brand_color="#059669", email="", phone="", address=""):
    admin_email = (admin_email or "").lower().strip()
    if await db.users.find_one({"email": admin_email}):
        raise HTTPException(status_code=400, detail="Email already registered")
    if await db.companies.find_one({"slug": slug}):
        raise HTTPException(status_code=400, detail="Workspace slug already taken")
    org_id = uid()
    try:
        await db.companies.insert_one({
            "id": org_id, "name": name, "slug": slug, "logo": "",
            "email": email or admin_email, "phone": phone, "address": address,
            "brand_color": brand_color, "active": True, "created_at": now_utc().isoformat(),
        })
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Workspace slug already taken")
    for d in ["Sales", "Support", "Engineering", "Operations", "HR"]:
        await db.departments.insert_one({"id": uid(), "org_id": org_id, "name": d})
    for d in ["Executive", "Senior Executive", "Team Lead", "Manager", "Associate"]:
        await db.designations.insert_one({"id": uid(), "org_id": org_id, "name": d})
    shift_id = uid()
    await db.shifts.insert_one({"id": shift_id, "org_id": org_id, "name": "General Shift",
                                "start_time": "09:30", "end_time": "18:30", "grace_minutes": 10})
    await db.shifts.insert_one({"id": uid(), "org_id": org_id, "name": "Permission Shift",
                                "start_time": "10:00", "end_time": "19:00", "grace_minutes": 10})
    emp_id, user_id = uid(), uid()
    await db.employees.insert_one({
        "id": emp_id, "org_id": org_id, "user_id": user_id, "employee_code": "EMP1000",
        "name": admin_name, "email": admin_email, "phone": phone, "department": "HR",
        "designation": "Manager", "joining_date": now_utc().date().isoformat(),
        "team_leader_id": None, "photo": "", "monthly_salary": 0, "salary_type": "Monthly",
        "shift_id": shift_id, "location": "", "status": "Active",
    })
    await db.users.insert_one({
        "id": user_id, "org_id": org_id, "email": admin_email, "password_hash": await asyncio.to_thread(hash_password, password),
        "name": admin_name, "role": "admin", "employee_id_ref": emp_id, "created_at": now_utc().isoformat(),
    })
    return org_id, user_id


async def run_migrations():
    """Idempotent: backfill tenant fields, super admin, and a 2nd demo org."""
    async for c in db.companies.find({}):
        upd = {}
        # Backfill 'id' if missing (old records may only have _id)
        if not c.get("id"):
            upd["id"] = str(c["_id"])
            c["id"] = upd["id"]
        if not c.get("slug"):
            base = re.sub(r'[^a-z0-9]', '', (c.get("name", "org").lower().split() or ["org"])[0])[:20] or "org"
            slug, i = base, 1
            while await db.companies.find_one({"slug": slug, "id": {"$ne": c["id"]}}):
                i += 1
                slug = f"{base}{i}"
            upd["slug"] = slug
        for k, v in {"brand_color": "#059669", "active": True, "email": "", "phone": "",
                     "logo": c.get("logo", ""), "created_at": now_utc().isoformat()}.items():
            if k not in c:
                upd[k] = v
        if upd:
            await db.companies.update_one({"_id": c["_id"]}, {"$set": upd})
    async for c in db.companies.find({}):
        oid = c.get("id") or str(c["_id"])
        await db.shifts.update_one(
            {"org_id": oid, "name": "Permission Shift"},
            {"$setOnInsert": {"id": uid(), "start_time": "10:00", "end_time": "19:00", "grace_minutes": 10}},
            upsert=True)
    await db.companies.update_one({"name": "Route39 Technologies"}, {"$set": {"slug": "route39"}})
    super_password = os.environ.get("SUPER_ADMIN_PASSWORD", "")
    if super_password and not await db.users.find_one({"role": "super_admin"}):
        await db.users.insert_one({"id": uid(), "org_id": None, "email": "platform@attendy.in",
                                   "password_hash": hash_password(super_password), "name": "Platform Admin",
                                   "role": "super_admin", "employee_id_ref": None, "created_at": now_utc().isoformat()})
    demo_password = os.environ.get("DEMO_ADMIN_PASSWORD", "")
    if demo_password and not await db.companies.find_one({"slug": "demo"}):
        try:
            await create_organization("Demo Company", "demo", "Demo Admin", "demo@attendy.app", demo_password, address="Demo Street, Mumbai")
        except Exception:
            pass
    try:
        await db.companies.create_index("slug", unique=True)
    except Exception:
        pass
    # Drop legacy unique index on user_id if it exists (causes null-key conflicts)
    try:
        await db.users.drop_index("user_id_1")
    except Exception:
        pass
    await db.myspace_items.update_many({"status": {"$exists": False}}, {"$set": {"status": "new"}})


# ---------------- tenant (public) routes ----------------
@api.get("/tenant/{slug}")
async def resolve_tenant(slug: str):
    c = await db.companies.find_one({"slug": slug.lower().strip()},
                                    {"_id": 0, "id": 1, "name": 1, "slug": 1, "logo": 1, "brand_color": 1, "active": 1})
    if not c:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return c


@api.get("/onboarding/slug-available/{slug}")
async def slug_available(slug: str):
    s = (slug or "").lower().strip()
    try:
        validate_slug(s)
    except HTTPException as e:
        return {"available": False, "reason": e.detail}
    exists = await db.companies.find_one({"slug": s})
    return {"available": not bool(exists), "reason": "Already taken" if exists else "Available"}


@api.post("/onboarding/signup")
async def signup(body: SignupIn):
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    slug = validate_slug(body.slug)
    if len(body.password or "") < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    org_id, user_id = await create_organization(body.company_name, slug, body.admin_name, body.admin_email, body.password)
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    user.pop("password_hash", None)
    token = create_token(user_id, user["email"], "admin", org_id)
    return {"token": token, "user": user, "company": {"slug": slug, "name": body.company_name}}


# ---------------- platform (super admin) routes ----------------
@api.get("/platform/companies")
async def platform_companies(user: dict = Depends(require_roles("super_admin"))):
    out = []
    async for c in db.companies.find({}, {"_id": 0}):
        c["employee_count"] = await db.employees.count_documents({"org_id": c["id"]})
        c["user_count"] = await db.users.count_documents({"org_id": c["id"]})
        out.append(c)
    return out


@api.put("/platform/companies/{org_id}/status")
async def platform_set_status(org_id: str, body: PlatformStatusIn, user: dict = Depends(require_roles("super_admin"))):
    existing = await db.companies.find_one({"id": org_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Company not found")
    await db.companies.update_one({"id": org_id}, {"$set": {"active": body.active}})
    return await db.companies.find_one({"id": org_id}, {"_id": 0})


# ---------------- auth routes ----------------
@api.post("/auth/login")
async def login(body: LoginIn):
    username = body.username.lower().strip()
    import re as _re
    _d = _re.sub(r"\D", "", username)[-10:]
    _ph = [username] + ([_d, "+91" + _d, "91" + _d, "+91 " + _d] if len(_d) == 10 else [])
    user = await db.users.find_one({"$or": [{"email": username}, {"phone": {"$in": _ph}}]})
    if not user or not await asyncio.to_thread(verify_password, body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid mobile number or password")
    if user["role"] != "super_admin":
        company = await db.companies.find_one({"id": user.get("org_id")})
        if not company:
            raise HTTPException(status_code=403, detail="Workspace not found")
        if not company.get("active", True):
            raise HTTPException(status_code=403, detail="This workspace is inactive. Please contact support.")
        if body.tenant_slug and company.get("slug") != body.tenant_slug.lower().strip():
            raise HTTPException(status_code=403, detail="This account belongs to a different workspace")
    token = create_token(user["id"], user["email"], user["role"], user.get("org_id"), user.get("token_version", 0))
    user.pop("password_hash", None)
    user.pop("_id", None)
    return {"token": token, "user": user}


@api.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if emp and emp.get("status") == "Inactive" and emp.get("rejoin_date") and emp["rejoin_date"] <= today_str():
        await refresh_rejoins(emp.get("org_id"))
        emp = await get_employee_for_user(user)
    return {"user": user, "employee": emp}


@api.post("/auth/logout")
async def logout(user: dict = Depends(get_current_user)):
    return {"ok": True}


# ---------------- company / settings ----------------
async def get_org(user: dict) -> str:
    return user["org_id"]


@api.get("/company")
async def get_company(user: dict = Depends(get_current_user)):
    return await db.companies.find_one({"id": user["org_id"]}, {"_id": 0})


@api.put("/company")
async def update_company(body: CompanyIn, user: dict = Depends(require_roles("admin"))):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    for k in ("late_excuses_per_month", "permissions_per_month"):
        if k in upd and not 0 <= upd[k] <= 31:
            raise HTTPException(status_code=400, detail=f"{k} must be between 0 and 31")
    if "late_penalty" in upd and upd["late_penalty"] != "Half Day":
        raise HTTPException(status_code=400, detail="late_penalty must be Half Day")
    if "half_day_after" in upd:
        try:
            parse_hm(upd["half_day_after"])
        except Exception:
            raise HTTPException(status_code=400, detail="half_day_after must be HH:MM")
    await db.companies.update_one({"id": user["org_id"]}, {"$set": upd})
    return await db.companies.find_one({"id": user["org_id"]}, {"_id": 0})


@api.get("/departments")
async def list_departments(user: dict = Depends(get_current_user)):
    return await db.departments.find({"org_id": user["org_id"]}, {"_id": 0}).to_list(200)


@api.post("/departments")
async def add_department(body: DepartmentIn, user: dict = Depends(require_roles("admin"))):
    doc = {"id": uid(), "org_id": user["org_id"], "name": body.name}
    await db.departments.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.delete("/departments/{dep_id}")
async def del_department(dep_id: str, user: dict = Depends(require_roles("admin"))):
    await db.departments.delete_one({"id": dep_id, "org_id": user["org_id"]})
    return {"ok": True}


@api.get("/designations")
async def list_designations(user: dict = Depends(get_current_user)):
    return await db.designations.find({"org_id": user["org_id"]}, {"_id": 0}).to_list(200)


@api.post("/designations")
async def add_designation(body: DesignationIn, user: dict = Depends(require_roles("admin"))):
    doc = {"id": uid(), "org_id": user["org_id"], "name": body.name}
    await db.designations.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.delete("/designations/{des_id}")
async def del_designation(des_id: str, user: dict = Depends(require_roles("admin"))):
    await db.designations.delete_one({"id": des_id, "org_id": user["org_id"]})
    return {"ok": True}


@api.get("/locations")
async def list_locations(user: dict = Depends(get_current_user)):
    return await db.locations.find({"org_id": user["org_id"]}, {"_id": 0}).to_list(200)

@api.post("/locations")
async def add_location(body: LocationIn, user: dict = Depends(require_roles("admin"))):
    doc = {"id": uid(), "org_id": user["org_id"], "name": body.name}
    await db.locations.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.delete("/locations/{loc_id}")
async def del_location(loc_id: str, user: dict = Depends(require_roles("admin"))):
    await db.locations.delete_one({"id": loc_id, "org_id": user["org_id"]})
    return {"ok": True}


class LocationBranchIn(BaseModel):
    name: Optional[str] = "Office"
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    radius_m: Optional[int] = 150

class LocationHubIn(BaseModel):
    name: Optional[str] = "Hub"
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    radius_m: Optional[int] = 150

class LocationGeoIn(BaseModel):
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    radius_m: Optional[int] = None
    hub_address: Optional[str] = None
    hub_lat: Optional[float] = None
    hub_lng: Optional[float] = None
    branches: Optional[List[LocationBranchIn]] = None
    hubs: Optional[List[LocationHubIn]] = None


class GeocodeIn(BaseModel):
    address: str


class ReverseGeocodeIn(BaseModel):
    lat: float
    lng: float


GEOCODER_HEADERS = {"User-Agent": "attendy-attendance/1.0 (contact: support@route39.in)"}  # use your own email


async def _nominatim_search(c, q):
    r = await c.get("https://nominatim.openstreetmap.org/search",
                    params={"q": q, "format": "jsonv2", "limit": 1})
    r.raise_for_status()
    data = r.json()
    return data[0] if isinstance(data, list) and data else None


GOOGLE_MAPS_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")


def is_google_maps_url(url) -> bool:
    """True only for Google Maps links on the default port."""
    if url.scheme not in ("http", "https") or url.port is not None or url.userinfo:
        return False
    host, path = url.host.lower(), url.path
    if host in ("maps.app.goo.gl", "maps.google.com", "maps.google.co.in"):
        return True
    if host == "goo.gl":
        return path.startswith("/maps/")
    if host in ("google.com", "www.google.com", "google.co.in", "www.google.co.in"):
        return path == "/maps" or path.startswith("/maps/")
    return False


@api.post("/locations/geocode")
async def geocode_address(body: GeocodeIn, user: dict = Depends(require_roles("admin"))):
    import httpx
    import asyncio
    addr = (body.address or "").strip()
    if len(addr) < 3:
        raise HTTPException(status_code=400, detail="Enter the office address")

    # pasted coordinates, e.g. "12.8459, 77.6599" (copied from Google Maps): used exactly as given
    m = re.match(r"^\s*(-?\d{1,3}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*$", addr)
    if m:
        lat, lng = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lng <= 180:
            return {"lat": lat, "lng": lng, "display_name": "", "approximate": False}

    # Google Maps link (full or short), e.g. https://maps.app.goo.gl/xxxx
    if addr.lower().startswith("http"):
        try:
            url = httpx.URL(addr)
            async with httpx.AsyncClient(timeout=10, follow_redirects=False,
                                         headers={"User-Agent": "Mozilla/5.0"}) as c:
                for _ in range(6):  # the link itself + up to 5 redirects, each one checked
                    if not is_google_maps_url(url):
                        raise HTTPException(status_code=400, detail="Only Google Maps links are allowed")
                    resp = await c.get(url)
                    if not resp.next_request:
                        break
                    url = resp.next_request.url
                else:
                    raise HTTPException(status_code=400, detail="That link redirects too many times")
            final = str(url)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=502, detail="Could not open that link. Please try again.")
        for pat in (r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", r"@(-?\d+\.\d+),(-?\d+\.\d+)",
                    r"[?&](?:q|ll|query)=(-?\d+\.\d+),(-?\d+\.\d+)"):
            mm = re.search(pat, final)
            if mm:
                return {"lat": float(mm.group(1)), "lng": float(mm.group(2)), "display_name": "", "approximate": False}
        raise HTTPException(status_code=404, detail="No location found in that link. Open the place in Google Maps and copy the link again.")

    # 1. Use Google Geocoding API if key configured (most accurate)
    if GOOGLE_MAPS_KEY:
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get("https://maps.googleapis.com/maps/api/geocode/json",
                                params={"address": addr, "key": GOOGLE_MAPS_KEY, "components": "country:in"})
                data = r.json()
                if data.get("status") == "OK" and data.get("results"):
                    res = data["results"][0]
                    loc = res["geometry"]["location"]
                    return {"lat": float(loc["lat"]), "lng": float(loc["lng"]),
                            "display_name": res.get("formatted_address", ""), "approximate": False}
        except Exception as e:
            logger.warning(f"Google geocode warning: {e}")

    # 2. Fallback: OpenStreetMap Nominatim
    parts = [p.strip() for p in addr.replace("\n", ",").split(",") if p.strip()]
    tries = [", ".join(parts[i:]) for i in range(0, max(1, len(parts) - 1))][:4]

    try:
        async with httpx.AsyncClient(timeout=10, headers=GEOCODER_HEADERS) as c:
            for i, q in enumerate(tries):
                if i:
                    await asyncio.sleep(1.1)
                hit = await _nominatim_search(c, q)
                if hit:
                    return {"lat": float(hit["lat"]), "lng": float(hit["lon"]),
                            "display_name": hit.get("display_name", ""), "approximate": i > 0}
    except Exception:
        raise HTTPException(status_code=502, detail="Could not reach the map service. Please try again.")
    raise HTTPException(status_code=404, detail="Address not found. Enter area, city, or paste coordinates like 11.1085, 77.3411.")


async def addr_from_latlng(lat, lng):
    import httpx
    if GOOGLE_MAPS_KEY:
        try:
            async with httpx.AsyncClient(timeout=6) as cl:
                d = (await cl.get("https://maps.googleapis.com/maps/api/geocode/json", params={"latlng": f"{lat},{lng}", "key": GOOGLE_MAPS_KEY})).json()
                if d.get("status") == "OK" and d.get("results"):
                    return d["results"][0]["formatted_address"]
        except Exception as e:
            logger.warning(f"addr_from_latlng google: {e}")
    try:
        async with httpx.AsyncClient(timeout=6, headers=GEOCODER_HEADERS) as cl:
            d = (await cl.get("https://nominatim.openstreetmap.org/reverse", params={"lat": lat, "lon": lng, "format": "jsonv2"})).json()
            return d.get("display_name")
    except Exception:
        return None


_address_tasks = set()


def save_address_later(att_id: str, field: str, lat, lng):
    """Look up the address after the check-in/check-out is saved, so staff do not wait for it."""
    async def run():
        try:
            addr = await addr_from_latlng(lat, lng)
            if addr:
                await db.attendance.update_one({"id": att_id}, {"$set": {field: addr}})
        except Exception as e:
            logging.error(f"Saving {field} failed: {e}")
    t = asyncio.create_task(run())
    _address_tasks.add(t)
    t.add_done_callback(_address_tasks.discard)


@api.post("/locations/reverse")
async def reverse_geocode(body: ReverseGeocodeIn, user: dict = Depends(require_roles("admin"))):
    import httpx
    # 1. Google Reverse Geocoding if key configured
    if GOOGLE_MAPS_KEY:
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get("https://maps.googleapis.com/maps/api/geocode/json",
                                params={"latlng": f"{body.lat},{body.lng}", "key": GOOGLE_MAPS_KEY})
                data = r.json()
                if data.get("status") == "OK" and data.get("results"):
                    return {"address": data["results"][0]["formatted_address"]}
        except Exception as e:
            logger.warning(f"Google reverse geocode warning: {e}")

    # 2. Fallback: OpenStreetMap Nominatim
    try:
        async with httpx.AsyncClient(timeout=10, headers=GEOCODER_HEADERS) as c:
            r = await c.get("https://nominatim.openstreetmap.org/reverse",
                            params={"lat": body.lat, "lon": body.lng, "format": "jsonv2"})
            data = r.json()
            if data and data.get("display_name"):
                return {"address": data["display_name"]}
    except Exception:
        pass
    raise HTTPException(status_code=404, detail="No address found for this location")


class SuggestIn(BaseModel):
    query: str


class PlaceDetailsIn(BaseModel):
    place_id: str




@api.post("/locations/suggest")
async def suggest_places(body: SuggestIn, user: dict = Depends(require_roles("admin"))):
    import httpx
    q = (body.query or "").strip()
    if len(q) < 3:
        return []
    try:
        async with httpx.AsyncClient(timeout=8, headers=GEOCODER_HEADERS) as c:
            if GOOGLE_MAPS_KEY:
                r = await c.get("https://maps.googleapis.com/maps/api/place/autocomplete/json",
                                params={"input": q, "key": GOOGLE_MAPS_KEY, "components": "country:in"})
                data = r.json()
                if data.get("status") not in ("OK", "ZERO_RESULTS"):
                    logger.error(f"Google autocomplete error: {data.get('status')} {data.get('error_message')}")
                    raise HTTPException(status_code=502, detail=data.get("error_message") or f"Google Maps error: {data.get('status')}")
                return [{"description": p["description"], "place_id": p["place_id"], "lat": None, "lng": None}
                        for p in data.get("predictions", [])[:6]]
            # fallback: free OpenStreetMap search (no key needed)
            r = await c.get("https://nominatim.openstreetmap.org/search",
                            params={"q": q, "format": "jsonv2", "limit": 6, "countrycodes": "in"})
            r.raise_for_status()
            return [{"description": h.get("display_name", ""), "place_id": None,
                     "lat": float(h["lat"]), "lng": float(h["lon"])} for h in r.json()]
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=502, detail="Could not reach the map service. Please try again.")


@api.post("/locations/place-details")
async def place_details(body: PlaceDetailsIn, user: dict = Depends(require_roles("admin"))):
    import httpx
    if not GOOGLE_MAPS_KEY:
        raise HTTPException(status_code=400, detail="Google Maps key is not configured")
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get("https://maps.googleapis.com/maps/api/place/details/json",
                            params={"place_id": body.place_id, "key": GOOGLE_MAPS_KEY,
                                    "fields": "geometry,formatted_address"})
        data = r.json()
    except Exception:
        raise HTTPException(status_code=502, detail="Could not reach the map service. Please try again.")
    res = data.get("result") or {}
    loc = (res.get("geometry") or {}).get("location")
    if data.get("status") != "OK" or not loc:
        raise HTTPException(status_code=404, detail=data.get("error_message") or "Place not found")
    return {"lat": loc["lat"], "lng": loc["lng"], "address": res.get("formatted_address", "")}


@api.put("/locations/{loc_id}/geo")
async def set_location_geo(loc_id: str, body: LocationGeoIn, user: dict = Depends(require_roles("admin"))):
    upd = {
        "address": (body.address or "").strip(),
        "lat": body.lat,
        "lng": body.lng,
        "radius_m": body.radius_m or DEFAULT_OFFICE_RADIUS_M,
        "hub_address": (body.hub_address or "").strip(),
        "hub_lat": body.hub_lat,
        "hub_lng": body.hub_lng,
    }
    if body.branches is not None:
        upd["branches"] = [b.model_dump() for b in body.branches]
    if body.hubs is not None:
        upd["hubs"] = [h.model_dump() for h in body.hubs]
    res = await db.locations.update_one({"id": loc_id, "org_id": user["org_id"]}, {"$set": upd})
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Location not found")
    return await db.locations.find_one({"id": loc_id, "org_id": user["org_id"]}, {"_id": 0})


@api.get("/shifts")
async def list_shifts(user: dict = Depends(get_current_user)):
    return await db.shifts.find({"org_id": user["org_id"]}, {"_id": 0}).to_list(200)


@api.post("/shifts")
async def add_shift(body: ShiftIn, user: dict = Depends(require_roles("admin"))):
    doc = {"id": uid(), "org_id": user["org_id"], **body.model_dump()}
    await db.shifts.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/shifts/{shift_id}")
async def update_shift(shift_id: str, body: ShiftIn, user: dict = Depends(require_roles("admin"))):
    existing = await db.shifts.find_one({"id": shift_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
    await db.shifts.update_one({"id": shift_id, "org_id": user["org_id"]}, {"$set": body.model_dump()})
    return await db.shifts.find_one({"id": shift_id, "org_id": user["org_id"]}, {"_id": 0})


# ---------------- employees ----------------
def phone_key(phone: str) -> str:
    """Normalise a mobile number (last 10 digits) so the same person always matches."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


async def remember_emp_code(org_id: str, phone: str, code: str):
    """Remember which employee code belonged to this mobile number (called on delete)."""
    key = phone_key(phone)
    if not key or not code:
        return
    await db.employee_code_registry.update_one(
        {"org_id": org_id, "phone_key": key},
        {"$set": {"employee_code": code, "updated_at": now_utc().isoformat()},
         "$setOnInsert": {"id": uid()}},
        upsert=True,
    )


async def next_emp_code(org_id: str, phone: str = "") -> str:
    # 1) Rejoining staff (same mobile number) get their old employee code back
    key = phone_key(phone)
    if key:
        reg = await db.employee_code_registry.find_one(
            {"org_id": org_id, "phone_key": key}, {"_id": 0})
        if reg and reg.get("employee_code"):
            in_use = await db.employees.find_one(
                {"org_id": org_id, "employee_code": reg["employee_code"]}, {"_id": 0, "id": 1})
            if not in_use:
                return reg["employee_code"]

    # 2) Brand-new staff: same numbering as before, but never reuse a code that is
    #    active or reserved for a deleted staff member
    count = await db.employees.count_documents({"org_id": org_id})
    candidate = 1001 + count
    used = []
    async for e in db.employees.find({"org_id": org_id}, {"_id": 0, "employee_code": 1}):
        used.append(e.get("employee_code") or "")
    async for r in db.employee_code_registry.find({"org_id": org_id}, {"_id": 0, "employee_code": 1}):
        used.append(r.get("employee_code") or "")
    nums = [int(c[3:]) for c in used if c.startswith("EMP") and c[3:].isdigit()]
    if nums:
        candidate = max(candidate, max(nums) + 1)
    return f"EMP{candidate}"


@api.get("/employees")
async def list_employees(user: dict = Depends(get_current_user)):
    await refresh_rejoins(user.get("org_id"))
    if user["role"] == "staff":
        emp = await get_employee_for_user(user)
        return [emp] if emp else []
    q = {"org_id": user["org_id"]}
    if user["role"] == "team_leader":
        emp = await get_employee_for_user(user)
        q = {"org_id": user["org_id"], "$or": [
            {"team_leader_id": emp["id"] if emp else None},
            {"id": emp["id"] if emp else None},
        ]}
    emps = await db.employees.find(q, {"_id": 0}).to_list(500)
    urs = await db.users.find({"org_id": user["org_id"]}, {"_id": 0, "employee_id_ref": 1, "role": 1}).to_list(1000)
    role_map = {u.get("employee_id_ref"): u.get("role") for u in urs}
    for e in emps:
        e["role"] = role_map.get(e["id"], "staff")
    return emps


async def ensure_unique_contact(email: str, phone: str, not_me: dict):
    """Stop two accounts sharing an email or mobile number. Empty values are skipped."""
    if email and await db.users.find_one({**not_me, "email": email}, {"_id": 1}):
        raise HTTPException(status_code=400, detail="Email already exists")
    if phone:
        match = phone
        digits = re.sub(r"\D", "", phone)
        if len(digits) >= 10 and re.fullmatch(r"[\d\s()+-]+", phone):  # same number with or without +91, 0 or spaces
            match = {"$regex": r"^\s*(\+?91|0)?[\s-]*" + r"[\s-]*".join(digits[-10:]) + r"\s*$"}
        if await db.users.find_one({**not_me, "phone": match}, {"_id": 1}):
            raise HTTPException(status_code=400, detail="Phone number already in use")


@api.post("/employees")
async def create_employee(body: EmployeeIn, user: dict = Depends(require_roles("admin"))):
    email = body.email.lower().strip() if body.email else ""
    await ensure_unique_contact(email, body.phone, {})
    emp_id = uid()
    user_id = uid()
    code = await next_emp_code(user["org_id"], body.phone)
    emp = {
        "id": emp_id, "org_id": user["org_id"], "user_id": user_id,
        "employee_code": code, "name": body.name, "email": email,
        "phone": body.phone, "department": body.department,
        "designation": body.designation, "joining_date": body.joining_date or now_utc().date().isoformat(),
        "team_leader_id": body.team_leader_id, "photo": body.photo,
        "monthly_salary": body.monthly_salary, "salary_type": body.salary_type,
        "shift_id": body.shift_id, "location": body.location, 
        "work_mode": body.work_mode, "status": "Active",
    }
    if not body.password or len(body.password) < 8:
        raise HTTPException(400, "Password (min 8 characters) is required")
    for attempt in range(5):
        try:
            await db.employees.insert_one(emp)
            break
        except DuplicateKeyError:
            if attempt == 4:
                raise HTTPException(status_code=409, detail="Could not create an employee code. Please try again.")
            emp.pop("_id", None)
            emp["employee_code"] = await next_emp_code(user["org_id"], body.phone)
    await db.users.insert_one({
        "id": user_id, "org_id": user["org_id"], "email": email, "phone": body.phone,
        "password_hash": await asyncio.to_thread(hash_password, body.password),
        "name": body.name, "role": body.role, "employee_id_ref": emp_id,
        "created_at": now_utc().isoformat(),
    })
    await log_activity(user["org_id"], f"New staff added: {body.name}")
    emp.pop("_id", None)
    return emp


@api.get("/employees/{emp_id}")
async def get_employee(emp_id: str, user: dict = Depends(get_current_user)):
    emp = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Not found")
    if user["role"] == "staff":
        self_emp = await get_employee_for_user(user)
        if not self_emp or self_emp["id"] != emp_id:
            raise HTTPException(status_code=403, detail="Not allowed")
    u = await db.users.find_one({"employee_id_ref": emp_id, "org_id": user["org_id"]}, {"_id": 0, "role": 1})
    emp["role"] = (u or {}).get("role", "staff")
    return emp


@api.put("/employees/{emp_id}")
async def update_employee(emp_id: str, body: EmployeeIn, user: dict = Depends(require_roles("admin"))):
    if body.password and len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    existing = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
    
    email = body.email.lower().strip() if body.email else ""
    upd = body.model_dump(exclude={"password", "role"})
    upd["email"] = email

    # check only values that are being changed, before anything is saved
    login = await db.users.find_one({"employee_id_ref": emp_id, "org_id": user["org_id"]}, {"_id": 0, "email": 1, "phone": 1}) or {}
    await ensure_unique_contact(email if email != (login.get("email") or "").lower() else "",
                                body.phone if body.phone != login.get("phone") else "",
                                {"employee_id_ref": {"$ne": emp_id}})
    if body.password and len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    
    await db.employees.update_one({"id": emp_id, "org_id": user["org_id"]}, {"$set": upd})
    
    user_upd = {"email": email, "phone": body.phone, "name": body.name}
    if body.password:
        user_upd["password_hash"] = await asyncio.to_thread(hash_password, body.password)
    if "role" in body.model_fields_set and body.role:
        user_upd["role"] = body.role
        
    change = {"$set": user_upd}
    if body.password:
        change["$inc"] = {"token_version": 1}
    await db.users.update_one({"employee_id_ref": emp_id, "org_id": user["org_id"]}, change)
    return await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})

class DeactivateIn(BaseModel):
    relieving_date: str = ""
    reason: str = ""


class RejoinIn(BaseModel):
    rejoin_date: str


def _valid_date(d: str):
    try:
        date.fromisoformat(d)
    except Exception:
        raise HTTPException(400, "Invalid date (use YYYY-MM-DD)")


@api.put("/employees/{emp_id}/deactivate")
async def deactivate_employee(emp_id: str, body: DeactivateIn, user: dict = Depends(require_roles("admin"))):
    emp = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not emp:
        raise HTTPException(404, "Not found")
    if emp.get("status") == "Inactive":
        raise HTTPException(400, "Staff is already inactive")
    if user.get("employee_id_ref") == emp_id:
        raise HTTPException(400, "You cannot deactivate yourself")
    rd = body.relieving_date or today_str()
    _valid_date(rd)
    await db.employees.update_one({"id": emp_id}, {
        "$set": {"status": "Inactive", "relieving_date": rd, "inactive_reason": body.reason,
                 "rejoin_date": None, "inactive_at": now_utc().isoformat()},
        "$push": {"status_history": {"action": "Inactive", "date": rd, "reason": body.reason,
                                     "by": user.get("name"), "at": now_utc().isoformat()}}})
    return await db.employees.find_one({"id": emp_id}, {"_id": 0})


@api.put("/employees/{emp_id}/rejoin")
async def rejoin_employee(emp_id: str, body: RejoinIn, user: dict = Depends(require_roles("admin"))):
    emp = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not emp:
        raise HTTPException(404, "Not found")
    if emp.get("status") != "Inactive":
        raise HTTPException(400, "Staff is already active")
    _valid_date(body.rejoin_date)
    hist = {"date": body.rejoin_date, "by": user.get("name"), "at": now_utc().isoformat()}
    if body.rejoin_date <= today_str():
        await db.employees.update_one({"id": emp_id}, {
            "$set": {"status": "Active", "rejoin_date": body.rejoin_date, "rejoined_on": body.rejoin_date},
            "$push": {"status_history": {"action": "Rejoined", **hist}}})
    else:
        await db.employees.update_one({"id": emp_id}, {
            "$set": {"rejoin_date": body.rejoin_date},
            "$push": {"status_history": {"action": "Rejoin scheduled", **hist}}})
    return await db.employees.find_one({"id": emp_id}, {"_id": 0})


@api.delete("/employees/{emp_id}")
async def delete_employee(emp_id: str, user: dict = Depends(require_roles("admin"))):
    existing = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
        
    await remember_emp_code(user["org_id"], existing.get("phone"), existing.get("employee_code"))
    old_users = [u["id"] for u in await db.users.find({"employee_id_ref": emp_id}, {"_id": 0, "id": 1}).to_list(None)]
    selfies = []
    for a in await db.attendance.find({"employee_id": emp_id}, {"_id": 0, "check_in_selfie_id": 1, "check_out_selfie_id": 1}).to_list(None):
        selfies += [x for x in (a.get("check_in_selfie_id"), a.get("check_out_selfie_id")) if x]
    if selfies:
        await db.selfies.delete_many({"id": {"$in": selfies}})
    if old_users:
        for c in ("notifications", "push_subscriptions", "reminder_devices"):
            await db[c].delete_many({"user_id": {"$in": old_users}})
        await db.chat_groups.update_many({"members": {"$in": old_users}}, {"$pull": {"members": {"$in": old_users}}})
    await db.leave_balances.delete_many({"employee_id": emp_id})
    await db.tasks.update_many({"org_id": user["org_id"], "assignee_id": emp_id}, {"$set": {"assignee_id": None}})
    await db.employees.delete_one({"id": emp_id})
    await db.users.delete_one({"employee_id_ref": emp_id})
    await db.attendance.delete_many({"employee_id": emp_id})
    await db.leaves.delete_many({"employee_id": emp_id})
    await db.payroll.delete_many({"employee_id": emp_id})
    
    return {"message": "Staff deleted"}


@api.put("/users/me")
async def update_my_profile(body: UserProfileUpdateIn, user: dict = Depends(get_current_user)):
    updates = {}
    if body.name is not None:
        updates["name"] = body.name
    is_admin = user.get("role") in ("admin", "admin_staff")
    if body.email is not None:
        new_email = body.email.lower().strip()
        if new_email != (user.get("email") or "").lower():
            if new_email and await db.users.find_one({"email": new_email, "id": {"$ne": user["id"]}}, {"_id": 1}):
                raise HTTPException(status_code=409, detail="This email is already used by another account")
        updates["email"] = new_email
    if body.password:
        if len(body.password) < 8:
            raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
        updates["password_hash"] = await asyncio.to_thread(hash_password, body.password)
        
    if body.phone:
        emp = await get_employee_for_user(user)
        if body.phone != (emp or {}).get("phone"):
            await ensure_unique_contact("", body.phone, {"id": {"$ne": user["id"]}})

    if body.phone:
        updates["phone"] = body.phone
    if updates:
        change = {"$set": updates}
        if body.password:
            change["$inc"] = {"token_version": 1}
        await db.users.update_one({"id": user["id"]}, change)
        
    # Update employee details if an employee record exists
    if user.get("employee_id_ref"):
        emp_updates = {}
        if body.name is not None:
            emp_updates["name"] = body.name
        if body.email is not None:
            emp_updates["email"] = updates["email"]
        if body.phone is not None:
            emp_updates["phone"] = body.phone
        if body.department is not None and is_admin:
            emp_updates["department"] = body.department
        if body.designation is not None and is_admin:
            emp_updates["designation"] = body.designation
        if body.location is not None:
            emp_updates["location"] = body.location
        if body.joining_date is not None and user.get("role") in ("admin", "admin_staff"):
            emp_updates["joining_date"] = body.joining_date
        if body.salary_type is not None and is_admin:
            emp_updates["salary_type"] = body.salary_type

        if emp_updates:
            await db.employees.update_one({"id": user["employee_id_ref"]}, {"$set": emp_updates})
            
    doc = await db.users.find_one({"id": user["id"]}, {"_id": 0, "password": 0, "password_hash": 0})
    if body.password:
        doc["token"] = create_token(doc["id"], doc["email"], doc["role"], doc.get("org_id"), doc.get("token_version", 0))
    return doc


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


@api.post("/auth/change-password")
async def change_password(body: ChangePasswordIn, user: dict = Depends(get_current_user)):
    full = await db.users.find_one({"id": user["id"]})
    # 400 (not 401) so the frontend does not treat it as an expired session
    if not full or not await asyncio.to_thread(verify_password, body.current_password or "", full.get("password_hash") or ""):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if len(body.new_password or "") < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
    if body.current_password == body.new_password:
        raise HTTPException(status_code=400, detail="New password must be different")
    version = full.get("token_version", 0) + 1
    new_hash = await asyncio.to_thread(hash_password, body.new_password)
    await db.users.update_one({"id": user["id"]}, {"$set": {"password_hash": new_hash, "token_version": version}})
    return {"ok": True, "token": create_token(user["id"], user["email"], user["role"], user.get("org_id"), version)}


class DeleteAccountIn(BaseModel):
    password: str


@api.post("/users/me/delete")
async def delete_my_account(body: DeleteAccountIn, user: dict = Depends(get_current_user)):
    """Self-service account deletion (Google Play requirement). Requires the account password."""
    full = await db.users.find_one({"id": user["id"]})
    # NOTE: wrong password returns 400 (not 401) so the frontend does not treat it as an expired session.
    if not full or not await asyncio.to_thread(verify_password, body.password or "", full.get("password_hash") or ""):
        raise HTTPException(status_code=400, detail="Incorrect password")
    if user.get("role") == "super_admin":
        raise HTTPException(status_code=403, detail="Platform accounts cannot be deleted here. Please contact support.")
    if user.get("role") == "admin":
        other_admins = await db.users.count_documents(
            {"org_id": user.get("org_id"), "role": "admin", "id": {"$ne": user["id"]}})
        if other_admins == 0:
            raise HTTPException(
                status_code=400,
                detail="You are the only admin of this workspace. Please make another person an admin, or contact support, before deleting your account.")

    emp = await get_employee_for_user(user)
    if emp:
        emp_id = emp["id"]
        await remember_emp_code(user["org_id"], emp.get("phone"), emp.get("employee_code"))
        # Same data removed when an admin deletes a staff member
        selfies = []
        for r in await db.attendance.find({"employee_id": emp_id}, {"_id": 0, "check_in_selfie_id": 1, "check_out_selfie_id": 1}).to_list(None):
            selfies += [x for x in (r.get("check_in_selfie_id"), r.get("check_out_selfie_id")) if x]
        if selfies:
            await db.selfies.delete_many({"id": {"$in": selfies}})
        await db.tasks.update_many({"org_id": user["org_id"], "assignee_id": emp_id}, {"$set": {"assignee_id": None}})
        await db.employees.delete_one({"id": emp_id})
        await db.attendance.delete_many({"employee_id": emp_id})
        await db.leaves.delete_many({"employee_id": emp_id})
        await db.payroll.delete_many({"employee_id": emp_id})
        await db.leave_balances.delete_many({"employee_id": emp_id})
    await db.notifications.delete_many({"user_id": user["id"]})
    for c in ("push_subscriptions", "reminder_devices"):
        await db[c].delete_many({"user_id": user["id"]})
    await db.chat_groups.update_many({"members": user["id"]}, {"$pull": {"members": user["id"]}})
    me = user["id"]
    for c in ("myspace_items", "myspace_files"):
        await db[c].delete_many({"owner_id": me})
    if emp:
        await db.attendance_audit_log.delete_many({"employee_id": emp["id"]})
    direct = {"$or": [{"recipient_id": me}, {"sender_id": me, "recipient_id": {"$nin": [None, "", "group"], "$not": {"$regex": "^grp_"}}}]}
    await db.chats.delete_many(direct)
    await db.users.delete_one({"id": user["id"]})
    return {"message": "Account deleted", "id": user["id"]}


@api.put("/employees/{emp_id}/salary")
async def set_salary(emp_id: str, body: SalaryIn, user: dict = Depends(require_roles("admin"))):
    existing = await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
    await db.employees.update_one({"id": emp_id, "org_id": user["org_id"]},
                                  {"$set": {"monthly_salary": body.monthly_salary, "salary_type": body.salary_type}})
    return await db.employees.find_one({"id": emp_id, "org_id": user["org_id"]}, {"_id": 0})


# ---------------- attendance ----------------
MAX_GPS_ACCURACY_M = 1000     # reject only very weak fixes (e.g. iPhone Precise Location off)
GPS_SLACK_M = 100             # allow GPS error margin up to 100m on top of the radius
DEFAULT_OFFICE_RADIUS_M = 50       # Gold-standard: entrance door & inside office physical boundary
GEOFENCED_WORK_MODES = ("Office",)   # Work from Home / Hybrid staff can check in anywhere


class CheckInIn(BaseModel):
    selfie: Optional[str] = None  # data URL (Operations check-in)
    lat: Optional[float] = None
    lng: Optional[float] = None
    accuracy: Optional[float] = None


def haversine_m(lat1, lng1, lat2, lng2) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


async def release_leave_day(emp: dict, day: str, org_id: str):
    """Employee checked in on an approved full-day leave: drop that day from the leave and give the balance back."""
    if is_week_off(day):
        return
    lv = await db.leaves.find_one({"employee_id": emp["id"], "status": "Approved",
                                   "from_date": {"$lte": day}, "to_date": {"$gte": day},
                                   "category": {"$nin": ["Half Day", "Permission"]},
                                   "leave_type": {"$ne": "Work from Home"},
                                   "worked_dates": {"$ne": day}}, {"_id": 0})
    if not lv:
        return
    days_left = max(0, (lv.get("days") or 1) - 1)
    upd = {"days": days_left, "worked_dates": (lv.get("worked_dates") or []) + [day]}
    if days_left == 0:
        upd.update(status="Cancelled", cancel_reason="Came to work",
                   decided_by=f"{emp['name']} (came to work)", decided_at=datetime.now(timezone.utc).isoformat())
    await db.leaves.update_one({"id": lv["id"]}, {"$set": upd})
    msg = f"{emp['name']} came to work on leave day ({day}), leave adjusted"
    if emp.get("team_leader_id"):
        tl_user = await db.users.find_one({"employee_id_ref": emp["team_leader_id"]})
        if tl_user:
            await create_notification(tl_user["id"], "leave", msg)
    admins = await db.users.find({"org_id": org_id, "role": {"$in": ["admin", "admin_staff"]}}).to_list(20)
    for a in admins:
        await create_notification(a["id"], "leave", msg)
    await log_activity(org_id, msg)


@api.post("/attendance/checkin")
async def checkin(body: Optional[CheckInIn] = None, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        raise HTTPException(status_code=400, detail="No employee profile")
    today = today_str()
    existing = await db.attendance.find_one({"employee_id": emp["id"], "date": today})
    if existing and existing.get("check_in"):
        raise HTTPException(status_code=400, detail="Already checked in")

    is_ops = (emp.get("department") or "").strip().lower() == "operations"
    if is_ops:
        if body is None or body.lat is None or body.lng is None:
            raise HTTPException(status_code=400, detail="Location is required to check in. Turn on GPS and try again.")
        if not body.selfie or not body.selfie.startswith("data:image"):
            raise HTTPException(status_code=400, detail="Selfie is required to check in.")
        check_image_data_url(body.selfie, 3_000_000, ("image/jpeg",), "Invalid photo. Please retake.")
        if len(body.selfie) > 3_000_000:
            raise HTTPException(status_code=400, detail="Photo is too large. Please retake.")
    # ---- office geofence ----
    geo = {}
    company = await db.companies.find_one({"id": user["org_id"]}, {"_id": 0}) or {}
    targets = []
    if (not is_ops and not is_week_off(today) and company.get("geofence_enabled") and (emp.get("work_mode") or "Office") in GEOFENCED_WORK_MODES
            and (emp.get("location") or "").strip().lower() != "remote"
            and not (existing and existing.get("status") == "Work from Home")):
        # Fetch all registered office locations for the company so staff can punch at any office/hub they visit
        all_locs = await db.locations.find({"org_id": user["org_id"]}, {"_id": 0}).to_list(100)
        
        # Build targets across all company offices and hubs
        for loc in all_locs:
            rad = loc.get("radius_m") or DEFAULT_OFFICE_RADIUS_M
            # Main office
            if loc.get("lat") is not None and loc.get("lng") is not None:
                targets.append({"name": loc.get("name", "Office"), "kind": "office",
                                "lat": loc["lat"], "lng": loc["lng"], "radius": rad})
            # Additional offices / branches
            for b in loc.get("branches") or []:
                if b.get("lat") is not None and b.get("lng") is not None:
                    b_name = b.get("name") or "Office"
                    targets.append({"name": f"{loc['name']} ({b_name})", "kind": "office",
                                    "lat": b["lat"], "lng": b["lng"], "radius": b.get("radius_m") or rad})
            # Legacy hub
            if loc.get("hub_lat") is not None and loc.get("hub_lng") is not None:
                targets.append({"name": f"{loc['name']} (Hub)", "kind": "hub",
                                "lat": loc["hub_lat"], "lng": loc["hub_lng"], "radius": rad})
            # Additional hubs
            for h in loc.get("hubs") or []:
                if h.get("lat") is not None and h.get("lng") is not None:
                    h_name = h.get("name") or "Hub"
                    targets.append({"name": f"{loc['name']} ({h_name})", "kind": "hub",
                                    "lat": h["lat"], "lng": h["lng"], "radius": h.get("radius_m") or rad})

        if not targets:
            raise HTTPException(status_code=400, detail="No office GPS coordinates have been configured in Settings yet. Please contact admin.")

    if targets:
        if body is None or body.lat is None or body.lng is None:
            raise HTTPException(status_code=400, detail="Location not received. Allow location access on your device and try again.")
        if body.accuracy is not None and body.accuracy > MAX_GPS_ACCURACY_M:
            raise HTTPException(status_code=400, detail="Your location is not accurate enough. Turn on GPS and Precise Location (iPhone: Settings > Privacy > Location Services > browser > Precise Location ON) and try again.")
        measured = [(haversine_m(body.lat, body.lng, t["lat"], t["lng"]), t) for t in targets]
        inside = [m for m in measured if m[0] <= m[1]["radius"] + min(body.accuracy or 0, GPS_SLACK_M)]
        if not inside:
            closest_dist, closest_target = min(measured, key=lambda m: m[0])
            target_name = closest_target["name"]
            req_radius = closest_target["radius"]
            if closest_dist < 1000:
                dist_str = f"{round(closest_dist)}m"
            else:
                dist_str = f"{(closest_dist / 1000.0):.1f}km"
            msg = f"You are {dist_str} away from {target_name}. Please enter inside within {req_radius}m to check in."
            raise HTTPException(status_code=403, detail=msg)
        dist, hit = min(inside, key=lambda m: m[0])
        geo = {"check_in_lat": body.lat, "check_in_lng": body.lng, "check_in_distance_m": round(dist),
               "check_in_office": hit["name"], "check_in_place": hit["kind"]}
        
    wfh_today = ((emp.get("work_mode") or "Office") not in GEOFENCED_WORK_MODES
                 or (emp.get("location") or "").strip().lower() == "remote"
                 or bool(existing and existing.get("status") == "Work from Home"))
    if wfh_today and not is_week_off(today) and (body is None or body.lat is None or body.lng is None):
        raise HTTPException(status_code=400, detail="Please allow location access to check in (required for Work from Home).")
    if body is not None and body.lat is not None and body.lng is not None:
        geo.setdefault("check_in_lat", body.lat); geo.setdefault("check_in_lng", body.lng)
    shift = await db.shifts.find_one({"id": emp.get("shift_id")}, {"_id": 0}) if emp.get("shift_id") else None
    if is_ops and body and body.selfie:
        selfie_id = uid()
        import base64
        SELFIE_DIR.mkdir(parents=True, exist_ok=True)
        await db.selfies.insert_one({"id": selfie_id, "image": body.selfie})
        geo["check_in_selfie_id"] = selfie_id
    # Approved 1st-half leave today -> late is counted from 13:30 instead of shift start
    hd_leave = await db.leaves.find_one({"category": "Half Day", "employee_id": emp["id"], "status": "Approved", "from_date": today,
                                         "half_day_type": {"$regex": "1st|first", "$options": "i"}}, {"_id": 0, "id": 1})
    if hd_leave:
        shift = {**(shift or {}), "start_time": FIRST_HALF_LEAVE_START}
    # Approved half-day leave today (1st or 2nd half) -> the day is Half Day
    hd_any = await db.leaves.find_one({"category": "Half Day", "employee_id": emp["id"], "status": "Approved", "from_date": today,
                                       "half_day_type": {"$regex": "1st|first|2nd|second", "$options": "i"}}, {"_id": 0, "id": 1})
    ci = now_ist().isoformat()
    status = compute_status(ci, shift)
    # Permission applied for this morning (pending or approved): not late until it ends
    late_excused = False
    if status == "Late" and not is_week_off(today):
        for l in await db.leaves.find({"employee_id": emp["id"], "category": "Permission", "from_date": today,
                                       "status": {"$in": ["Pending", "Approved"]}}, {"_id": 0}).to_list(20):
            if permission_covers(l, ci, shift):
                status, late_excused = "Present", True
    await safe_refresh_lates(emp["id"], user["org_id"], today[:7])
    
    late_limit, _ = await get_policy(user["org_id"])
    late_checkin = False
    late_count = 0
    if is_week_off(today):
        status = "Present"
    elif status == "Late":
        late_checkin = True
        month_prefix = today[:7]
        prior_late = await db.attendance.count_documents({
            "employee_id": emp["id"], "date": {"$regex": f"^{month_prefix}", "$lt": today},
            "$or": [{"status": "Late"}, {"late_checkin": True}],
        })
        late_count = prior_late + 1
        if late_count > late_limit:
            late_penalty, _ = await get_late_rules(user["org_id"])
            status = late_penalty

    hd_reason = None
    if hd_any and not is_week_off(today):
        status = "Half Day"
        hd_reason = {"status_reason": "Half-day leave", "status_reason_by": "System"}

    if existing:
        new_status = status if (hd_reason or existing.get("status") in ("Leave", "Week Off", "Permission", "Absent")) else existing.get("status", status)
        upd = {"check_in": ci, "check_out": None, "hours": 0, "auto_checkout": False, "status": new_status, "late_checkin": late_checkin, "late_excused": late_excused, **geo}
        if hd_reason:
            upd.update(hd_reason)
        elif new_status == "Half Day" and not existing.get("status_reason"):
            upd.update({"status_reason": f"Late check-in no. {late_count} this month (only {late_limit} allowed)", "status_reason_by": "System"})
        res = await db.attendance.update_one({"id": existing["id"], "check_in": {"$in": [None, ""]}}, {"$set": upd})
        if not res.modified_count:
            raise HTTPException(status_code=400, detail="Already checked in")
        if existing.get("status") == "Leave":
            await release_leave_day(emp, today, user["org_id"])
        doc = await db.attendance.find_one({"id": existing["id"]}, {"_id": 0})
    else:
        doc = {"id": uid(), "org_id": user["org_id"], "employee_id": emp["id"],
               "date": today, "check_in": ci, "check_out": None, "hours": 0, "status": status,
               "late_checkin": late_checkin, "late_excused": late_excused, **geo, **({"status_reason": f"Late check-in no. {late_count} this month (only {late_limit} allowed)", "status_reason_by": "System"} if status == "Half Day" else {}), **(hd_reason or {})}
        doc["day_key"] = f"{emp['id']}:{today}"
        try:
            await db.attendance.insert_one(doc)
        except DuplicateKeyError:
            raise HTTPException(status_code=400, detail="Already checked in")
        doc.pop("_id", None)
    if body is not None and body.lat is not None and body.lng is not None:
        save_address_later(doc["id"], "check_in_address", body.lat, body.lng)
    doc["late_count_month"] = late_count
    doc["late_excuses_left"] = max(0, late_limit - late_count) if late_checkin else None

    await log_activity(user["org_id"], f"{emp['name']} checked in")
    doc["server_now"] = now_ist().isoformat()
    return doc


SYS_HALF_DAY = {"status_reason": "System update", "status_reason_by": "System"}
AUTO_CHECKOUT_FREE_DAYS_PER_MONTH = 3


async def auto_checkout_penalty(att: dict) -> dict:
    """First 3 forgotten check-outs in a month stay a full day.
    From the 4th onwards the day is marked Half Day (0.5 day LOP in payslip)."""
    if att.get("status") not in ("Present", "Late"):
        return {}
    month = att["date"][:7]
    prior = await db.attendance.count_documents({
        "employee_id": att["employee_id"], "id": {"$ne": att["id"]},
        "date": {"$regex": f"^{month}"}, "auto_checkout": True})
    if prior >= AUTO_CHECKOUT_FREE_DAYS_PER_MONTH:
        return {"status": "Half Day", "auto_half_day": True, "status_reason": f"Forgot to check out {prior + 1} times this month (only {AUTO_CHECKOUT_FREE_DAYS_PER_MONTH} allowed)", "status_reason_by": "System"}
    return {}


OPS_PROMPT_HOUR = 19        # 7:00 PM IST "Still Working?" prompt (Operations only)
OPS_ANSWER_MINUTES = 30     # time allowed to answer before the normal auto checkout applies
OPS_MAX_OPEN_HOURS = 24     # safety net: answered Yes but never checked out


def ops_prompt_time(ci_dt: datetime) -> Optional[datetime]:
    """7 PM IST on the check-in day. None if they checked in after 7 PM."""
    ci = ci_dt.astimezone(IST)
    prompt = ci.replace(hour=OPS_PROMPT_HOUR, minute=0, second=0, microsecond=0)
    return prompt if ci < prompt else None


def ops_close_time(att: dict, limit: datetime, is_ops: bool) -> datetime:
    """Moment after which an open record is auto closed. The recorded check-out time stays `limit`."""
    if not is_ops:
        return limit
    ci_dt = datetime.fromisoformat(att["check_in"])
    if att.get("still_working"):
        return max(limit, ci_dt + timedelta(hours=OPS_MAX_OPEN_HOURS))
    prompt = ops_prompt_time(ci_dt)
    return max(limit, prompt + timedelta(minutes=OPS_ANSWER_MINUTES)) if prompt else limit


class StillWorkingIn(BaseModel):
    answer: str  # "yes" or "no"


async def ops_pending_prompt(user: dict) -> Optional[dict]:
    """The open attendance record that needs a "Still Working?" answer, else None."""
    emp = await get_employee_for_user(user)
    if not emp or (emp.get("department") or "").strip().lower() != "operations":
        return None
    rows = await db.attendance.find({"employee_id": emp["id"], "check_out": None, "check_in": {"$ne": None}},
                                    {"_id": 0}).sort("date", -1).to_list(1)
    if not rows or rows[0].get("still_working_answer"):
        return None
    att = rows[0]
    shift = await db.shifts.find_one({"id": emp.get("shift_id")}, {"_id": 0}) if emp.get("shift_id") else None
    ci_dt = datetime.fromisoformat(att["check_in"])
    prompt = ops_prompt_time(ci_dt)
    limit = ci_dt + timedelta(hours=shift_auto_hours(shift))
    if not prompt or not (prompt <= now_ist() < ops_close_time(att, limit, True)):
        return None
    return att


@api.get("/attendance/still-working")
async def still_working_status(user: dict = Depends(get_current_user)):
    return {"show": bool(await ops_pending_prompt(user))}


@api.post("/attendance/still-working")
async def still_working_answer(body: StillWorkingIn, user: dict = Depends(get_current_user)):
    if body.answer not in ("yes", "no"):
        raise HTTPException(status_code=400, detail="Invalid answer")
    att = await ops_pending_prompt(user)
    if not att:
        raise HTTPException(status_code=400, detail="This reminder has expired")
    await db.attendance.update_one({"id": att["id"], "check_out": None},
                                   {"$set": {"still_working_answer": body.answer, "still_working": body.answer == "yes"}})
    return {"ok": True}


# ---------------- Operations 7 PM reminder: iPhone web push + Android reminder app ----------------
class PushSubIn(BaseModel):
    subscription: dict


@api.get("/push/public-key")
async def push_public_key(user: dict = Depends(get_current_user)):
    return {"key": os.environ.get("VAPID_PUBLIC_KEY", "")}


@api.post("/push/subscribe")
async def push_subscribe(body: PushSubIn, user: dict = Depends(get_current_user)):
    endpoint = str(body.subscription.get("endpoint") or "")
    if not endpoint.startswith("https://"):
        raise HTTPException(status_code=400, detail="Invalid subscription")
    await db.push_subscriptions.update_one(
        {"endpoint": endpoint},
        {"$set": {"endpoint": endpoint, "user_id": user["id"], "subscription": body.subscription}}, upsert=True)
    return {"ok": True}


async def employees_by_id(rows: list) -> dict:
    ids = list({r["employee_id"] for r in rows})
    if not ids:
        return {}
    return {e["id"]: e for e in await db.employees.find({"id": {"$in": ids}}, {"_id": 0}).to_list(None)}


def ops_prompt_due(rows: list, now) -> list:
    prompts = [(r, ops_prompt_time(datetime.fromisoformat(r["check_in"]))) for r in rows]
    return [r for r, p in prompts if p and now >= p]


async def ops_devices(emps: dict, coll, extra: dict) -> dict:
    """Push devices of Operations staff by employee id, loaded together instead of one by one."""
    ops = [e for e in emps.values() if (e.get("department") or "").strip().lower() == "operations"]
    if not ops:
        return {}
    users = await db.users.find({"$or": [{"employee_id_ref": {"$in": [e["id"] for e in ops]}},
                                         {"id": {"$in": [e["user_id"] for e in ops if e.get("user_id")]}}]},
                                {"_id": 0, "id": 1, "employee_id_ref": 1}).to_list(None)
    by_ref = {u["employee_id_ref"]: u["id"] for u in users if u.get("employee_id_ref")}
    by_id = {u["id"]: u["id"] for u in users}
    devs = {}
    for d in await coll.find({"user_id": {"$in": list(by_id)}, **extra}).to_list(None):
        devs.setdefault(d["user_id"], []).append(d)
    return {e["id"]: devs.get(by_ref.get(e["id"]) or by_id.get(e.get("user_id")), []) for e in ops}


async def send_still_working_pushes():
    private_key = os.environ.get("VAPID_PRIVATE_KEY")
    if not private_key:
        return
    import asyncio
    import json
    from pywebpush import webpush, WebPushException
    now = now_ist()
    rows = await db.attendance.find({"date": today_str(), "check_out": None, "check_in": {"$ne": None},
                                     "still_working_answer": None, "still_working_push_sent": None}).to_list(5000)
    rows = ops_prompt_due(rows, now)
    emps = await employees_by_id(rows)
    emp_subs = await ops_devices(emps, db.push_subscriptions, {})
    for r in rows:
        prompt = ops_prompt_time(datetime.fromisoformat(r["check_in"]))
        if not prompt or now < prompt:
            continue
        emp = emps.get(r["employee_id"])
        if not emp or (emp.get("department") or "").strip().lower() != "operations":
            continue
        subs = emp_subs.get(emp["id"], [])
        if not subs:
            continue
        # claim the record first so the same reminder is never sent twice
        claim = await db.attendance.update_one({"id": r["id"], "still_working_push_sent": None},
                                               {"$set": {"still_working_push_sent": True}})
        if not claim.modified_count:
            continue
        for sub in subs:
            try:
                await asyncio.to_thread(
                    webpush, sub["subscription"],
                    data=json.dumps({"title": "Still Working?", "body": "Tap to answer Yes or No"}),
                    vapid_private_key=private_key,
                    vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com")},
                    ttl=3600, headers={"Urgency": "high"}, timeout=10)
            except WebPushException as e:
                if e.response is not None and e.response.status_code in (404, 410):
                    await db.push_subscriptions.delete_one({"endpoint": sub["endpoint"]})
                else:
                    logging.error(f"Still-working push failed: {e}")
            except Exception as e:
                logging.error(f"Still-working push failed: {e}")


async def still_working_push_loop():
    import asyncio
    while True:
        try:
            await send_still_working_pushes()
        except Exception as e:
            logging.error(f"Error in send_still_working_pushes: {e}")
        await asyncio.sleep(30)


# The Android reminder app gets its own key: the login token expires after 7 days.
# This key only works on the two /reminder/still-working endpoints.
def reminder_hash(token: str) -> str:
    import hashlib
    return hashlib.sha256(token.encode()).hexdigest()


@api.post("/reminder/device")
async def register_reminder_device(user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp or (emp.get("department") or "").strip().lower() != "operations":
        raise HTTPException(status_code=403, detail="This reminder is only for the Operations department")
    import secrets
    token = secrets.token_urlsafe(32)
    full = await db.users.find_one({"id": user["id"]})
    await db.reminder_devices.insert_one({"token_hash": reminder_hash(token), "user_id": user["id"],
                                          "password_hash": full.get("password_hash")})
    return {"device_token": token}


async def reminder_user(request: Request) -> dict:
    token = request.headers.get("X-Reminder-Token", "")
    dev = await db.reminder_devices.find_one({"token_hash": reminder_hash(token)}) if token else None
    u = await db.users.find_one({"id": dev["user_id"]}, {"_id": 0}) if dev else None
    # deleted account or changed password -> the phone must log in again
    if not u or u.get("password_hash") != dev.get("password_hash"):
        raise HTTPException(status_code=401, detail="Please log in again")
    return u


@api.get("/reminder/still-working")
async def reminder_status(user: dict = Depends(reminder_user)):
    return {"show": bool(await ops_pending_prompt(user))}


@api.post("/reminder/still-working")
async def reminder_answer(body: StillWorkingIn, user: dict = Depends(reminder_user)):
    return await still_working_answer(body, user)


async def checkout_open_record(user: dict) -> Optional[dict]:
    """Open (not checked out) attendance record from today or yesterday (night shift)."""
    emp = await get_employee_for_user(user)
    if not emp:
        return None
    yday = (now_ist() - timedelta(days=1)).date().isoformat()
    rows = await db.attendance.find({"employee_id": emp["id"], "date": {"$in": [today_str(), yday]},
                                     "check_out": None, "check_in": {"$ne": None}},
                                    {"_id": 0}).sort("date", -1).to_list(1)
    return rows[0] if rows else None


@api.get("/reminder/checkout")
async def reminder_checkout_status(user: dict = Depends(reminder_user)):
    return {"show": bool(await checkout_reminder_due(user))}


@api.post("/reminder/checkout/snooze")
async def reminder_checkout_snooze(user: dict = Depends(reminder_user)):
    att = await checkout_open_record(user)
    if att:
        now = now_ist()
        await db.attendance.update_one({"id": att["id"]}, {"$set": {
            "checkout_reminder_at": _ist_naive(now).isoformat(),
            "checkout_remind_snooze_until": (now + timedelta(minutes=CHECKOUT_REMIND_EVERY_MIN)).isoformat()}})
    return {"ok": True}


# ---------------- Operations 7 PM native overlay (Android app, Firebase data push) ----------------
class FcmRegisterIn(BaseModel):
    token: str


@api.post("/fcm/register")
async def fcm_register(body: FcmRegisterIn, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        raise HTTPException(status_code=403, detail="No employee profile")
    import secrets
    device_token = secrets.token_urlsafe(32)
    full = await db.users.find_one({"id": user["id"]})
    await db.reminder_devices.delete_many({"fcm_token": body.token})  # one row per phone
    await db.reminder_devices.insert_one({"token_hash": reminder_hash(device_token), "user_id": user["id"],
                                          "password_hash": full.get("password_hash"), "fcm_token": body.token})
    return {"device_token": device_token}


_fcm_app = None


def get_fcm_app():
    global _fcm_app
    if _fcm_app is None:
        raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON")
        if not raw:
            return None
        import json
        import firebase_admin
        from firebase_admin import credentials
        _fcm_app = firebase_admin.initialize_app(credentials.Certificate(json.loads(raw)))
    return _fcm_app


async def send_still_working_fcm():
    app_ = get_fcm_app()
    if not app_:
        return
    import asyncio
    from firebase_admin import messaging
    now = now_ist()
    rows = await db.attendance.find({"date": today_str(), "check_out": None, "check_in": {"$ne": None},
                                     "still_working_answer": None, "still_working_fcm_sent": None}).to_list(5000)
    rows = ops_prompt_due(rows, now)
    emps = await employees_by_id(rows)
    emp_devs = await ops_devices(emps, db.reminder_devices, {"fcm_token": {"$exists": True}})
    for r in rows:
        prompt = ops_prompt_time(datetime.fromisoformat(r["check_in"]))
        if not prompt or now < prompt:
            continue
        emp = emps.get(r["employee_id"])
        if not emp or (emp.get("department") or "").strip().lower() != "operations":
            continue
        devs = emp_devs.get(emp["id"], [])
        if not devs:
            continue
        # claim the record first so the same push is never sent twice
        claim = await db.attendance.update_one({"id": r["id"], "still_working_fcm_sent": None},
                                               {"$set": {"still_working_fcm_sent": True}})
        if not claim.modified_count:
            continue
        for d in devs:
            msg = messaging.Message(
                token=d["fcm_token"], data={"type": "still_working"},
                android=messaging.AndroidConfig(priority="high", ttl=timedelta(minutes=OPS_ANSWER_MINUTES)))
            try:
                await asyncio.to_thread(messaging.send, msg, app=app_)
            except messaging.UnregisteredError:
                await db.reminder_devices.delete_one({"fcm_token": d["fcm_token"]})
            except Exception as e:
                logging.error(f"Still-working FCM failed: {e}")


async def still_working_fcm_loop():
    import asyncio
    while True:
        try:
            await send_still_working_fcm()
        except Exception as e:
            logging.error(f"Error in send_still_working_fcm: {e}")
        await asyncio.sleep(30)


# ---------------- Check-out reminder push (all staff, works when app is closed) ----------------
CHECKOUT_REMIND_EVERY_MIN = 15


def _ist_naive(dt):
    from datetime import timezone as _tz
    if dt.tzinfo:
        dt = dt.astimezone(_tz(timedelta(hours=5, minutes=30)))
    return dt.replace(tzinfo=None)


async def send_checkout_reminders():
    import asyncio
    import json
    vapid = os.environ.get("VAPID_PRIVATE_KEY")
    app_ = get_fcm_app()
    if not vapid and not app_:
        return
    now = _ist_naive(now_ist())
    yday = (now - timedelta(days=1)).date().isoformat()
    rows = await db.attendance.find({"date": {"$in": [today_str(), yday]}, "check_out": None,
                                     "check_in": {"$ne": None}}).to_list(5000)
    emps = await employees_by_id(rows)
    shifts = {x["id"]: x for x in await db.shifts.find({}, {"_id": 0}).to_list(None) if x.get("id")}
    for r in rows:
        emp = emps.get(r["employee_id"])
        if not emp or (emp.get("status") or "Active") != "Active" or not emp.get("shift_id"):
            continue
        shift = shifts.get(emp["shift_id"])
        if not shift or not shift.get("end_time"):
            continue
        ci = _ist_naive(datetime.fromisoformat(r["check_in"]))
        eh, em = map(int, shift["end_time"].split(":")[:2])
        end = ci.replace(hour=eh, minute=em, second=0, microsecond=0)
        if end <= ci:
            end += timedelta(days=1)
        last = r.get("checkout_reminder_at")
        if now < end or (last and now < datetime.fromisoformat(last) + timedelta(minutes=CHECKOUT_REMIND_EVERY_MIN)):
            continue
        # claim first so the same reminder is never sent twice
        claim = await db.attendance.update_one({"id": r["id"], "checkout_reminder_at": last},
                                               {"$set": {"checkout_reminder_at": now.isoformat()}})
        if not claim.modified_count:
            continue
        u = await db.users.find_one({"employee_id_ref": emp["id"]}) or await db.users.find_one({"id": emp.get("user_id")})
        if not u:
            continue
        title, body = "Time to check out", "Your shift is over. Please check out in My-Space."
        if vapid:
            from pywebpush import webpush, WebPushException
            for sub in await db.push_subscriptions.find({"user_id": u["id"]}).to_list(20):
                try:
                    await asyncio.to_thread(
                        webpush, sub["subscription"], data=json.dumps({"title": title, "body": body}),
                        vapid_private_key=vapid,
                        vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com")},
                        ttl=900, headers={"Urgency": "high"}, timeout=10)
                except WebPushException as e:
                    if e.response is not None and e.response.status_code in (404, 410):
                        await db.push_subscriptions.delete_one({"endpoint": sub["endpoint"]})
                    else:
                        logging.error(f"Checkout reminder push failed: {e}")
                except Exception as e:
                    logging.error(f"Checkout reminder push failed: {e}")
        if app_:
            from firebase_admin import messaging
            for d in await db.reminder_devices.find({"user_id": u["id"], "fcm_token": {"$exists": True}}).to_list(20):
                msg = messaging.Message(
                    token=d["fcm_token"], data={"type": "checkout_reminder", "title": title, "body": body},
                    android=messaging.AndroidConfig(priority="high", ttl=timedelta(minutes=15)))
                try:
                    await asyncio.to_thread(messaging.send, msg, app=app_)
                except messaging.UnregisteredError:
                    await db.reminder_devices.delete_one({"fcm_token": d["fcm_token"]})
                except Exception as e:
                    logging.error(f"Checkout reminder FCM failed: {e}")


async def checkout_reminder_loop():
    import asyncio
    while True:
        try:
            await send_checkout_reminders()
        except Exception as e:
            logging.error(f"Error in send_checkout_reminders: {e}")
        await asyncio.sleep(60)


CHECKOUT_REMIND_SNOOZE_MIN = 15


async def checkout_reminder_due(user: dict) -> Optional[dict]:
    """Open attendance (today or yesterday, for night shifts) once shift end has passed, unless snoozed."""
    emp = await get_employee_for_user(user)
    if not emp:
        return None
    now = now_ist()
    yday = (now - timedelta(days=1)).date().isoformat()
    rows = await db.attendance.find({"employee_id": emp["id"], "date": {"$in": [today_str(), yday]},
                                     "check_in": {"$ne": None}, "check_out": None},
                                    {"_id": 0}).sort("date", -1).to_list(1)
    if not rows:
        return None
    att = rows[0]
    shift = await db.shifts.find_one({"id": emp.get("shift_id")}, {"_id": 0}) if emp.get("shift_id") else None
    end_str = (shift or {}).get("end_time") or "18:30"
    try:
        hh, mm = [int(x) for x in end_str.split(":")[:2]]
    except Exception:
        hh, mm = 18, 30
    ci = datetime.fromisoformat(att["check_in"]).astimezone(IST)
    end_dt = ci.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if end_dt <= ci:  # shift ends after midnight (e.g. 3 PM - 12 AM)
        end_dt += timedelta(days=1)
    if now < end_dt:
        return None
    snooze = att.get("checkout_remind_snooze_until")
    if snooze and now < datetime.fromisoformat(snooze):
        return None
    return {"id": att["id"], "shift_end": end_str}


@api.get("/attendance/checkout-reminder")
async def checkout_reminder_status(user: dict = Depends(get_current_user)):
    due = await checkout_reminder_due(user)
    return {"show": bool(due), "shift_end": due["shift_end"] if due else None}


@api.post("/attendance/checkout-reminder/snooze")
async def checkout_reminder_snooze(user: dict = Depends(get_current_user)):
    due = await checkout_reminder_due(user)
    if due:
        until = (now_ist() + timedelta(minutes=CHECKOUT_REMIND_SNOOZE_MIN)).isoformat()
        await db.attendance.update_one({"id": due["id"]}, {"$set": {"checkout_remind_snooze_until": until}})
    return {"ok": True}


@api.post("/attendance/checkout")
async def checkout(body: Optional[CheckInIn] = None, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        raise HTTPException(status_code=400, detail="No employee profile")
    today = today_str()
    att = await db.attendance.find_one({"employee_id": emp["id"], "date": today})
    if not att or not att.get("check_in"):
        yday = (now_ist() - timedelta(days=1)).date().isoformat()
        prev = await db.attendance.find_one({"employee_id": emp["id"], "date": yday, "check_out": None})
        if prev and prev.get("check_in"):
            att = prev
    if not att or not att.get("check_in"):
        raise HTTPException(status_code=400, detail="Not checked in")
    if att.get("check_out"):
        raise HTTPException(status_code=400, detail="Already checked out")
    # ignore accidental double-taps right after check-in
    if (now_ist() - datetime.fromisoformat(att["check_in"])).total_seconds() < 60:
        raise HTTPException(status_code=400, detail="You just checked in. Please wait a minute before checking out.")

    shift = await db.shifts.find_one({"id": emp.get("shift_id")}, {"_id": 0}) if emp.get("shift_id") else None
    ci_dt = datetime.fromisoformat(att["check_in"])
    limit = ci_dt + timedelta(hours=shift_auto_hours(shift))
    now = now_ist()
    update = {}
    is_ops = (emp.get("department") or "").strip().lower() == "operations"
    if is_ops:
        if body is None or body.lat is None or body.lng is None:
            raise HTTPException(status_code=400, detail="Location is required to check out. Turn on GPS and try again.")
        if not body.selfie or not body.selfie.startswith("data:image"):
            raise HTTPException(status_code=400, detail="Selfie is required to check out.")
        check_image_data_url(body.selfie, 3_000_000, ("image/jpeg",), "Invalid photo. Please retake.")
        if len(body.selfie) > 3_000_000:
            raise HTTPException(status_code=400, detail="Photo is too large. Please retake.")
    if body and body.lat is not None and body.lng is not None:
        update.update(check_out_lat=body.lat, check_out_lng=body.lng)
    if not is_ops and now >= ops_close_time(att, limit, is_ops):  # forgot to checkout earlier -> cap (not for Operations)
        now = limit
        update["auto_checkout"] = True
        update.update(await auto_checkout_penalty(att))
        if "check_out_lat" not in update and att.get("check_in_lat") is not None:
            update.update(check_out_lat=att["check_in_lat"], check_out_lng=att.get("check_in_lng"),
                          check_out_address=att.get("check_in_address"), check_out_location_auto=True)

    if is_ops:
        selfie_id = uid()
        await db.selfies.insert_one({"id": selfie_id, "image": body.selfie})
        update["check_out_selfie_id"] = selfie_id

    co = now.isoformat()
    hrs = hours_between(att["check_in"], co)
    update.update({"check_out": co, "hours": hrs})
    await db.attendance.update_one({"id": att["id"]}, {"$set": update})
    if body is not None and body.lat is not None and body.lng is not None:
        save_address_later(att["id"], "check_out_address", body.lat, body.lng)
    await log_activity(user["org_id"], f"{emp['name']} checked out")
    return await db.attendance.find_one({"id": att["id"]}, {"_id": 0})


async def auto_fix_missing_checkouts(emp_id: Optional[str] = None, org_id: Optional[str] = None):
    """Auto checkout anyone still checked-in once (check-in + shift.auto_checkout_hours) has passed (default 10 hrs)."""
    try:
        now = now_ist()
        query = {"check_out": None, "check_in": {"$ne": None}}
        if emp_id:
            query["employee_id"] = emp_id
        if org_id:
            query["org_id"] = org_id

        records = await db.attendance.find(query).sort("date", 1).to_list(5000)
        shift_cache: dict = {}
        emp_shift: dict = {}
        emp_ops: dict = {}
        for r in records:
            eid = r["employee_id"]
            if eid not in emp_shift:
                emp = await db.employees.find_one({"id": eid}, {"_id": 0, "shift_id": 1, "department": 1})
                emp_shift[eid] = (emp or {}).get("shift_id")
                emp_ops[eid] = ((emp or {}).get("department") or "").strip().lower() == "operations"
            sid = emp_shift[eid]
            if sid and sid not in shift_cache:
                shift_cache[sid] = await db.shifts.find_one({"id": sid}, {"_id": 0})
            shift = shift_cache.get(sid) if sid else None

            ci_dt = datetime.fromisoformat(r["check_in"])
            co_dt = ci_dt + timedelta(hours=shift_auto_hours(shift))
            # 2nd-half leave day -> auto checkout at 13:30, no forgot-checkout penalty
            second_half = await db.leaves.find_one({"category": "Half Day", "employee_id": eid, "status": "Approved", "from_date": r["date"],
                                                    "half_day_type": {"$regex": "2nd|second", "$options": "i"}}, {"_id": 0, "id": 1})
            if second_half:
                half_end = ci_dt.replace(hour=13, minute=30, second=0, microsecond=0)
                if half_end > ci_dt:
                    co_dt = min(co_dt, half_end)
            if not emp_ops[eid] and now >= ops_close_time(r, co_dt, emp_ops[eid]):  # Operations: never auto checked out
                co = co_dt.isoformat()
                hrs = hours_between(r["check_in"], co)
                upd = {"check_out": co, "hours": hrs, "auto_checkout": True}
                if not second_half:
                    upd.update(await auto_checkout_penalty(r))
                if r.get("check_in_lat") is not None and r.get("check_out_lat") is None:
                    upd.update(check_out_lat=r["check_in_lat"], check_out_lng=r.get("check_in_lng"),
                               check_out_address=r.get("check_in_address"), check_out_location_auto=True)
                await db.attendance.update_one({"id": r["id"]}, {"$set": upd})
    except Exception as e:
        logging.error(f"Error in auto_fix_missing_checkouts: {e}")


PERMISSION_REMIND_MINUTES = 10


async def permission_end_reminders():
    now = now_ist()
    rows = await db.leaves.find({"category": "Permission", "status": "Approved", "from_date": today_str(),
                                 "permission_to": {"$nin": [None, ""]}, "end_reminder_sent": None}, {"_id": 0}).to_list(2000)
    for lv in rows:
        try:
            hh, mm = parse_hm(lv["permission_to"])
        except Exception:
            continue
        end = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if not (end - timedelta(minutes=PERMISSION_REMIND_MINUTES) <= now < end):
            continue
        claim = await db.leaves.update_one({"id": lv["id"], "end_reminder_sent": None}, {"$set": {"end_reminder_sent": True}})
        if not claim.modified_count:
            continue
        u = await db.users.find_one({"employee_id_ref": lv["employee_id"]})
        if u:
            await create_notification(u["id"], "leave", f"Your permission ends at {lv['permission_to']}. Please be back on time.")


async def permission_reminder_loop():
    import asyncio
    while True:
        try:
            await permission_end_reminders()
        except Exception as e:
            logging.error(f"Permission reminder failed: {e}")
        await asyncio.sleep(60)


async def auto_checkout_loop():
    """Background job: runs every minute so auto checkout happens even if nobody opens the page."""
    import asyncio
    while True:
        await auto_fix_missing_checkouts()
        await asyncio.sleep(60)


@api.get("/attendance/missed_checkouts")
async def get_missed_checkouts(user: dict = Depends(require_roles("admin", "team_leader"))):
    records = await db.attendance.find({"org_id": user["org_id"], "auto_checkout": True}).sort("date", -1).to_list(100)
    emp_ids = list({r["employee_id"] for r in records})
    names = {e["id"]: e.get("name") async for e in db.employees.find({"id": {"$in": emp_ids}}, {"_id": 0, "id": 1, "name": 1})}
    for r in records:
        r["employee_name"] = names.get(r["employee_id"]) or "Unknown"
    return records

@api.get("/attendance/me")
async def my_attendance(range: str = "month", month: Optional[str] = None, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        return {"today": None, "history": []}
    
    
    today = now_ist().date()
    if range == "today":
        start = today
    elif range == "week":
        start = today - timedelta(days=today.weekday())
    else:
        start = today.replace(day=1)
    date_q = {"$gte": start.isoformat()}
    if month and len(month) == 7:
        date_q = {"$gte": f"{month}-01", "$lte": f"{month}-31"}
    hist = await db.attendance.find(
        {"employee_id": emp["id"], "date": date_q}, {"_id": 0}
    ).sort("date", -1).to_list(100)
    todoc = await db.attendance.find_one({"employee_id": emp["id"], "date": today.isoformat()}, {"_id": 0})
    if todoc:
        todoc["server_now"] = now_ist().isoformat()
    await attach_manual_history(hist + ([todoc] if todoc else []))
    await fill_leave_info(user["org_id"], hist + [todoc])
    return {"today": todoc, "history": hist}


@api.get("/attendance")
async def all_attendance(date: Optional[str] = None, department: Optional[str] = None,
                         status: Optional[str] = None, location: Optional[str] = None,
                         user: dict = Depends(require_roles("admin", "team_leader"))):
    
    d = date or today_str()
    emps = [e for e in await list_employees(user) if e.get("status") != "Inactive"]
    if department and department != "all":
        emps = [e for e in emps if e.get("department") == department]
    if location and location != "all":
        emps = [e for e in emps if (e.get("location") or "").strip().lower() == location.strip().lower()]
    emp_ids = [e["id"] for e in emps]
    att = await db.attendance.find({"date": d, "employee_id": {"$in": emp_ids}}, {"_id": 0}).to_list(None)
    att_map = {a["employee_id"]: a for a in att}
    # who is on leave today
    on_leave = await db.leaves.find({"org_id": user["org_id"], "status": "Approved", "from_date": {"$lte": d}, "to_date": {"$gte": d}}, {"_id": 0}).to_list(None)
    leave_ids = {l["employee_id"] for l in on_leave}
    rows = []
    for e in emps:
        a = att_map.get(e["id"])
        if a:
            st = a["status"]
        elif e["id"] in leave_ids and not is_week_off(d):
            st = "Leave"
        elif is_week_off(d):
            st = "Week Off"
        else:
            st = "Absent"
        rows.append({
            "employee_id": e["id"], "name": e["name"], "employee_code": e["employee_code"],
            "department": e["department"], "location": e.get("location") or "",
            "work_mode": e.get("work_mode", "Office"), "photo": e.get("photo", ""),
            "attendance_id": a["id"] if a else None,
            "check_in": a["check_in"] if a else None,
            "check_out": a["check_out"] if a else None,
            "hours": a["hours"] if a else 0, "status": st,
            "check_in_office": a.get("check_in_office") if a else None,
            "check_in_place": a.get("check_in_place") if a else None,
            "check_in_distance_m": a.get("check_in_distance_m") if a else None,
            "status_reason": a.get("status_reason") if a else None,
            "status_reason_by": a.get("status_reason_by") if a else None,
            "check_in_address": a.get("check_in_address") if a else None,
            "check_out_address": a.get("check_out_address") if a else None,
            "check_in_lat": a.get("check_in_lat") if a else None, "check_in_lng": a.get("check_in_lng") if a else None,
            "check_out_lat": a.get("check_out_lat") if a else None, "check_out_lng": a.get("check_out_lng") if a else None,
            "check_in_selfie_id": a.get("check_in_selfie_id") if a else None,
            "check_out_selfie_id": a.get("check_out_selfie_id") if a else None,
        })
    _amap = {a["id"]: a for a in att}
    for r in rows:
        r.update(manual_fields(_amap.get(r.get("attendance_id"))))
    await attach_manual_history(rows, id_key="attendance_id")
    await fill_leave_info(user["org_id"], rows, day=d)
    if status and status != "all":
        rows = [r for r in rows if r["status"] == status]
    return rows


@api.get("/attendance/employee/{emp_id}")
async def employee_month_attendance(emp_id: str, month: Optional[str] = None,
                                    user: dict = Depends(require_roles("admin", "team_leader"))):
    allowed = {e["id"] for e in await list_employees(user)}
    if emp_id not in allowed:
        raise HTTPException(status_code=403, detail="Not allowed")
    m = month or today_str()[:7]
    try:
        y, mo = int(m[:4]), int(m[5:7])
        first = date(y, mo, 1)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid month")
    nxt = date(y + 1, 1, 1) if mo == 12 else date(y, mo + 1, 1)
    last = nxt - timedelta(days=1)
    today = date.fromisoformat(today_str())
    att = await db.attendance.find({"employee_id": emp_id, "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}}, {"_id": 0}).to_list(100)
    att_map = {a["date"]: a for a in att}
    leaves = await db.leaves.find({"org_id": user["org_id"], "employee_id": emp_id, "status": "Approved",
                                   "from_date": {"$lte": last.isoformat()}, "to_date": {"$gte": first.isoformat()}}, {"_id": 0}).to_list(100)
    days, summary = [], {}
    d = first
    while d <= last:
        ds = d.isoformat()
        a = att_map.get(ds)
        if a:
            st = a.get("status")
        elif any(l.get("from_date", "") <= ds <= l.get("to_date", "") for l in leaves):
            st = "Leave"
        elif d.weekday() == 6:
            st = "Week Off"
        elif d <= today:
            st = "Absent"
        else:
            st = None
        if st == "Leave" and d.weekday() == 6 and not (a or {}).get("check_in"):
            st = "Week Off"
        if st:
            summary[st] = summary.get(st, 0) + 1
        days.append({"date": ds, "status": st, **manual_fields(a),
                     "check_in": a.get("check_in") if a else None,
                     "check_out": a.get("check_out") if a else None,
                     "hours": a.get("hours", 0) if a else 0,
                     "check_in_office": a.get("check_in_office") if a else None,
                     "check_in_place": a.get("check_in_place") if a else None,
                     "check_in_distance_m": a.get("check_in_distance_m") if a else None})
        d += timedelta(days=1)
    await fill_leave_info(user["org_id"], days, emp_id=emp_id)
    return {"employee_id": emp_id, "month": m, "days": days, "summary": summary}


@api.put("/attendance/{att_id}")
async def edit_attendance(att_id: str, body: AttendanceEditIn, user: dict = Depends(require_roles("admin"))):
    existing = await db.attendance.find_one({"id": att_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if "check_in" in upd and "check_out" in upd:
        upd["hours"] = hours_between(upd["check_in"], upd["check_out"])
    if upd.get("status") and upd["status"] != existing.get("status"):
        upd.update(await record_manual_change(user, att_id, existing["employee_id"], existing["date"],
                                              existing.get("status"), upd["status"]))
    if upd.get("status") == "Present":
        upd["late_checkin"] = False  # admin excused it, so it no longer counts
    await db.attendance.update_one({"id": att_id, "org_id": user["org_id"]}, {"$set": upd})
    rec = await db.attendance.find_one({"id": att_id, "org_id": user["org_id"]}, {"_id": 0})
    await attach_manual_history([rec])
    return rec


ROLE_LABELS = {"admin": "Admin", "admin_staff": "Admin + Staff", "team_leader": "Team Leader"}
MANUAL_FIELDS = ("is_manual", "manual_from", "manual_to", "changed_by", "changed_by_name", "changed_by_role", "changed_at")
AUDIT_PUBLIC = ("from_status", "to_status", "changed_by_name", "changed_by_role", "changed_at", "reason")


def role_label(role: Optional[str]) -> str:
    return ROLE_LABELS.get(role or "") or (role or "").replace("_", " ").title()


def manual_fields(a: Optional[dict]) -> dict:
    a = a or {}
    return {"is_manual": bool(a.get("is_manual")), "manual_from": a.get("manual_from"), "manual_to": a.get("manual_to"),
            "changed_by_name": a.get("changed_by_name"), "changed_by_role": a.get("changed_by_role"),
            "changed_at": a.get("changed_at")}


async def effective_status(org_id: str, employee_id: str, date_str: str, existing: Optional[dict] = None) -> str:
    if existing:
        return existing.get("status")
    leave = await db.leaves.find_one({"org_id": org_id, "employee_id": employee_id, "status": "Approved",
                                      "from_date": {"$lte": date_str}, "to_date": {"$gte": date_str}})
    if leave and not is_week_off(date_str):
        return "Leave"
    if is_week_off(date_str):
        return "Week Off"
    return "Absent"


async def record_manual_change(user: dict, att_id: str, employee_id: str, date_str: str,
                               from_status: Optional[str], to_status: str, reason: Optional[str] = None) -> dict:
    now = now_utc().isoformat()
    who = user.get("name") or "Admin"
    await db.attendance_audit_log.insert_one({
        "id": uid(), "org_id": user["org_id"], "attendance_id": att_id, "employee_id": employee_id,
        "date": date_str, "from_status": from_status, "to_status": to_status,
        "changed_by": user["id"], "changed_by_name": who, "changed_by_role": role_label(user.get("role")),
        "changed_at": now, "reason": reason,
    })
    return {"is_manual": True, "manual_from": from_status, "manual_to": to_status,
            "changed_by": user["id"], "changed_by_name": who,
            "changed_by_role": role_label(user.get("role")), "changed_at": now}


async def attach_manual_history(records: list, id_key: str = "id") -> None:
    ids = [r[id_key] for r in records if r.get("is_manual") and r.get(id_key)]
    if not ids:
        return
    logs = await db.attendance_audit_log.find({"attendance_id": {"$in": ids}}, {"_id": 0}).sort("changed_at", 1).to_list(5000)
    by_att: dict = {}
    for l in logs:
        by_att.setdefault(l["attendance_id"], []).append({k: l.get(k) for k in AUDIT_PUBLIC})
    for r in records:
        if r.get("is_manual"):
            r["manual_history"] = by_att.get(r.get(id_key), [])


async def apply_attendance_mark(employee_id: str, date_str: str, status: str, user: dict,
                                reason: Optional[str] = None, manual: bool = True) -> dict:
    emp = await db.employees.find_one({"id": employee_id, "org_id": user["org_id"]}, {"_id": 0})
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    reason_txt = reason.strip() if reason and reason.strip() else None
    extra = {"status_reason": reason_txt, "status_reason_by": user.get("name") or "Admin",
             "status_reason_at": now_utc().isoformat()} if reason_txt else {}
    existing = await db.attendance.find_one({"employee_id": employee_id, "date": date_str, "org_id": user["org_id"]})
    prev = await effective_status(user["org_id"], employee_id, date_str, existing)
    changed = prev != status

    if existing:
        sets, unsets = {"status": status, **extra}, {}
        if manual and status == "Present":
            sets["late_checkin"] = False  # admin excused it, so it no longer counts
        if changed and not extra:
            unsets.update({"status_reason": "", "status_reason_by": "", "status_reason_at": ""})
        if changed:
            if manual:
                sets.update(await record_manual_change(user, existing["id"], employee_id, date_str, prev, status, reason_txt))
            else:
                unsets.update({k: "" for k in MANUAL_FIELDS})
        upd = {"$set": sets}
        if unsets:
            upd["$unset"] = unsets
        await db.attendance.update_one({"id": existing["id"]}, upd)
        rec = await db.attendance.find_one({"id": existing["id"]}, {"_id": 0})
        await attach_manual_history([rec])
        return rec

    doc = {"id": uid(), "org_id": user["org_id"], "employee_id": employee_id,
           "date": date_str, "check_in": None, "check_out": None, "hours": 0, "status": status, **extra}
    if manual and changed:
        doc.update(await record_manual_change(user, doc["id"], employee_id, date_str, prev, status, reason_txt))
    doc["day_key"] = f"{employee_id}:{date_str}"
    await db.attendance.insert_one(doc)
    doc.pop("_id", None)
    await attach_manual_history([doc])
    return doc


@api.post("/attendance/mark")
async def mark_attendance(employee_id: str, date: str, status: str,
                          user: dict = Depends(require_roles("admin")), reason: Optional[str] = None):
    return await apply_attendance_mark(employee_id, date, status, user, reason, manual=True)


# ---------------- leave ----------------
def days_between(a: str, b: str) -> int:
    d1 = date.fromisoformat(a)
    d2 = date.fromisoformat(b)
    return (d2 - d1).days + 1


def leave_days(l: dict) -> float:
    """Leave days without Sundays (weekly off) and days the employee came to work."""
    if l.get("category") == "Half Day":
        return 0.5
    if l.get("category") == "Permission":
        return 1
    d, end = date.fromisoformat(l["from_date"][:10]), date.fromisoformat((l.get("to_date") or l["from_date"])[:10])
    n = 0
    while d <= end:
        if d.weekday() != 6 and d.isoformat() not in (l.get("worked_dates") or []):
            n += 1
        d += timedelta(days=1)
    return n


def with_leave_days(leaves: list) -> list:
    for l in leaves:
        l["days"] = leave_days(l)
    return leaves


def check_not_only_sunday(category: str, start: str, end: str):
    if category != "Permission" and leave_days({"from_date": start, "to_date": end}) == 0:
        raise HTTPException(status_code=400, detail="Sunday is already a weekly off. No leave needed.")


async def fill_leave_info(org_id: str, rows: list, emp_id: str = None, day: str = None):
    """Sunday marked Leave shows as Week Off; other leave days show the employee's reason."""
    rows = [x for x in rows if x and x.get("status") == "Leave"]
    if not rows:
        return
    ids = list({x.get("employee_id") or emp_id for x in rows})
    days = [x.get("date") or day for x in rows]
    lvs = await db.leaves.find({"org_id": org_id, "employee_id": {"$in": ids}, "status": "Approved", "from_date": {"$lte": max(days)},
                                "to_date": {"$gte": min(days)}}, {"_id": 0}).to_list(None)
    for x, ds in zip(rows, days):
        if is_week_off(ds) and not x.get("check_in"):
            x["status"] = "Week Off"
            continue
        l = next((l for l in lvs if l["employee_id"] == (x.get("employee_id") or emp_id) and l["from_date"] <= ds <= l["to_date"]), None)
        if l and l.get("reason") and not x.get("status_reason"):
            x["status_reason"], x["status_reason_by"] = l["reason"], l.get("employee_name")


def leave_label(d):
    cat = d.get("category") or "Full Day"; lt = d.get("leave_type") or "Leave"
    if cat == "Permission":
        h = int(d.get("permission_hours") or 0); m = int(d.get("permission_minutes") or 0)
        dur = ((f"{h}h" if h else "") + (f" {m}m" if m else "")).strip() or "0h"
        rng = f" · {d.get('permission_from')}–{d.get('permission_to')}" if d.get("permission_from") and d.get("permission_to") else ""
        return f"Permission ({dur}{rng}) · {d.get('from_date')}"
    if cat == "Half Day":
        return f"{lt} – Half Day ({d.get('half_day_type') or ''}) · {d.get('from_date')}"
    return f"{lt} · {d.get('from_date')} → {d.get('to_date') or d.get('from_date')}"


async def post_leave_update(org_id: str, text: str, actor_id: str):
    """Post a leave update into the admin-only "Leave Updates" chat group."""
    try:
        admins = await db.users.find({"org_id": org_id, "role": {"$in": ["admin", "admin_staff", "super_admin"]}}, {"id": 1}).to_list(500)
        members = [a["id"] for a in admins if a.get("id")]
        grp = await db.chat_groups.find_one({"org_id": org_id, "system_key": "leave_updates"})
        if grp:
            await db.chat_groups.update_one({"id": grp["id"]}, {"$set": {"members": members}})
            gid = grp["id"]
        else:
            gid = "grp_" + uid()
            await db.chat_groups.insert_one({"id": gid, "org_id": org_id, "name": "📋 Leave Updates", "system_key": "leave_updates",
                                             "created_by": actor_id, "members": members, "created_at": now_ist().isoformat()})
        await db.chats.insert_one({"id": uid(), "org_id": org_id, "sender_id": actor_id, "message": text, "mentions": [],
                                   "recipient_id": gid, "deleted_for": [], "read_by": [actor_id], "created_at": now_ist().isoformat()})
    except Exception as e:
        print("leave chat update failed:", e)


@api.post("/leaves")
async def apply_leave(body: LeaveIn, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        raise HTTPException(status_code=400, detail="No employee profile")
    if body.to_date < body.from_date:
        raise HTTPException(status_code=400, detail="To date must be after from date")
    if body.category in ("Half Day", "Permission") and body.from_date != body.to_date:
        raise HTTPException(status_code=400, detail=f"{body.category} must be for one day only")
    check_not_only_sunday(body.category, body.from_date, body.to_date)
    if body.category == "Permission":
        used, perm_limit = await permission_usage(emp["id"], user["org_id"], body.from_date[:7])
        if used >= perm_limit:
            pass  # over the monthly limit: allowed, marked Half Day on approval
    doc = {"id": uid(), "org_id": user["org_id"], "employee_id": emp["id"],
           "employee_name": emp["name"], "leave_type": "Permission" if body.category == "Permission" else body.leave_type,
           "from_date": body.from_date, "to_date": body.to_date,
           "days": leave_days(body.model_dump()),
           "reason": body.reason, "status": "Pending",
           "category": body.category,
           "half_day_type": body.half_day_type,
           "permission_hours": body.permission_hours,
           "permission_minutes": body.permission_minutes, "permission_from": body.permission_from, "permission_to": body.permission_to,
           "applied_at": now_utc().isoformat()}
    await db.leaves.insert_one(doc)
    await post_leave_update(user["org_id"], f"📝 {emp['name']} applied for {leave_label(dict(body))}", user["id"])
    # notify team leader / admins
    if emp.get("team_leader_id"):
        tl_user = await db.users.find_one({"employee_id_ref": emp["team_leader_id"]})
        if tl_user:
            await create_notification(tl_user["id"], "leave", f"{emp['name']} applied for {leave_label(dict(body))}")
    admins = await db.users.find({"org_id": user["org_id"], "role": {"$in": ["admin", "admin_staff"]}}).to_list(20)
    for a in admins:
        await create_notification(a["id"], "leave", f"{emp['name']} applied for {leave_label(dict(body))}")
    await log_activity(user["org_id"], f"{emp['name']} applied for leave")
    doc.pop("_id", None)
    return doc


async def permission_usage(emp_id: str, org_id: str, month: str) -> tuple:
    """Pending + Approved permissions in the month (rejected ones don't count)."""
    used = await db.leaves.count_documents({
        "employee_id": emp_id, "category": "Permission",
        "status": {"$in": ["Pending", "Approved"]},
        "from_date": {"$regex": f"^{month}"}})
    _, perm_limit = await get_policy(org_id)
    return used, perm_limit


@api.get("/leaves/permission-usage")
async def get_permission_usage(month: Optional[str] = None, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        return {"used": 0, "limit": 0}
    used, perm_limit = await permission_usage(emp["id"], user["org_id"], month or now_ist().strftime("%Y-%m"))
    return {"used": used, "limit": perm_limit}


@api.get("/leaves/log")
async def leaves_log(user: dict = Depends(get_current_user)):
    if user.get("role") not in ("admin", "admin_staff", "super_admin", "team_leader"):
        raise HTTPException(status_code=403, detail="Not allowed")
    return await db.leaves.find({"org_id": user["org_id"]}, {"_id": 0}).sort([("applied_at", -1), ("from_date", -1)]).to_list(2000)


MONTHLY_LEAVE_LIMIT = 5

async def monthly_leave_balance(emp_id: str) -> dict:
    """Leave balance = 5 per month (Casual + Sick combined), resets each month (IST)."""
    from datetime import timedelta
    ym = (now_utc() + timedelta(hours=5, minutes=30)).strftime("%Y-%m")
    used = 0
    async for l in db.leaves.find({"employee_id": emp_id, "status": {"$in": ["Approved", "Pending"]},
                                   "leave_type": {"$in": ["Casual Leave", "Sick Leave"]},
                                   "from_date": {"$lte": f"{ym}-31"}, "to_date": {"$gte": f"{ym}-01"}},
                                  {"category": 1, "from_date": 1, "to_date": 1, "worked_dates": 1}):
        if l.get("category") == "Half Day":
            used += 0.5
            continue
        worked = l.get("worked_dates") or []  # came to work on these leave days
        d, end = date.fromisoformat(l["from_date"][:10]), date.fromisoformat(l["to_date"][:10])
        while d <= end:
            if d.weekday() != 6 and d.isoformat()[:7] == ym and d.isoformat() not in worked:
                used += 1
            d += timedelta(days=1)
    return {"employee_id": emp_id, "casual": MONTHLY_LEAVE_LIMIT, "sick": 0,
            "used_casual": used, "used_sick": 0}


@api.get("/checkin/stamp-info")
async def checkin_stamp_info(lat: Optional[float] = None, lng: Optional[float] = None, user: dict = Depends(get_current_user)):
    """Server time + address for the Operations selfie stamp."""
    emp = await get_employee_for_user(user) or {}
    company = await db.companies.find_one({"id": user["org_id"]}, {"_id": 0, "name": 1}) or {}
    return {"now": now_ist().isoformat(), "address": (await addr_from_latlng(lat, lng)) if lat is not None and lng is not None else None,
            "name": emp.get("name") or user.get("name"), "company": company.get("name") or "Route39",
            "is_ops": (emp.get("department") or "").strip().lower() == "operations"}


@api.get("/attendance/selfie/{selfie_id}")
async def get_attendance_selfie(selfie_id: str, user: dict = Depends(get_current_user)):
    att = await db.attendance.find_one({"$or": [{"check_in_selfie_id": selfie_id}, {"check_out_selfie_id": selfie_id}],
                                        "org_id": user["org_id"]}, {"_id": 0, "employee_id": 1})
    sd = await db.selfies.find_one({"id": selfie_id}, {"_id": 0, "image": 1})
    f = SELFIE_DIR / f"{selfie_id}.jpg"
    if not att or (not sd and not f.exists()):
        raise HTTPException(status_code=404, detail="Not found")
    if user["role"] not in ("admin", "admin_staff", "team_leader") and att["employee_id"] != user.get("employee_id_ref"):
        raise HTTPException(status_code=403, detail="Not allowed")
    if sd:
        return {"image": sd["image"]}
    import base64
    return {"image": "data:image/jpeg;base64," + base64.b64encode(f.read_bytes()).decode()}


@api.get("/leaves/me")
async def my_leaves(user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        return {"balance": None, "leaves": []}
    bal = await monthly_leave_balance(emp["id"])
    leaves = await db.leaves.find({"employee_id": emp["id"]}, {"_id": 0}).sort("applied_at", -1).to_list(100)
    return {"balance": bal, "leaves": with_leave_days(leaves)}


def is_leave_admin(user: dict) -> bool:
    return user["role"] in ("admin", "admin_staff")

from starlette.requests import Request as _Req


async def tl_filter(user):
    """Team leaders: only leaves of their own team. Others: no filter."""
    if user["role"] != "team_leader":
        return {}
    me = await get_employee_for_user(user)
    team = await db.employees.find({"org_id": user["org_id"], "team_leader_id": me["id"]}, {"_id": 0, "id": 1}).to_list(None) if me else []
    return {"employee_id": {"$in": [e["id"] for e in team]}}


def require_leave_admin():
    async def dep(request: _Req, user: dict = Depends(get_current_user)):
        if not is_leave_admin(user) and user["role"] != "team_leader":
            raise HTTPException(status_code=403, detail="Not allowed")
        lid = request.path_params.get("leave_id")
        if lid and user["role"] == "team_leader" and not await db.leaves.find_one({"id": lid, "org_id": user["org_id"], **await tl_filter(user)}):
            raise HTTPException(status_code=403, detail="Not your team")
        return user
    return dep

@api.get("/leaves/my-decisions")
async def my_leave_decisions(user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        return []
    return await db.leaves.find({"employee_id": emp["id"], "status": {"$in": ["Approved", "Rejected"]}, "decision_seen": False}, {"_id": 0}).sort("decided_at", -1).to_list(20)


@api.put("/leaves/{leave_id}/seen")
async def mark_leave_decision_seen(leave_id: str, user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if emp:
        await db.leaves.update_one({"id": leave_id, "employee_id": emp["id"]}, {"$set": {"decision_seen": True}})
    return {"ok": True}


@api.get("/leaves/pending")
async def pending_leaves(user: dict = Depends(require_leave_admin())):
    leaves = await db.leaves.find({"org_id": user["org_id"], "status": "Pending", **await tl_filter(user)}, {"_id": 0}).sort("applied_at", -1).to_list(100)
    if is_leave_admin(user):
        for l in leaves:
            emp = await db.employees.find_one({"id": l["employee_id"], "org_id": user["org_id"]}, {"_id": 0, "phone": 1})
            l["phone"] = (emp or {}).get("phone", "")
    return with_leave_days(leaves)

@api.get("/leaves/came-to-work")
async def came_to_work_leaves(user: dict = Depends(require_leave_admin())):
    return await db.leaves.find({**await tl_filter(user), "org_id": user["org_id"], "worked_dates.0": {"$exists": True},
                                 "worked_ack": {"$ne": True}}, {"_id": 0}).to_list(100)

@api.put("/leaves/{leave_id}/ack-worked")
async def ack_came_to_work(leave_id: str, user: dict = Depends(require_leave_admin())):
    await db.leaves.update_one({"id": leave_id, "org_id": user["org_id"]}, {"$set": {"worked_ack": True}})
    return {"ok": True}

@api.get("/leaves")
async def list_leaves(user: dict = Depends(require_leave_admin())):
    emps = await list_employees(user)
    ids = [e["id"] for e in emps]
    leaves = await db.leaves.find({"employee_id": {"$in": ids}}, {"_id": 0}).sort("applied_at", -1).to_list(300)
    return with_leave_days(leaves)


@api.get("/leaves/approved")
async def list_approved_leaves(user: dict = Depends(get_current_user)):
    emps = await list_employees(user)
    ids = [e["id"] for e in emps]
    # Return approved leaves for everyone in the org so staff can plan their own leaves
    leaves = await db.leaves.find(
        {"employee_id": {"$in": ids}, "status": "Approved"}, 
        {"_id": 0, "reason": 0, "decision_reason": 0, "rejected_reasons": 0} # hide reason for privacy
    ).sort("applied_at", -1).to_list(300)
    return with_leave_days(leaves)


@api.put("/leaves/{leave_id}/approve")
async def approve_leave(leave_id: str, payload: dict = None, user: dict = Depends(require_leave_admin())):
    reason = ((payload or {}).get("reason") or "").strip()
    leave = await db.leaves.find_one({"id": leave_id, "org_id": user["org_id"]}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Not found")
    res = await db.leaves.update_one({"id": leave_id, "org_id": user["org_id"], "status": {"$in": ["Pending", "Rejected"]}}, {"$set": {"status": "Approved", "days": leave_days(leave), "decided_by": user.get("name"), "decided_by_role": user.get("role"), "decision_reason": reason, "decision_seen": False, "decided_at": datetime.now(timezone.utc).isoformat()}})
    if res.modified_count == 0:
        raise HTTPException(status_code=400, detail="Leave already processed")
    # deduct balance & mark attendance leave
    # Permissions: first PERMISSIONS_PER_MONTH per month stay "Permission";
    # from the next one onwards the day is treated as a Half Day (0.5 LOP day)
    perm_status = "Permission"
    if leave.get("category") == "Permission":
        prior_perms = await db.leaves.count_documents({
            "employee_id": leave["employee_id"], "category": "Permission", "status": "Approved",
            "from_date": {"$regex": f"^{leave['from_date'][:7]}"}, "id": {"$ne": leave_id}})
        _, perm_limit = await get_policy(user["org_id"])
        if prior_perms >= perm_limit:
            perm_status = "Half Day"
            await db.leaves.update_one({"id": leave_id, "org_id": user["org_id"]}, {"$set": {"over_limit": True}})
    d = date.fromisoformat(leave["from_date"])
    end = date.fromisoformat(leave["to_date"])
    while d <= end:
        cat = leave.get("category")
        if cat == "Half Day":
            await apply_attendance_mark(leave["employee_id"], d.isoformat(), "Half Day", user, "Leave approved", manual=False)
        elif cat == "Permission":
            await apply_attendance_mark(leave["employee_id"], d.isoformat(), perm_status, user, "System update" if perm_status == "Half Day" else None, manual=False)
        elif d.weekday() != 6:  # Sunday stays Week Off
            status_to_mark = "Work from Home" if leave["leave_type"] == "Work from Home" else "Leave"
            await apply_attendance_mark(leave["employee_id"], d.isoformat(), status_to_mark, user, manual=False)
        d += timedelta(days=1)
    if leave.get("category") == "Permission":
        await safe_refresh_lates(leave["employee_id"], user["org_id"], leave["from_date"][:7])
    emp_user = await db.users.find_one({"employee_id_ref": leave["employee_id"]})
    if emp_user:
        await create_notification(emp_user["id"], "leave", f"Your {leave_label(leave)} on {leave['from_date']}{(' to ' + leave['to_date']) if leave.get('to_date') and leave['to_date'] != leave['from_date'] else ''} was approved by {user.get('name')}{(' | Reason: ' + reason) if reason else ''}")
    await log_activity(user["org_id"], f"Leave approved for {leave['employee_name']} by {user.get('name')}")
    await post_leave_update(user["org_id"], f"✅ {leave['employee_name']}'s {leave_label(leave)} was approved by {user.get('name')}", user["id"])
    return await db.leaves.find_one({"id": leave_id}, {"_id": 0})


@api.put("/leaves/{leave_id}/postpone")
async def postpone_leave(leave_id: str, payload: dict = None, user: dict = Depends(require_leave_admin())):
    payload = payload or {}
    leave = await db.leaves.find_one({"id": leave_id, "org_id": user["org_id"]}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Not found")
    if leave.get("status") not in ("Pending", "Approved", "Rejected"):
        raise HTTPException(status_code=400, detail="This leave cannot be postponed")
    try:
        nf = date.fromisoformat(payload.get("from_date") or "")
        nt = date.fromisoformat(payload.get("to_date") or "") if leave.get("category") == "Full Day" and payload.get("to_date") else nf
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid new date")
    if nt < nf:
        raise HTTPException(status_code=400, detail="To date is before From date")
    check_not_only_sunday(leave.get("category"), nf.isoformat(), nt.isoformat())
    # Only the first click can move this leave to Pending; a second click stops here
    claimed = await db.leaves.find_one_and_update(
        {"id": leave_id, "org_id": user["org_id"], "status": leave["status"],
         "from_date": leave["from_date"], "to_date": leave["to_date"]},
        {"$set": {"status": "Pending"}})
    if not claimed:
        raise HTTPException(status_code=400, detail="Leave already processed")
    if leave.get("status") == "Approved":
        d = date.fromisoformat(leave["from_date"])
        end = date.fromisoformat(leave["to_date"])
        while d <= end:
            att = await db.attendance.find_one({"employee_id": leave["employee_id"], "date": d.isoformat(), "org_id": user["org_id"]})
            if att and not att.get("check_in") and att.get("status") in ("Leave", "Half Day", "Permission", "Work from Home"):
                await db.attendance.delete_one({"id": att["id"]})
            d += timedelta(days=1)
    upd = {"postponed": True, "postponed_from": leave["from_date"], "postponed_from_to": leave.get("to_date"),
           "from_date": nf.isoformat(), "to_date": nt.isoformat()}
    if leave.get("category") == "Full Day":
        upd["days"] = leave_days({"from_date": nf.isoformat(), "to_date": nt.isoformat()})
    await db.leaves.update_one({"id": leave_id, "org_id": user["org_id"]}, {"$set": upd})
    if leave.get("category") == "Permission":
        await safe_refresh_lates(leave["employee_id"], user["org_id"], leave["from_date"][:7])
    return await approve_leave(leave_id, {"reason": (payload.get("reason") or "").strip()}, user)


@api.put("/leaves/{leave_id}/reject")
async def reject_leave(leave_id: str, payload: dict = None, user: dict = Depends(require_leave_admin())):
    reason = ((payload or {}).get("reason") or "").strip()
    if reason == "":
        raise HTTPException(status_code=400, detail="Please enter a reason for rejecting")
    leave = await db.leaves.find_one({"id": leave_id, "org_id": user["org_id"]}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Not found")
    was_approved = leave.get("status") == "Approved"
    res = await db.leaves.update_one({"id": leave_id, "org_id": user["org_id"], "status": {"$in": ["Pending", "Approved"]}}, {"$set": {"status": "Rejected", "decided_by": user.get("name"), "decided_by_role": user.get("role"), "decision_reason": reason, "decision_seen": False, "decided_at": datetime.now(timezone.utc).isoformat()}})
    if res.modified_count == 0:
        raise HTTPException(status_code=400, detail="Leave already processed")
    if was_approved:
        d = date.fromisoformat(leave["from_date"])
        end = date.fromisoformat(leave["to_date"])
        while d <= end:
            att = await db.attendance.find_one({"employee_id": leave["employee_id"], "date": d.isoformat(), "org_id": user["org_id"]})
            if att and not att.get("check_in") and att.get("status") in ("Leave", "Half Day", "Permission", "Work from Home"):
                await db.attendance.delete_one({"id": att["id"]})
            d += timedelta(days=1)
    if leave.get("category") == "Permission":
        await safe_refresh_lates(leave["employee_id"], user["org_id"], leave["from_date"][:7])
    await post_leave_update(user["org_id"], f"❌ {leave['employee_name']}'s {leave_label(leave)} was rejected by {user.get('name')}", user["id"])
    emp_user = await db.users.find_one({"employee_id_ref": leave["employee_id"]})
    if emp_user:
        await create_notification(emp_user["id"], "leave", f"Your {'approved ' if was_approved else ''}{leave_label(leave)} on {leave['from_date']}{(' to ' + leave['to_date']) if leave.get('to_date') and leave['to_date'] != leave['from_date'] else ''} was rejected by {user.get('name')}{(' | Reason: ' + reason) if reason else ''}")
    return await db.leaves.find_one({"id": leave_id}, {"_id": 0})


class RejectDateIn(BaseModel):
    date: str
    reason: str = ""


@api.put("/leaves/{leave_id}/reject-date")
async def reject_leave_date(leave_id: str, body: RejectDateIn, user: dict = Depends(require_leave_admin())):
    """Reject only one date of an approved leave; the other dates stay approved."""
    leave = await db.leaves.find_one({"id": leave_id, "org_id": user["org_id"]}, {"_id": 0})
    if not leave:
        raise HTTPException(status_code=404, detail="Not found")
    day = body.date
    reason = (body.reason or "").strip()
    if reason == "":
        raise HTTPException(status_code=400, detail="Please enter a reason for rejecting")
    if leave.get("status") != "Approved" or not (leave["from_date"] <= day <= leave["to_date"]):
        raise HTTPException(status_code=400, detail="This date is not part of an approved leave")
    worked = leave.get("worked_dates") or []
    if is_week_off(day) and leave.get("category") != "Permission":
        raise HTTPException(status_code=400, detail="Sunday is a weekly off, not a leave day")
    if day in worked:
        raise HTTPException(status_code=400, detail="Employee already came to work on this date")

    first, last = date.fromisoformat(leave["from_date"]), date.fromisoformat(leave["to_date"])
    all_days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    pos = all_days.index(day)
    # dates still on leave before and after the rejected one
    parts = [p for p in (all_days[:pos], all_days[pos + 1:]) if p and leave_days({"from_date": p[0], "to_date": p[-1], "worked_dates": worked})]
    if not parts:  # nothing else left, so this is a normal full rejection
        return await reject_leave(leave_id, {"reason": reason}, user)

    note = (leave.get("rejected_days") or []) + [day]

    def part_fields(p):
        return {"from_date": p[0], "to_date": p[-1], "days": leave_days({"from_date": p[0], "to_date": p[-1], "worked_dates": worked}),
                "worked_dates": [d for d in worked if d in p], "rejected_days": note,
                "rejected_reasons": {**(leave.get("rejected_reasons") or {}), day: reason}}

    res = await db.leaves.update_one(
        {"id": leave_id, "status": "Approved", "from_date": leave["from_date"], "to_date": leave["to_date"]},
        {"$set": part_fields(parts[0])})
    if not res.modified_count:
        raise HTTPException(status_code=400, detail="Leave already changed. Please refresh.")
    if len(parts) == 2:  # middle date: the later dates become their own approved leave
        await db.leaves.insert_one({**leave, **part_fields(parts[1]), "id": uid(), "decision_seen": True})

    att = await db.attendance.find_one({"employee_id": leave["employee_id"], "date": day, "org_id": user["org_id"]})
    if att and not att.get("check_in") and att.get("status") in ("Leave", "Half Day", "Permission", "Work from Home"):
        await db.attendance.delete_one({"id": att["id"]})

    nice = date.fromisoformat(day).strftime("%d %b")
    await post_leave_update(user["org_id"], f"❌ {leave['employee_name']}'s {leave.get('leave_type')} on {nice} was rejected by {user.get('name')}", user["id"])
    emp_user = await db.users.find_one({"employee_id_ref": leave["employee_id"]})
    if emp_user:
        await create_notification(emp_user["id"], "leave", f"Your leave on {nice} was rejected by {user.get('name')}{(' | Reason: ' + reason) if reason else ''}")
    return {"ok": True}


# ---------------- tasks ----------------
def serialize_task(t: dict) -> dict:
    t.pop("_id", None)
    return t


async def ensure_task(task_id: str, user: dict) -> dict:
    t = await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]}, {"_id": 0})
    if not t:
        raise HTTPException(status_code=404, detail="Not found")
    if user["role"] == "staff":  # staff can use only tasks assigned to them
        emp = await get_employee_for_user(user)
        if not emp or t.get("assignee_id") != emp["id"]:
            raise HTTPException(status_code=403, detail="Not allowed")
    if user["role"] == "team_leader" and t.get("assignee_id"):
        if t["assignee_id"] not in [e["id"] for e in await list_employees(user)]:
            raise HTTPException(status_code=403, detail="Not your team")
    return t


@api.get("/tasks")
async def list_tasks(user: dict = Depends(get_current_user)):
    if user["role"] == "staff":
        emp = await get_employee_for_user(user)
        q = {"org_id": user["org_id"], "assignee_id": emp["id"] if emp else "none"}
        c = _cut(await inactive_cutoff(user))
        if c:
            q["created_at"] = {"$lt": c}
    elif user["role"] == "team_leader":
        emps = await list_employees(user)
        ids = [e["id"] for e in emps]
        q = {"org_id": user["org_id"], "$or": [{"assignee_id": {"$in": ids}}, {"assignee_id": None}]}
    else:
        q = {"org_id": user["org_id"]}
    tasks = await db.tasks.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    return tasks


@api.post("/tasks")
async def create_task(body: TaskIn, user: dict = Depends(require_roles("admin", "team_leader"))):
    checklist = [{"id": uid(), "text": c, "done": False} for c in body.checklist if c.strip()]
    assignee_name = ""
    if body.assignee_id:
        ae = await db.employees.find_one({"id": body.assignee_id, "org_id": user["org_id"]}, {"_id": 0})
        assignee_name = ae["name"] if ae else ""
    doc = {"id": uid(), "org_id": user["org_id"], "title": body.title,
           "description": body.description, "assignee_id": body.assignee_id,
           "assignee_name": assignee_name, "due_date": body.due_date,
           "priority": body.priority, "status": body.status,
           "checklist": checklist, "comments": [],
           "created_by": user["id"], "created_at": now_utc().isoformat()}
    await db.tasks.insert_one(doc)
    if body.assignee_id:
        au = await db.users.find_one({"employee_id_ref": body.assignee_id})
        if au:
            await create_notification(au["id"], "task", f"New task assigned: {body.title}")
    await log_activity(user["org_id"], f"Task created: {body.title}")
    return serialize_task(doc)


@api.get("/tasks/{task_id}")
async def get_task(task_id: str, user: dict = Depends(get_current_user)):
    return await ensure_task(task_id, user)


@api.put("/tasks/{task_id}")
async def update_task(task_id: str, body: TaskUpdateIn, user: dict = Depends(get_current_user)):
    await ensure_task(task_id, user)
    if user["role"] == "staff":  # staff can't edit task details or reassign
        raise HTTPException(status_code=403, detail="Not allowed")
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if "assignee_id" in upd:
        ae = await db.employees.find_one({"id": upd["assignee_id"], "org_id": user["org_id"]}, {"_id": 0})
        upd["assignee_name"] = ae["name"] if ae else ""
    await db.tasks.update_one({"id": task_id, "org_id": user["org_id"]}, {"$set": upd})
    return await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]}, {"_id": 0})


@api.put("/tasks/{task_id}/status")
async def update_task_status(task_id: str, body: StatusIn, user: dict = Depends(get_current_user)):
    await ensure_task(task_id, user)
    await db.tasks.update_one({"id": task_id, "org_id": user["org_id"]}, {"$set": {"status": body.status}})
    return await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]}, {"_id": 0})


@api.post("/tasks/{task_id}/checklist")
async def add_checklist(task_id: str, body: ChecklistAddIn, user: dict = Depends(get_current_user)):
    await ensure_task(task_id, user)
    item = {"id": uid(), "text": body.text, "done": False}
    await db.tasks.update_one({"id": task_id, "org_id": user["org_id"]}, {"$push": {"checklist": item}})
    return await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]}, {"_id": 0})


@api.put("/tasks/{task_id}/checklist")
async def toggle_checklist(task_id: str, body: ChecklistToggleIn, user: dict = Depends(get_current_user)):
    await ensure_task(task_id, user)
    await db.tasks.update_one({"id": task_id, "org_id": user["org_id"], "checklist.id": body.item_id},
                              {"$set": {"checklist.$.done": body.done}})
                              
    t = await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]})
    if t and t.get("checklist"):
        done_count = sum(1 for c in t["checklist"] if c.get("done"))
        total = len(t["checklist"])
        new_status = t["status"]
        
        if done_count == total and total > 0:
            new_status = "completed"
        elif done_count > 0 and done_count < total:
            new_status = "in_progress"
        elif done_count == 0 and t["status"] != "todo":
            new_status = "todo"
            
        if new_status != t["status"]:
            await db.tasks.update_one({"id": task_id, "org_id": user["org_id"]}, {"$set": {"status": new_status}})
            t["status"] = new_status
            
    t.pop("_id", None)
    return t


@api.post("/tasks/{task_id}/comments")
async def add_comment(task_id: str, body: CommentIn, user: dict = Depends(get_current_user)):
    await ensure_task(task_id, user)
    comment = {"id": uid(), "text": body.text, "author": user["name"],
               "created_at": now_utc().isoformat()}
    await db.tasks.update_one({"id": task_id, "org_id": user["org_id"]}, {"$push": {"comments": comment}})
    return await db.tasks.find_one({"id": task_id, "org_id": user["org_id"]}, {"_id": 0})


@api.delete("/tasks/{task_id}")
async def delete_task(task_id: str, user: dict = Depends(require_roles("admin", "team_leader"))):
    await ensure_task(task_id, user)
    await db.tasks.delete_one({"id": task_id, "org_id": user["org_id"]})
    return {"ok": True}


# ---------------- payroll ----------------
def month_working_days(month: str) -> int:
    y, m = int(month[:4]), int(month[5:7])
    if m == 12:
        nxt = date(y + 1, 1, 1)
    else:
        nxt = date(y, m + 1, 1)
    first = date(y, m, 1)
    total = (nxt - first).days
    wd = 0
    d = first
    while d < nxt:
        if d.weekday() != 6:  # exclude Sundays
            wd += 1
        d += timedelta(days=1)
    return wd


async def permission_paid_days(employee_id: str, month: str, att: list, rows: Optional[list] = None) -> int:
    """Approved in-limit Permission days not already counted in attendance."""
    counted = {a["date"][:10] for a in att
               if a.get("status") in ("Present", "Late", "Work from Home", "Holiday", "Half Day")}
    if rows is None:
        rows = await db.leaves.find({"employee_id": employee_id, "status": "Approved",
                                 "category": "Permission", "over_limit": {"$ne": True},
                                 "leave_type": {"$nin": ["Unpaid Leave", "Work from Home"]},
                                 "from_date": {"$regex": f"^{month}"}}, {"_id": 0}).to_list(50)
    days = set()
    for l in rows:
        d, end = date.fromisoformat(l["from_date"][:10]), date.fromisoformat(l["to_date"][:10])
        while d <= end:
            days.add(d.isoformat())
            d += timedelta(days=1)
    return len(days - counted)


@api.post("/payroll/generate")
async def generate_payroll(month: str, user: dict = Depends(require_roles("admin"))):
    try:
        if datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="Month must be in YYYY-MM format")
    await refresh_rejoins(user.get("org_id"))
    emps = await db.employees.find({"org_id": user["org_id"], "status": "Active"}, {"_id": 0}).to_list(500)
    wd = month_working_days(month)
    extra_dim = max(0, calendar.monthrange(int(month[:4]), int(month[5:7]))[1] - 30)
    results = []
    emp_ids = [e["id"] for e in emps]
    att_by_emp, prev_by_emp = {}, {}
    for a in await db.attendance.find({"employee_id": {"$in": emp_ids}, "date": {"$regex": f"^{month}"}}, {"_id": 0}).to_list(None):
        att_by_emp.setdefault(a["employee_id"], []).append(a)
    for x in await db.payroll.find({"employee_id": {"$in": emp_ids}, "month": month}).to_list(None):
        prev_by_emp.setdefault(x["employee_id"], x)
    perms = {}
    for l in await db.leaves.find({"employee_id": {"$in": emp_ids}, "status": "Approved", "category": "Permission",
                                   "over_limit": {"$ne": True}, "leave_type": {"$nin": ["Unpaid Leave", "Work from Home"]},
                                   "from_date": {"$regex": f"^{month}"}}, {"_id": 0}).to_list(None):
        perms.setdefault(l["employee_id"], []).append(l)
    for e in emps:
        salary = e.get("monthly_salary", 0)
        per_day = salary / calendar.monthrange(int(month[:4]), int(month[5:7]))[1]  # salary / days in month
        att = att_by_emp.get(e["id"], [])
        present_days = 0
        overtime_hours = 0
        DAY_VALUE = {"Present": 1, "Late": 1, "Work from Home": 1, "Holiday": 1, "Half Day": 0.5}
        sun_days = 0
        d31 = 0
        for a in att:
            v = DAY_VALUE.get(a.get("status"), 0)
            if date.fromisoformat(a["date"][:10]).weekday() == 6:
                if a.get("check_in"):
                    sun_days += v
            else:
                present_days += v
                if int(a["date"][8:10]) == 31:
                    d31 += v
            if a.get("hours", 0) > 9:
                overtime_hours += a["hours"] - 9
        # paid approved leaves
        # Casual / Sick / Other leaves are now treated as LOP (full day = 1, half day = 0.5),
        # so only "Permission" leaves are still counted as paid days here.
        paid_leave_days = await permission_paid_days(e["id"], month, att, perms.get(e["id"], []))
        
        payable_days = present_days + paid_leave_days
        lop_days = max(0, wd - payable_days)  # 31st counted like any other day
        lop = round(per_day * lop_days, 2)
        overtime = 0  # round((per_day / 8) * overtime_hours, 2)  # overtime disabled
        prev = prev_by_emp.get(e["id"]) or {}
        incentive = prev.get("incentive", 0)
        deduction = prev.get("deduction", 0)
        extras = {k: prev.get(k, 0) for k in EXTRA_KEYS}
        extras["extra_duty_days"] = sun_days
        extras["extra_day_count"] = 0
        extras["extra_day"] = 0  # no separate 31st-day pay
        if not prev.get("extra_duty_manual"):
            extras["extra_duty"] = round(per_day * sun_days, 2)  # Sunday duty = salary / days in month
        if prev.get("att_manual"):
            wd_m = prev.get("working_days") or wd
            lop_days = max(0, wd_m - prev.get("present_days", 0))
            lop = round(per_day * lop_days, 2)
            extras.update(extra_day=0, extra_day_count=0, att_manual=True, working_days=wd_m, present_days=prev.get("present_days", 0), weekly_off=prev.get("weekly_off", 0))
        net = calc_net(salary, lop, overtime, incentive, deduction, extras)
        existing = prev_by_emp.get(e["id"])
        doc = {"employee_id": e["id"], "employee_name": e["name"],
               "employee_code": e["employee_code"], "org_id": user["org_id"],
               "month": month, "salary": salary, "lop": lop, "lop_days": lop_days,
               "overtime": overtime, "overtime_hours": round(overtime_hours, 1),
               "incentive": incentive, "deduction": deduction, "net": net,
               "working_days": wd, "present_days": present_days, "paid_leave_days": paid_leave_days, **extras, "status": "Draft"}
        if existing:
            doc["id"] = existing["id"]
            doc["status"] = existing.get("status", "Draft")
            await db.payroll.update_one({"id": existing["id"]}, {"$set": doc})
        else:
            doc["id"] = uid()
            await db.payroll.insert_one(dict(doc))
        doc.pop("_id", None)
        results.append(doc)
    await log_activity(user["org_id"], f"Payroll generated for {month}")
    return results


@api.get("/payroll")
async def list_payroll(month: str, user: dict = Depends(require_roles("admin", "team_leader"))):
    q = {"org_id": user["org_id"], "month": month}
    if user["role"] == "team_leader":  # own approved payslip only
        q.update({"employee_id": user.get("employee_id_ref") or "none", "status": {"$in": ["Approved", "Paid"]}})
    return await db.payroll.find(q, {"_id": 0}).to_list(500)


EXTRA_KEYS = ["extra_duty", "extra_day", "pf", "esi", "advance"]
EMP_KEYS = ["department", "designation", "joining_date", "location", "business_unit",
            "pan_number", "bank_name", "bank_account", "ifsc", "pf_number", "esi_number"]


def calc_net(salary, lop, overtime, incentive, deduction, extras):
    earn = salary + overtime + incentive + extras.get("extra_duty", 0) + extras.get("extra_day", 0)
    ded = lop + deduction + sum(extras.get(k, 0) for k in ["pf", "esi", "advance"])
    return round(max(0, earn - ded), 2)


class PayrollAdjustIn(BaseModel):
    incentive: Optional[float] = None
    autos: Optional[float] = None
    deduction: Optional[float] = None
    extra_duty: Optional[float] = None
    pf: Optional[float] = None
    esi: Optional[float] = None
    advance: Optional[float] = None
    leave_balance: Optional[float] = None
    att_manual: Optional[bool] = None
    extra_duty_manual: Optional[bool] = None
    extra_duty_days: Optional[float] = None
    lop: Optional[float] = None
    lop_days: Optional[float] = None
    working_days: Optional[float] = None
    present_days: Optional[float] = None
    weekly_off: Optional[float] = None
    employee: Optional[dict] = None


@api.put("/payroll/{pid}/adjust")
async def adjust_payroll(pid: str, body: PayrollAdjustIn, user: dict = Depends(require_roles("admin"))):
    p = await db.payroll.find_one({"id": pid, "org_id": user["org_id"]}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    upd = {k: v for k, v in body.model_dump().items() if v is not None and k != "employee"}
    mg = {**p, **upd}
    upd["net"] = calc_net(mg["salary"], mg["lop"], 0, mg.get("incentive", 0),
                          mg.get("deduction", 0), {k: mg.get(k, 0) for k in EXTRA_KEYS})
    await db.payroll.update_one({"id": pid, "org_id": user["org_id"]}, {"$set": upd})
    if body.employee:
        eu = {k: str(v) for k, v in body.employee.items() if k in EMP_KEYS}
        if eu:
            await db.employees.update_one({"id": p["employee_id"], "org_id": user["org_id"]}, {"$set": eu})
    return await db.payroll.find_one({"id": pid, "org_id": user["org_id"]}, {"_id": 0})


@api.put("/payroll/{pid}/status")
async def payroll_status(pid: str, body: PayrollStatusIn, user: dict = Depends(require_roles("admin"))):
    p = await db.payroll.find_one({"id": pid, "org_id": user["org_id"]}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    await db.payroll.update_one({"id": pid, "org_id": user["org_id"]}, {"$set": {"status": body.status}})
    if body.status == "Paid" and p:
        eu = await db.users.find_one({"employee_id_ref": p["employee_id"], "org_id": user["org_id"]})
        if eu:
            await create_notification(eu["id"], "payroll", f"Payslip for {p['month']} is ready")
    return await db.payroll.find_one({"id": pid, "org_id": user["org_id"]}, {"_id": 0})


@api.get("/payroll/me")
async def my_payslips(user: dict = Depends(get_current_user)):
    emp = await get_employee_for_user(user)
    if not emp:
        return []
    rows = await db.payroll.find({"employee_id": emp["id"], "status": {"$in": ["Approved", "Paid"]}}, {"_id": 0}).sort("month", -1).to_list(50)
    if user.get("role") not in INACTIVE_EXEMPT_ROLES and emp.get("status") == "Inactive":
        rows = [r for r in rows if r["month"] < (emp.get("relieving_date") or "9999-99")[:7]]
    return rows


@api.get("/payslip/{pid}")
async def get_payslip(pid: str, user: dict = Depends(get_current_user)):
    p = await db.payroll.find_one({"id": pid}, {"_id": 0})
    if not p:
        raise HTTPException(status_code=404, detail="Not found")
    if p.get("org_id") != user["org_id"]:
        raise HTTPException(status_code=403, detail="Not allowed")
    if user["role"] in ("staff", "team_leader"):
        self_emp = await get_employee_for_user(user)
        if not self_emp or p["employee_id"] != self_emp["id"]:
            raise HTTPException(status_code=403, detail="Not allowed")
        if p.get("status") not in ("Approved", "Paid"):
            raise HTTPException(status_code=403, detail="Payslip is not approved yet")
    emp = await db.employees.find_one({"id": p["employee_id"]}, {"_id": 0})
    company = await db.companies.find_one({"id": p["org_id"]}, {"_id": 0})
    att = await db.attendance.find({"employee_id": p["employee_id"], "date": {"$regex": f"^{p['month']}"}}, {"_id": 0}).to_list(62)
    DV = {"Present": 1, "Late": 1, "Work from Home": 1, "Holiday": 1, "Half Day": 0.5}
    import calendar as _cal
    _sun = lambda a: date.fromisoformat(a["date"][:10]).weekday() == 6
    p["auto_present_days"] = sum(DV.get(a.get("status"), 0) for a in att if not _sun(a))
    p["auto_extra_duty_days"] = sum(DV.get(a.get("status"), 0) for a in att if _sun(a) and a.get("check_in"))
    p["auto_working_days"] = month_working_days(p["month"])
    if p.get("status") == "Draft":
        p["paid_leave_days"] = await permission_paid_days(p["employee_id"], p["month"], att)
    p["days_in_month"] = _cal.monthrange(int(p["month"][:4]), int(p["month"][5:7]))[1]
    return {"payroll": p, "employee": emp, "company": company}


# ---------------- notifications ----------------
@api.get("/notifications")
async def list_notifications(user: dict = Depends(get_current_user)):
    await process_due_reminders(user)
    q = {"user_id": user["id"]}
    c = _cut(await inactive_cutoff(user))
    if c:
        q["created_at"] = {"$lt": c}
    rows = await db.notifications.find(q, {"_id": 0}).sort("created_at", -1).to_list(50)
    return rows


@api.put("/notifications/{nid}/read")
async def read_notification(nid: str, user: dict = Depends(get_current_user)):
    await db.notifications.update_one({"id": nid, "user_id": user["id"]}, {"$set": {"read": True}})
    return {"ok": True}


@api.put("/notifications/read-all")
async def read_all(user: dict = Depends(get_current_user)):
    await db.notifications.update_many({"user_id": user["id"]}, {"$set": {"read": True}})
    return {"ok": True}


# ---------------- dashboard ----------------
@api.get("/dashboard")
async def dashboard(user: dict = Depends(get_current_user)):
    today = today_str()
    is_admin = user["role"] in ("admin", "team_leader", "admin_staff")
    is_staff = user["role"] in ("staff", "admin_staff")
    
    out = {"role": user["role"]}
    tasks = await list_tasks(user)
    
    if is_admin:
        rows = await all_attendance(date=today, user=user)
        emp_count = len(rows)
        present = len([r for r in rows if r["status"] in ("Present", "Late")])
        late = len([r for r in rows if r["status"] == "Late"])
        on_leave = len([r for r in rows if r["status"] == "Leave"])
        task_counts = {
            "todo": len([t for t in tasks if t["status"] == "todo"]),
            "in_progress": len([t for t in tasks if t["status"] == "in_progress"]),
            "completed": len([t for t in tasks if t["status"] == "completed"]),
            "overdue": len([t for t in tasks if t.get("due_date") and t["due_date"] < today and t["status"] != "completed"]),
        }
        month = today[:7]
        payroll = await db.payroll.find({"org_id": user["org_id"], "month": month}, {"_id": 0}).to_list(500)
        payroll_total = round(sum(p["net"] for p in payroll), 2)
        acts = await db.activities.find({"org_id": user["org_id"]}, {"_id": 0}).sort("created_at", -1).to_list(5)
        out.update({
            "stats": {"employees": emp_count, "present": present, "late": late, "on_leave": on_leave},
            "attendance_today": rows, "task_counts": task_counts, "payroll_total": payroll_total,
            "activities": acts
        })
        
    if is_staff:
        emp = await get_employee_for_user(user)
        todoc = await db.attendance.find_one({"employee_id": emp["id"], "date": today}, {"_id": 0}) if emp else None
        
        if not is_admin:
            task_counts = {
                "todo": len([t for t in tasks if t["status"] == "todo"]),
                "in_progress": len([t for t in tasks if t["status"] == "in_progress"]),
                "completed": len([t for t in tasks if t["status"] == "completed"]),
            }
            out["task_counts"] = task_counts
            
        bal = await monthly_leave_balance(emp["id"]) if emp else None
        available = 0
        if bal:
            available = (bal["casual"] - bal["used_casual"]) + (bal["sick"] - bal["used_sick"])
            
        latest = None
        open_tasks = [t for t in tasks if t["status"] != "completed"]
        if open_tasks:
            latest = open_tasks[0]
            
        out.update({
            "employee": emp, "today": todoc,
            "leave_available": available, "latest_task": latest
        })
        # Check if they are officially on leave today (Approved leaves automatically set todoc status to Leave)
        is_on_leave = False
        if todoc and todoc.get("status") == "Leave" and not is_week_off(today):
            is_on_leave = True
            
        out["is_on_leave_today"] = is_on_leave
        
    return out


# ---------------- My Space ----------------
class MySpaceIn(BaseModel):
    type: Literal["note", "reminder", "checklist", "table", "file"]
    title: str = "Untitled"
    content: Optional[str] = ""
    visibility: Literal["private", "team", "company"] = "private"
    status: Literal["new", "in_progress", "completed"] = "new"
    pinned: bool = False
    reminder_date: Optional[str] = None
    reminder_time: Optional[str] = None
    repeat: Optional[str] = "none"
    checklist: Optional[list] = None
    table_data: Optional[dict] = None
    attachments: Optional[list] = None


class MySpaceUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    visibility: Optional[Literal["private", "team", "company"]] = None
    status: Optional[Literal["new", "in_progress", "completed"]] = None
    pinned: Optional[bool] = None
    reminder_date: Optional[str] = None
    reminder_time: Optional[str] = None
    repeat: Optional[str] = None
    checklist: Optional[list] = None
    table_data: Optional[dict] = None
    attachments: Optional[list] = None


async def my_team_id(user: dict) -> Optional[str]:
    emp = await get_employee_for_user(user)
    if not emp:
        return None
    if user["role"] == "team_leader":
        return emp["id"]
    return emp.get("team_leader_id")


async def can_view_item(item: dict, user: dict) -> bool:
    if item.get("org_id") != user["org_id"]:
        return False
    if item.get("owner_id") == user["id"]:
        return True
    vis = item.get("visibility", "private")
    if vis == "company":
        return True
    if vis == "team":
        if user["role"] in ("admin", "admin_staff"):
            return True
        return item.get("team_id") and item.get("team_id") == await my_team_id(user)
    return False


async def process_due_reminders(user: dict):
    now = now_ist()
    items = await db.myspace_items.find({"org_id": user["org_id"], "owner_id": user["id"],
                                         "type": "reminder", "bell_notification_sent": {"$ne": True}}, {"_id": 0}).to_list(200)
    for it in items:
        if not it.get("reminder_date"):
            continue
        dt_str = f'{it["reminder_date"]}T{(it.get("reminder_time") or "09:00")}:00'
        try:
            due = datetime.fromisoformat(dt_str).replace(tzinfo=IST)
        except Exception:
            continue
        if due <= now:
            await create_notification(user["id"], "reminder", f"Reminder: {it['title']}")
            rep = it.get("repeat", "none")
            if rep and rep != "none":
                nd = date.fromisoformat(it["reminder_date"]) + (timedelta(days=1) if rep == "daily" else timedelta(days=7) if rep == "weekly" else timedelta(days=30))
                await db.myspace_items.update_one({"id": it["id"]}, {"$set": {"reminder_date": nd.isoformat(), "bell_notification_sent": False, "reminder_sent": False}})
            else:
                await db.myspace_items.update_one({"id": it["id"]}, {"$set": {"bell_notification_sent": True}})


from datetime import timedelta

@api.get("/myspace/active_reminders")
async def get_active_reminders(user: dict = Depends(get_current_user)):
    now = now_ist()
    target = now + timedelta(minutes=5)
    items = await db.myspace_items.find({
        "owner_id": user["id"],
        "type": "reminder",
        "status": {"$ne": "completed"},
        "reminder_sent": {"$ne": True}
    }, {"_id": 0}).to_list(100)
    
    due_items = []
    for it in items:
        if not it.get("reminder_date") or not it.get("reminder_time"):
            continue
        try:
            rm_dt = datetime.strptime(f'{it["reminder_date"]} {it["reminder_time"]}', "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
            snoozed_until = it.get("snoozed_until")
            if snoozed_until:
                sz_dt = datetime.fromisoformat(snoozed_until)
                if now < sz_dt:
                    continue
            if target >= rm_dt:
                due_items.append(it)
        except Exception:
            pass
    return due_items

@api.put("/myspace/{item_id}/snooze")
async def snooze_reminder(item_id: str, user: dict = Depends(get_current_user)):
    now = now_ist()
    sz_dt = now + timedelta(minutes=5)
    await db.myspace_items.update_one({"id": item_id, "owner_id": user["id"]}, {"$set": {"snoozed_until": sz_dt.isoformat()}})
    return {"ok": True}

@api.put("/myspace/{item_id}/dismiss")
async def dismiss_reminder(item_id: str, user: dict = Depends(get_current_user)):
    await db.myspace_items.update_one({"id": item_id, "owner_id": user["id"]}, {"$set": {"reminder_sent": True}})
    return {"ok": True}

@api.get("/myspace")
async def list_myspace(filter: str = "all", q: Optional[str] = None, status: Optional[str] = None, user: dict = Depends(get_current_user)):
    team = await my_team_id(user)
    conds = [{"owner_id": user["id"]}, {"visibility": "company"}]
    if user["role"] in ("admin", "admin_staff"):
        conds.append({"visibility": "team"})
    elif team:
        conds.append({"visibility": "team", "team_id": team})
    query = {"org_id": user["org_id"], "$or": conds}
    if filter and filter not in ("all", "pinned"):
        query["type"] = filter
    if filter == "pinned":
        query["pinned"] = True
    if status:
        if status not in ("new", "in_progress", "completed"):
            raise HTTPException(status_code=422, detail="Invalid status")
        query["status"] = status
    if q:
        qesc = re.escape(q)
        query["$and"] = [{"$or": [{"title": {"$regex": qesc, "$options": "i"}}, {"content": {"$regex": qesc, "$options": "i"}}]}]
    items = await db.myspace_items.find(query, {"_id": 0}).sort("updated_at", -1).to_list(500)
    return items


@api.post("/myspace")
async def create_myspace(body: MySpaceIn, user: dict = Depends(get_current_user)):
    now = now_utc().isoformat()
    doc = {"id": uid(), "org_id": user["org_id"], "owner_id": user["id"], "owner_name": user["name"],
           "team_id": await my_team_id(user), "type": body.type, "title": body.title or "Untitled",
           "content": body.content or "", "visibility": body.visibility or "private", "status": body.status or "new",
           "pinned": body.pinned,
           "reminder_date": body.reminder_date, "reminder_time": body.reminder_time, "repeat": body.repeat or "none",
           "reminder_sent": False, "checklist": body.checklist or [], "table_data": body.table_data or {"columns": [], "rows": []},
           "attachments": body.attachments or [], "created_at": now, "updated_at": now}
    await db.myspace_items.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.get("/myspace/{item_id}")
async def get_myspace(item_id: str, user: dict = Depends(get_current_user)):
    it = await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})
    if not it or not await can_view_item(it, user):
        raise HTTPException(status_code=404, detail="Not found")
    return it


@api.put("/myspace/{item_id}")
async def update_myspace(item_id: str, body: MySpaceUpdate, user: dict = Depends(get_current_user)):
    it = await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})
    if not it:
        raise HTTPException(status_code=404, detail="Not found")
    if it["owner_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the owner can edit this")
    upd = {k: v for k, v in body.model_dump(exclude_unset=True).items()}
    if not upd:
        return it
    if "reminder_date" in upd or "reminder_time" in upd:
        upd["reminder_sent"] = False
    upd["updated_at"] = now_utc().isoformat()
    await db.myspace_items.update_one({"id": item_id, "org_id": user["org_id"]}, {"$set": upd})
    return await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})


@api.put("/myspace/{item_id}/pin")
async def pin_myspace(item_id: str, user: dict = Depends(get_current_user)):
    it = await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})
    if not it or it["owner_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Not found")
    await db.myspace_items.update_one({"id": item_id, "org_id": user["org_id"]}, {"$set": {"pinned": not it.get("pinned", False)}})
    return await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})


@api.delete("/myspace/{item_id}")
async def delete_myspace(item_id: str, user: dict = Depends(get_current_user)):
    it = await db.myspace_items.find_one({"id": item_id, "org_id": user["org_id"]}, {"_id": 0})
    if not it:
        raise HTTPException(status_code=404, detail="Not found")
    if it["owner_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="Only the owner can delete this")
    await db.myspace_items.delete_one({"id": item_id, "org_id": user["org_id"]})
    return {"ok": True}


@api.post("/myspace/upload")
async def myspace_upload(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    data = await read_upload(file, 5 * 1024 * 1024, "File too large (max 5MB)")
    ctype = check_file_type(file.filename, data)
    b64 = base64.b64encode(data).decode()
    fid = uid()
    await db.myspace_files.insert_one({"id": fid, "org_id": user["org_id"], "owner_id": user["id"],
                                       "name": file.filename, "content_type": ctype, "size": len(data),
                                       "data": b64, "created_at": now_utc().isoformat()})
    return {"file_id": fid, "name": file.filename, "type": ctype, "size": len(data),
            "data_url": f"data:{ctype};base64,{b64}"}


@api.get("/myspace/file/{fid}")
async def myspace_get_file(fid: str, user: dict = Depends(get_current_user)):
    f = await db.myspace_files.find_one({"id": fid, "org_id": user["org_id"]}, {"_id": 0})
    if not f:
        raise HTTPException(status_code=404, detail="Not found")
    if f["owner_id"] != user["id"]:
        item = await db.myspace_items.find_one({"org_id": user["org_id"], "attachments.file_id": fid}, {"_id": 0})
        if not item or not await can_view_item(item, user):
            raise HTTPException(status_code=403, detail="Not allowed")
    return {"name": f["name"], "type": f["content_type"], "size": f["size"],
            "data_url": f.get("data_url") or f"data:{f['content_type']};base64,{f['data']}"}


# ---------------- announcements ----------------
@api.get("/announcements")
async def get_announcements(user: dict = Depends(get_current_user)):
    now = now_ist()
    items = await db.announcements.find({"org_id": user["org_id"]}, {"_id": 0}).sort("created_at", -1).to_list(100)
    c = _cut(await inactive_cutoff(user), ist=True)
    if c:
        items = [i for i in items if (i.get("created_at") or "") < c]
    
    active = []
    for item in items:
        if item.get("expires_at") and datetime.fromisoformat(item["expires_at"]).replace(tzinfo=IST) <= now:
            await db.announcements.delete_one({"id": item["id"]})
        else:
            active.append(item)
            
    return active

@api.post("/announcements")
async def create_announcement(body: AnnouncementIn, user: dict = Depends(require_roles("admin", "team_leader"))):
    if body.image_data:
        check_image_data_url(body.image_data, 10 * 1024 * 1024,
                             ("image/jpeg", "image/png", "image/gif", "image/webp"), "Only JPG, PNG, GIF or WEBP images up to 10MB")
    now = now_ist()
    expires_at = now + timedelta(days=body.duration_days)
    if body.expiry_date:
        try:
            if body.expiry_time:
                expires_at = datetime.fromisoformat(f"{body.expiry_date}T{body.expiry_time}").replace(tzinfo=IST)
            else:
                expires_at = datetime.fromisoformat(f"{body.expiry_date}T23:59:59").replace(tzinfo=IST)
        except:
            pass
            
    doc = {
        "id": uid(),
        "org_id": user["org_id"],
        "title": body.title,
        "type": body.type,
        "message": body.message,
        "link_url": body.link_url,
        "image_data": body.image_data,
        "created_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "created_by": user["name"]
    }
    await db.announcements.insert_one(doc)
    doc.pop("_id", None)
    
    # Notify all staff
    users = await db.users.find({"org_id": user["org_id"]}, {"_id": 0, "id": 1}).to_list(None)
    notes = [{"id": uid(), "user_id": u["id"], "type": "announcement",
              "message": f"New Announcement: {body.title}", "read": False,
              "created_at": now_utc().isoformat()} for u in users if u["id"] != user["id"]]
    if notes:
        await db.notifications.insert_many(notes)
            
    return doc

@api.delete("/announcements/{ann_id}")
async def delete_announcement(ann_id: str, user: dict = Depends(require_roles("admin", "team_leader"))):
    res = await db.announcements.delete_one({"id": ann_id, "org_id": user["org_id"]})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


# ---------------- notices (admin popup) ----------------

@api.post("/notices")
async def create_notice(body: NoticeIn, user: dict = Depends(require_roles("admin"))):
    now = now_ist()
    expires_at = now + timedelta(hours=body.duration_hours)
    last_day = body.to_date or body.from_date
    if last_day:  # keep the notice at least until its own dates are over
        try:
            expires_at = max(expires_at, datetime.fromisoformat(f"{last_day}T23:59:59").replace(tzinfo=IST))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid notice date")
    doc = {
        "id": uid(),
        "org_id": user["org_id"],
        "message": body.message,
        "duration_hours": body.duration_hours,
        "from_date": body.from_date,
        "to_date": body.to_date,
        "from_time": body.from_time,
        "to_time": body.to_time,
        "created_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "created_by": user["name"]
    }
    await db.notices.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.get("/notices/active")
async def get_active_notices(user: dict = Depends(get_current_user)):
    now = now_ist()
    notices = await db.notices.find(
        {"org_id": user["org_id"]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    c = _cut(await inactive_cutoff(user), ist=True)
    if c:
        notices = [n for n in notices if (n.get("created_at") or "") < c]
    
    active = []
    for n in notices:
        if n.get("expires_at") and datetime.fromisoformat(n["expires_at"]).replace(tzinfo=IST) <= now:
            await db.notices.delete_one({"id": n["id"]})
        elif notice_on_now(n, now):
            active.append(n)
            
    return active

def notice_on_now(n: dict, now: datetime) -> bool:
    """Show only within the notice's dates and daily hours (empty = no limit)."""
    d, t = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    if (n.get("from_date") and d < n["from_date"]) or (n.get("to_date") and d > n["to_date"]):
        return False
    a, b = n.get("from_time") or "00:00", n.get("to_time") or "23:59"
    return a <= t <= b if a <= b else (t >= a or t <= b)


@api.get("/notices")
async def list_all_notices(user: dict = Depends(require_roles("admin"))):
    now = now_ist()
    notices = await db.notices.find(
        {"org_id": user["org_id"]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    
    active = []
    for n in notices:
        if n.get("expires_at") and datetime.fromisoformat(n["expires_at"]).replace(tzinfo=IST) <= now:
            await db.notices.delete_one({"id": n["id"]})
        else:
            active.append(n)
            
    return active

@api.delete("/notices/{notice_id}")
async def delete_notice(notice_id: str, user: dict = Depends(require_roles("admin"))):
    res = await db.notices.delete_one({"id": notice_id, "org_id": user["org_id"]})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


# ---------------- chat ----------------

class ChatGroupIn(BaseModel):
    name: str
    members: list[str]

import os as _os
from fastapi.responses import FileResponse as _FR
CHAT_DIR=_os.path.join(_os.path.dirname(__file__),"uploads","chat"); _os.makedirs(CHAT_DIR,exist_ok=True)
@api.get("/map-tile/{z}/{x}/{y}.png")
async def map_tile(z: int, x: int, y: int):
    """Map picture for the selfie stamp, cached in MongoDB."""
    from fastapi.responses import Response as TileResponse
    if not (14 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "Not found")
    key = f"{z}/{x}/{y}"
    doc = await db.map_tiles.find_one({"id": key})
    if not doc:
        def fetch():
            import urllib.request
            q = urllib.request.Request(f"https://tile.openstreetmap.org/{key}.png", headers={"User-Agent": "MySpace/1.0 (+https://myspace.attendy.in)"})
            with urllib.request.urlopen(q, timeout=8) as f:
                return f.read()
        try:
            doc = {"data": await asyncio.to_thread(fetch)}
        except Exception:
            raise HTTPException(404, "Map not available")
        try:
            await db.map_tiles.update_one({"id": key}, {"$set": doc}, upsert=True)
        except Exception as e:  # map still shows, just not cached
            logging.warning(f"map tile not cached: {e}")
    return TileResponse(content=bytes(doc["data"]), media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@api.post("/chat/upload")
async def chat_upload(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    ext=_os.path.splitext(file.filename or "")[1].lower()
    if ext not in {".jpg",".jpeg",".png",".webp",".gif",".pdf",".doc",".docx",".xls",".xlsx",".csv",".txt",".zip",".rar",".ppt",".pptx",".rtf",".odt",".json"}:
        raise HTTPException(400,"File type not allowed")
    data=await read_upload(file, 10*1024*1024, "Max 10 MB")
    check_file_type(file.filename, data)
    name=uid()+ext; await db.chat_files.insert_one({"name": name, "data": data, "filename": file.filename, "size": len(data)})
    kind="image" if ext in {".jpg",".jpeg",".png",".webp",".gif"} else "file"
    return {"url":f"/api/chat/file/{name}","name":file.filename,"type":kind}
@api.get("/chat/file/{name}")
async def chat_file(name: str, user: dict = Depends(get_current_user)):
    me,org=user["id"],user["org_id"]
    gids=[g["id"] async for g in db.chat_groups.find({"org_id":org,"members":me})]
    if not await db.chats.find_one({"org_id":org,"attachment_url":"/api/chat/file/"+name,"$or":[{"sender_id":me},{"recipient_id":{"$in":[None,"","group",me,*gids]}}]}):
        raise HTTPException(404,"Not found")
    doc=await db.chat_files.find_one({"name": _os.path.basename(name)}, {"_id":0,"data":1})
    if doc:
        import mimetypes as _mt
        from fastapi.responses import Response as _Resp
        return _Resp(content=bytes(doc["data"]), media_type=_mt.guess_type(name)[0] or "application/octet-stream")
    f=_os.path.join(CHAT_DIR,_os.path.basename(name))
    if not _os.path.exists(f): raise HTTPException(404,"Not found")
    return _FR(f)

async def ensure_same_org(user, ids):
    ids = [i for i in ids if i]
    if ids and await db.users.find_one({"id": {"$in": ids}, "org_id": {"$ne": user["org_id"]}}):
        raise HTTPException(400, "User is not in your workspace")


@api.post("/chat/groups")
async def create_chat_group(body: ChatGroupIn, user: dict = Depends(require_roles("admin", "admin_staff"))):
    group_id = "grp_" + uid()
    members = body.members
    await ensure_same_org(user, members)
    if user["id"] not in members:
        members.append(user["id"])
        
    doc = {
        "id": group_id,
        "org_id": user["org_id"],
        "name": body.name,
        "created_by": user["id"],
        "members": members,
        "created_at": now_ist().isoformat()
    }
    await db.chat_groups.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api.put("/chat/groups/{group_id}")
async def update_chat_group(group_id: str, body: ChatGroupIn, user: dict = Depends(require_roles("admin", "admin_staff"))):
    group = await db.chat_groups.find_one({"id": group_id, "org_id": user["org_id"]})
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
        
    members = body.members
    await ensure_same_org(user, members)
    if user["id"] not in members:
        members.append(user["id"])
        
    await db.chat_groups.update_one(
        {"id": group_id},
        {"$set": {"name": body.name, "members": members}}
    )
    return {"ok": True}

@api.delete("/chat/groups/{group_id}")
async def delete_chat_group(group_id: str, user: dict = Depends(require_roles("admin", "admin_staff"))):
    group = await db.chat_groups.find_one({"id": group_id, "org_id": user["org_id"]})
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
        
    await db.chat_groups.delete_one({"id": group_id})
    # Also delete all messages in this group
    await db.chats.delete_many({"recipient_id": group_id, "org_id": user["org_id"]})
    return {"ok": True}

@api.get("/chat/groups")
async def get_chat_groups(user: dict = Depends(get_current_user)):
    groups = await db.chat_groups.find({
        "org_id": user["org_id"],
        "members": user["id"]
    }, {"_id": 0}).sort("created_at", -1).to_list(100)
    gids = [g["id"] for g in groups]
    _c = _cut(await inactive_cutoff(user), ist=True)
    _cq = {"created_at": {"$lt": _c}} if _c else {}
    last = {}
    async for r in db.chats.aggregate([
        {"$match": {"org_id": user["org_id"], "recipient_id": {"$in": gids}, "deleted_for": {"$ne": user["id"]}, **_cq}},
        {"$group": {"_id": "$recipient_id", "last": {"$max": "$created_at"}, "unread": {"$sum": {"$cond": [{"$and": [{"$ne": ["$sender_id", user["id"]]}, {"$not": [{"$in": [user["id"], {"$ifNull": ["$read_by", []]}]}]}]}, 1, 0]}}}},
    ]):
        last[r["_id"]] = r
    for g in groups:
        g["last_message_at"] = (last.get(g["id"]) or {}).get("last")
        g["unread_count"] = (last.get(g["id"]) or {}).get("unread", 0)
    groups.sort(key=lambda g: g.get("last_message_at") or g.get("created_at") or "", reverse=True)
    return groups

@api.get("/chat/messages")
async def get_chat_messages(recipient_id: str, user: dict = Depends(get_current_user)):
    # Legacy fallback: some older messages might not have recipient_id, treat them as group messages if no mentions
    if recipient_id == "group":
        query = {
            "org_id": user["org_id"],
            "deleted_for": {"$ne": user["id"]},
            "$or": [
                {"recipient_id": "group"},
                {"recipient_id": {"$exists": False}, "mentions": {"$size": 0}},
                {"recipient_id": {"$exists": False}, "mentions": user["id"]},
                {"recipient_id": {"$exists": False}, "sender_id": user["id"]}
            ]
        }
    elif recipient_id.startswith("grp_"):
        # Verify user is in group
        group = await db.chat_groups.find_one({"id": recipient_id, "members": user["id"]})
        if not group:
            raise HTTPException(status_code=403, detail="Not in group")
        query = {
            "org_id": user["org_id"],
            "recipient_id": recipient_id,
            "deleted_for": {"$ne": user["id"]}
        }
    else:
        query = {
            "org_id": user["org_id"],
            "deleted_for": {"$ne": user["id"]},
            "$or": [
                {"sender_id": user["id"], "recipient_id": recipient_id},
                {"sender_id": recipient_id, "recipient_id": user["id"]}
            ]
        }
    c = _cut(await inactive_cutoff(user), ist=True)
    if c:
        query["created_at"] = {"$lt": c}
    msgs = await db.chats.find(query).sort("created_at", -1).limit(50).to_list(None)
    msgs.reverse()
    
    # Attach sender details (one query for all senders instead of one per message)
    sender_ids = list({m["sender_id"] for m in msgs})
    senders = {u["id"]: u async for u in db.users.find({"id": {"$in": sender_ids}}, {"_id": 0, "id": 1, "name": 1, "role": 1})}
    for m in msgs:
        m.pop("_id", None)
        sender = senders.get(m["sender_id"])
        if sender:
            m["sender_name"] = sender.get("name", "Unknown")
            m["sender_role"] = sender.get("role", "staff")
        else:
            m["sender_name"] = "Unknown"
            m["sender_role"] = "staff"
    return msgs

@api.post("/chat/messages")
async def send_chat_message(body: ChatMsgIn, user: dict = Depends(get_current_user)):
    await ensure_same_org(user, [body.recipient_id, *body.mentions])
    if body.recipient_id and body.recipient_id.startswith("grp_"):
        group = await db.chat_groups.find_one({"id": body.recipient_id, "members": user["id"]})
        if not group:
            raise HTTPException(status_code=403, detail="Not in group")

    msg_id = uid()
    doc = {
        "id": msg_id,
        "org_id": user["org_id"],
        "sender_id": user["id"],
        "message": body.message,
        "attachment_url": body.attachment_url,
        "attachment_name": body.attachment_name,
        "attachment_type": body.attachment_type,
        "mentions": body.mentions,
        "recipient_id": body.recipient_id,
        "deleted_for": [],
        "read_by": [user["id"]],
        "created_at": now_ist().isoformat()
    }
    await db.chats.insert_one(doc)
    
    # Create notifications for mentions
    for m_id in body.mentions:
        await create_notification(m_id, "mention", f"{user.get('name', 'Someone')} mentioned you in chat")
        
    return {"status": "ok", "id": msg_id}

@api.delete("/chat/messages/{msg_id}")
async def delete_chat_message(msg_id: str, for_everyone: str = "false", user: dict = Depends(get_current_user)):
    msg = await db.chats.find_one({"id": msg_id, "org_id": user["org_id"]})
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    if for_everyone == "true" and msg["sender_id"] == user["id"]:
        await db.chats.delete_one({"id": msg_id})
    else:
        await db.chats.update_one({"id": msg_id}, {"$addToSet": {"deleted_for": user["id"]}})
    return {"ok": True}

@api.get("/chat/unread_count")
async def get_unread_chat_count(user: dict = Depends(get_current_user)):
    # Get all groups user is in
    user_groups = await db.chat_groups.find({"members": user["id"]}, {"id": 1}).to_list(100)
    group_ids = [g["id"] for g in user_groups]
    
    query = {
        "org_id": user["org_id"],
        "sender_id": {"$ne": user["id"]},
        "deleted_for": {"$ne": user["id"]},
        "read_by": {"$ne": user["id"]},
        "$or": [
            {"recipient_id": "group"},
            {"recipient_id": user["id"]},
            {"recipient_id": {"$in": group_ids}}
        ]
    }
    c = _cut(await inactive_cutoff(user), ist=True)
    if c:
        query["created_at"] = {"$lt": c}
    count = await db.chats.count_documents(query)
    latest_msg = await db.chats.find_one(query, sort=[("created_at", -1)])
    latest_time = latest_msg["created_at"] if latest_msg else None
    return {"count": count, "latest_time": latest_time}

@api.put("/chat/read/{recipient_id}")
async def mark_chat_read(recipient_id: str, user: dict = Depends(get_current_user)):
    if recipient_id == "group" or recipient_id.startswith("grp_"):
        query = {"org_id": user["org_id"], "recipient_id": recipient_id, "read_by": {"$ne": user["id"]}}
    else:
        query = {"org_id": user["org_id"], "sender_id": recipient_id, "recipient_id": user["id"], "read_by": {"$ne": user["id"]}}
    await db.chats.update_many(query, {"$addToSet": {"read_by": user["id"]}})
    return {"ok": True}

@api.get("/chat/contacts")
async def chat_contacts(user: dict = Depends(get_current_user)):
    org_id = user["org_id"]
    contacts = []
    
    emps = await db.employees.find({"org_id": org_id, "status": {"$ne": "Inactive"}}, {"_id": 0}).to_list(500)
    _c = _cut(await inactive_cutoff(user), ist=True)
    _cq = {"created_at": {"$lt": _c}} if _c else {}
    
    # Pre-fetch users to get roles
    users = await db.users.find({"org_id": org_id}, {"id": 1, "role": 1, "name": 1, "_id": 0}).to_list(500)
    user_roles = {u["id"]: u["role"] for u in users}
    user_names = {u["id"]: u.get("name", "Admin") for u in users}

    for e in emps:
        uid = e.get("user_id")
        role = user_roles.get(uid, "staff") if uid else "staff"
        contacts.append({
            "id": e["id"],
            "user_id": uid,
            "name": e["name"],
            "photo": e.get("photo"),
            "role": role,
            "designation": e.get("designation")
        })
            
    # Also add admins that might not have an employee record (like the main Admin)
    for u in users:
        if u["role"] in ("admin", "admin_staff") and not any(c.get("user_id") == u["id"] for c in contacts):
            contacts.append({
                "id": u["id"],
                "user_id": u["id"],
                "name": user_names.get(u["id"], "Admin"),
                "photo": None,
                "role": "admin"
            })
            
    last = {}
    async for r in db.chats.aggregate([
        {"$match": {"org_id": org_id, "deleted_for": {"$ne": user["id"]}, **_cq,
                    "$or": [{"sender_id": user["id"]}, {"recipient_id": user["id"]}]}},
        {"$project": {"created_at": 1, "sender_id": 1, "read_by": 1, "other": {"$cond": [{"$eq": ["$sender_id", user["id"]]}, "$recipient_id", "$sender_id"]}}},
        {"$group": {"_id": "$other", "last": {"$max": "$created_at"}, "unread": {"$sum": {"$cond": [{"$and": [{"$ne": ["$sender_id", user["id"]]}, {"$not": [{"$in": [user["id"], {"$ifNull": ["$read_by", []]}]}]}]}, 1, 0]}}}},
    ]):
        last[r["_id"]] = r
    result = [c for c in contacts if c.get("user_id") != user["id"]]
    for c in result:
        info = last.get(c.get("user_id") or c["id"]) or {}
        c["last_message_at"] = info.get("last")
        c["unread_count"] = info.get("unread", 0)
    result.sort(key=lambda c: c.get("last_message_at") or "", reverse=True)
    return result

@api.delete("/chat/clear")
async def clear_chat(recipient_id: Optional[str] = "group", user: dict = Depends(get_current_user)):
    if recipient_id == "group":
        query = {
            "org_id": user["org_id"],
            "$or": [
                {"recipient_id": "group"},
                {"recipient_id": {"$exists": False}}
            ]
        }
    else:
        query = {
            "org_id": user["org_id"],
            "$or": [
                {"sender_id": user["id"], "recipient_id": recipient_id},
                {"sender_id": recipient_id, "recipient_id": user["id"]}
            ]
        }
    await db.chats.update_many(query, {"$addToSet": {"deleted_for": user["id"]}})
    return {"ok": True}

@api.delete("/shifts/{shift_id}")
async def delete_shift(shift_id: str, user: dict = Depends(require_roles("admin"))):
    existing = await db.shifts.find_one({"id": shift_id, "org_id": user["org_id"]}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Not found")
    in_use = await db.employees.count_documents({"org_id": user["org_id"], "shift_id": shift_id})
    if in_use:
        raise HTTPException(status_code=400, detail=f"{in_use} staff are using this shift. Change their shift first.")
    await db.shifts.delete_one({"id": shift_id, "org_id": user["org_id"]})
    return {"ok": True}


# include router
app.include_router(api)

from rate_limit import RateLimit
app.add_middleware(RateLimit)
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=[o.strip() for o in os.environ.get('CORS_ORIGINS', 'http://localhost:3000').split(',') if o.strip()]
                  + ["https://localhost", "http://localhost", "capacitor://localhost"],
    allow_origin_regex=os.environ.get('CORS_ORIGIN_REGEX', r'https://([a-z0-9-]+\.)?attendy\.in'),
    allow_methods=["*"],
    allow_headers=["*"],
)


from contextlib import asynccontextmanager


INDEXES = {
    "users": [["org_id"], ["email"], ["phone"], ["employee_id_ref"]],
    "employees": [["org_id"], ["user_id"]],
    "attendance": [["employee_id", "date"], ["org_id", "date"], ["check_out"], ["org_id", "auto_checkout", "date"],
                   ["date", "check_out"], ["check_in_selfie_id"], ["check_out_selfie_id"]],
    "leaves": [["org_id", "status"], ["employee_id"], ["org_id", "status", "from_date", "to_date"]],
    "leave_balances": [["employee_id"]],
    "payroll": [["org_id", "month"], ["employee_id", "month"]],
    "tasks": [["org_id"], ["org_id", "assignee_id", "created_at"]],
    "myspace_items": [["org_id"], ["owner_id"]],
    "chats": [["org_id", "recipient_id", "created_at"], ["org_id", "sender_id"]],
    "chat_groups": [["members"]],
    "notifications": [["user_id"], ["user_id", "created_at"]],
    "selfies": [["id"]],
    "chat_files": [["name"]],
    "push_subscriptions": [["user_id"], ["endpoint"]],
    "reminder_devices": [["user_id"], ["token_hash"], ["fcm_token"]],
    "announcements": [["org_id"]],
    "notices": [["org_id"]],
    "activities": [["org_id"]],
    "attendance_audit_log": [["attendance_id", "changed_at"], ["org_id", "employee_id"]],
    "employee_code_registry": [["org_id", "phone_key"]],
}
for _c in ["users", "employees", "attendance", "tasks", "myspace_items", "myspace_files", "payroll", "shifts",
           "leaves", "leave_balances", "chats", "chat_groups", "notifications", "announcements", "notices",
           "activities", "departments", "designations", "locations", "companies"]:
    INDEXES.setdefault(_c, []).insert(0, ["id"])


async def ensure_indexes():
    """Create MongoDB indexes on startup. Safe to run every time (no-op if they exist)."""
    log = logging.getLogger(__name__)
    ok = failed = 0
    for c, keys in INDEXES.items():
        for k in keys:
            try:
                await db[c].create_index([(f, 1) for f in k])
                ok += 1
            except Exception as e:
                failed += 1
                log.warning(f"index {c}{k} skipped: {e}")
    try:
        await db.employees.create_index([("org_id", 1), ("employee_code", 1)], unique=True, name="unique_employee_code",
                                        partialFilterExpression={"employee_code": {"$gt": ""}})
        ok += 1
    except Exception as e:
        failed += 1
        log.warning(f"unique employee code index skipped, check for duplicate codes: {e}")
    log.info(f"indexes ensured: {ok} ok, {failed} skipped")


@asynccontextmanager
async def lifespan(app):
    import asyncio
    from seed import seed_all
    await seed_all(db)
    await run_migrations()
    await ensure_indexes()
    await db.attendance.create_index("day_key", unique=True, sparse=True)
    app.state.auto_checkout_task = asyncio.create_task(auto_checkout_loop())
    app.state.still_working_push_task = asyncio.create_task(still_working_push_loop())
    app.state.still_working_fcm_task = asyncio.create_task(still_working_fcm_loop())
    app.state.checkout_reminder_task = asyncio.create_task(checkout_reminder_loop())
    app.state.permission_reminder_task = asyncio.create_task(permission_reminder_loop())
    yield
    app.state.auto_checkout_task.cancel()
    app.state.still_working_push_task.cancel()
    app.state.still_working_fcm_task.cancel()
    app.state.checkout_reminder_task.cancel()
    app.state.permission_reminder_task.cancel()
    client.close()

app.router.lifespan_context = lifespan

# Trim spaces from all JSON inputs and search queries
from trim_middleware import TrimMiddleware
app.add_middleware(TrimMiddleware)
