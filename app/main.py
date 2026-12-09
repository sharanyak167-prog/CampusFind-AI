import os
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.ai_engine import ai_engine
from app.auth import create_access_token, get_current_user, hash_password, verify_password
from app.config import settings
from app.database import Base, SessionLocal, engine, get_db
from app.matching_service import run_matching_for_report
from app.models import ClaimVerification, ItemReport, MatchRecord, Notification, User
from app.schemas import (
    ClaimCreate,
    ClaimOut,
    ClaimReview,
    DashboardStats,
    ItemReportOut,
    MatchRecordOut,
    NotificationOut,
    TokenOut,
    UserLogin,
    UserOut,
    UserRegister,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

# Ensure database tables exist at import/reload time as well as lifespan
Base.metadata.create_all(bind=engine)


def _serialize_report(report: ItemReport) -> ItemReportOut:
    return ItemReportOut(
        id=report.id,
        user_id=report.user_id,
        reporter_name=report.user.full_name if report.user else None,
        reporter_usn=report.user.usn_or_id if report.user else None,
        report_type=report.report_type,
        title=report.title,
        category=report.category,
        description=report.description,
        location=report.location,
        incident_date=report.incident_date,
        image_path=report.image_path,
        verification_hint=report.verification_hint,
        status=report.status,
        created_at=report.created_at,
    )


def _serialize_match(match: MatchRecord) -> MatchRecordOut:
    return MatchRecordOut(
        id=match.id,
        lost_item_id=match.lost_item_id,
        found_item_id=match.found_item_id,
        text_score=match.text_score,
        image_score=match.image_score,
        location_score=match.location_score,
        date_score=match.date_score,
        overall_score=match.overall_score,
        status=match.status,
        created_at=match.created_at,
        lost_item=_serialize_report(match.lost_item) if match.lost_item else None,
        found_item=_serialize_report(match.found_item) if match.found_item else None,
    )


def _serialize_claim(claim: ClaimVerification) -> ClaimOut:
    return ClaimOut(
        id=claim.id,
        match_id=claim.match_id,
        lost_item_id=claim.lost_item_id,
        found_item_id=claim.found_item_id,
        claimant_id=claim.claimant_id,
        claimant_name=claim.claimant.full_name if claim.claimant else None,
        claimant_usn=claim.claimant.usn_or_id if claim.claimant else None,
        proof_description=claim.proof_description,
        contact_info=claim.contact_info,
        status=claim.status,
        reviewer_notes=claim.reviewer_notes,
        created_at=claim.created_at,
        reviewed_at=claim.reviewed_at,
        found_item=_serialize_report(claim.found_item) if claim.found_item else None,
        lost_item=_serialize_report(claim.lost_item) if claim.lost_item else None,
    )


def seed_initial_data(db: Session):
    if db.query(User).count() > 0:
        return

    demo_student = User(
        full_name="Sharanya K",
        usn_or_id="4SO24CB050",
        email="sharanya@campus.edu",
        role="student",
        department="CSBS",
        phone="9876543210",
        password_hash=hash_password("campus123"),
    )
    demo_finder = User(
        full_name="Sheik Emad Hussain",
        usn_or_id="4SO24CB051",
        email="emad@campus.edu",
        role="student",
        department="CSBS",
        phone="9876543211",
        password_hash=hash_password("campus123"),
    )
    demo_admin = User(
        full_name="Campus Security Desk",
        usn_or_id="ADMIN001",
        email="admin@campus.edu",
        role="admin",
        department="Administration",
        password_hash=hash_password("admin123"),
    )
    db.add_all([demo_student, demo_finder, demo_admin])
    db.commit()
    db.refresh(demo_student)
    db.refresh(demo_finder)

    now = datetime.now(timezone.utc)
    sample_reports = [
        ItemReport(
            user_id=demo_student.id,
            report_type="lost",
            title="Blue Milton Steel Water Bottle",
            category="Water Bottle",
            description="Matte navy blue Milton insulated steel bottle with a small dent near the base and a CSBS sticker.",
            location="Central Library",
            incident_date=now - timedelta(hours=18),
            verification_hint="Has a small CSBS sticker on the bottom",
            status="open",
        ),
        ItemReport(
            user_id=demo_finder.id,
            report_type="found",
            title="Navy Blue Insulated Bottle",
            category="Water Bottle",
            description="Found a dark blue Milton stainless steel water bottle left on the second floor reading table.",
            location="Central Library",
            incident_date=now - timedelta(hours=14),
            verification_hint="Check sticker/markings with claimant",
            status="open",
        ),
        ItemReport(
            user_id=demo_student.id,
            report_type="lost",
            title="Black Leather Wallet",
            category="Wallet",
            description="Slim black leather bifold wallet containing college ID card and metro pass.",
            location="Main Canteen",
            incident_date=now - timedelta(days=1),
            verification_hint="Contains 4SO24CB050 ID card inside",
            status="open",
        ),
        ItemReport(
            user_id=demo_finder.id,
            report_type="found",
            title="Wireless Earbuds Charging Case",
            category="Electronics",
            description="White wireless earbuds case found near the projector podium in Seminar Hall 2.",
            location="Academic Main Block",
            incident_date=now - timedelta(hours=8),
            verification_hint="Ask for brand and engraving",
            status="open",
        ),
    ]

    for rep in sample_reports:
        rep.text_embedding = ai_engine.encode_text(rep.title, rep.category, rep.description)
        db.add(rep)
    db.commit()

    for rep in sample_reports:
        db.refresh(rep)
        run_matching_for_report(db, rep)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    if os.environ.get("CAMPUSFIND_SKIP_SEED") != "1":
        db = SessionLocal()
        try:
            seed_initial_data(db)
        finally:
            db.close()
    yield


app = FastAPI(
    title="CampusFind AI",
    description="An Intelligent Campus Lost and Found Management System",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": f"Server error: {type(exc).__name__}: {exc}"},
    )

app.mount("/uploads", StaticFiles(directory=str(settings.UPLOAD_DIR)), name="uploads")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index():
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path), headers={"Cache-Control": "no-store"})
    return {"message": "CampusFind AI API is running."}


# -------------------- Auth Endpoints --------------------


@app.post("/api/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegister, db: Session = Depends(get_db)):
    existing = (
        db.query(User)
        .filter(or_(User.email == payload.email, User.usn_or_id == payload.usn_or_id))
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email or USN/ID already exists.",
        )

    user = User(
        full_name=payload.full_name.strip(),
        usn_or_id=payload.usn_or_id.strip().upper(),
        email=payload.email.strip().lower(),
        role=payload.role,
        department=payload.department.strip() if payload.department else None,
        phone=payload.phone.strip() if payload.phone else None,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token({"sub": str(user.id), "role": user.role})
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=TokenOut)
def login(payload: UserLogin, db: Session = Depends(get_db)):
    ident = payload.identifier.strip()
    user = (
        db.query(User)
        .filter(or_(User.email == ident.lower(), User.usn_or_id == ident.upper()))
        .first()
    )
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/USN or password.",
        )
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@app.get("/api/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return UserOut.model_validate(current_user)


# -------------------- Dashboard Stats --------------------


@app.get("/api/stats", response_model=DashboardStats)
def get_stats(db: Session = Depends(get_db)):
    total_lost = db.query(ItemReport).filter(ItemReport.report_type == "lost").count()
    total_found = db.query(ItemReport).filter(ItemReport.report_type == "found").count()
    total_matches = db.query(MatchRecord).filter(MatchRecord.status != "dismissed").count()
    pending_claims = db.query(ClaimVerification).filter(ClaimVerification.status == "pending").count()
    resolved_items = db.query(ItemReport).filter(ItemReport.status == "resolved").count()
    return DashboardStats(
        total_lost=total_lost,
        total_found=total_found,
        total_matches=total_matches,
        pending_claims=pending_claims,
        resolved_items=resolved_items,
        ai_mode=ai_engine.get_mode_summary(),
    )


# -------------------- Item Reports Endpoints --------------------


@app.post("/api/reports", status_code=status.HTTP_201_CREATED)
async def create_report(
    report_type: str = Form(..., pattern="^(lost|found)$"),
    title: str = Form(..., min_length=2, max_length=160),
    category: str = Form(..., min_length=2, max_length=60),
    description: str = Form(..., min_length=5, max_length=2000),
    location: str = Form(..., min_length=2, max_length=120),
    incident_date: str = Form(...),
    verification_hint: Optional[str] = Form(default=None),
    image: Optional[UploadFile] = File(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        parsed_date = datetime.fromisoformat(incident_date.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid incident_date format. Use ISO format (YYYY-MM-DDTHH:MM).",
        )

    saved_image_url: Optional[str] = None
    saved_disk_path: Optional[Path] = None

    if image and image.filename:
        ext = Path(image.filename).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported image format. Allowed: {', '.join(sorted(ALLOWED_IMAGE_EXTS))}",
            )
        filename = f"{uuid.uuid4().hex}{ext}"
        saved_disk_path = settings.UPLOAD_DIR / filename
        with open(saved_disk_path, "wb") as buffer:
            shutil.copyfileobj(image.file, buffer)
        saved_image_url = f"/uploads/{filename}"

    text_emb = ai_engine.encode_text(title, category, description)
    img_emb = ai_engine.encode_image(str(saved_disk_path)) if saved_disk_path else None

    report = ItemReport(
        user_id=current_user.id,
        report_type=report_type,
        title=title.strip(),
        category=category.strip(),
        description=description.strip(),
        location=location.strip(),
        incident_date=parsed_date,
        image_path=saved_image_url,
        verification_hint=verification_hint.strip() if verification_hint else None,
        status="open",
        text_embedding=text_emb,
        image_embedding=img_emb,
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    matches = run_matching_for_report(db, report)
    db.refresh(report)

    return {
        "report": _serialize_report(report),
        "matches": [_serialize_match(m) for m in sorted(matches, key=lambda x: x.overall_score, reverse=True)],
    }


@app.get("/api/reports", response_model=List[ItemReportOut])
def list_reports(
    report_type: Optional[str] = Query(default=None, pattern="^(lost|found)$"),
    category: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = Query(default=None),
    mine: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user),
):
    query = db.query(ItemReport)
    if report_type:
        query = query.filter(ItemReport.report_type == report_type)
    if category:
        query = query.filter(ItemReport.category == category)
    if status_filter:
        query = query.filter(ItemReport.status == status_filter)
    if mine and current_user:
        query = query.filter(ItemReport.user_id == current_user.id)
    if search:
        like = f"%{search.strip()}%"
        query = query.filter(
            or_(
                ItemReport.title.ilike(like),
                ItemReport.description.ilike(like),
                ItemReport.location.ilike(like),
                ItemReport.category.ilike(like),
            )
        )

    reports = query.order_by(ItemReport.created_at.desc()).all()
    return [_serialize_report(r) for r in reports]


@app.get("/api/reports/{report_id}", response_model=ItemReportOut)
def get_report(
    report_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(ItemReport).filter(ItemReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    return _serialize_report(report)


@app.post("/api/reports/{report_id}/rematch", response_model=List[MatchRecordOut])
def rematch_report(
    report_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(ItemReport).filter(ItemReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    matches = run_matching_for_report(db, report)
    return [_serialize_match(m) for m in sorted(matches, key=lambda x: x.overall_score, reverse=True)]


# -------------------- Matches Endpoints --------------------


@app.get("/api/matches", response_model=List[MatchRecordOut])
def list_matches(
    report_id: Optional[int] = Query(default=None),
    mine: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(MatchRecord).filter(MatchRecord.status != "dismissed")
    if report_id is not None:
        query = query.filter(
            or_(MatchRecord.lost_item_id == report_id, MatchRecord.found_item_id == report_id)
        )
    matches = query.order_by(MatchRecord.overall_score.desc()).all()
    if mine:
        matches = [
            m
            for m in matches
            if (m.lost_item and m.lost_item.user_id == current_user.id)
            or (m.found_item and m.found_item.user_id == current_user.id)
        ]
    return [_serialize_match(m) for m in matches]


# -------------------- Ownership Verification & Claims --------------------


@app.post("/api/claims", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
def create_claim(
    payload: ClaimCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    found_item = db.query(ItemReport).filter(ItemReport.id == payload.found_item_id).first()
    if not found_item or found_item.report_type != "found":
        raise HTTPException(status_code=404, detail="Found item report not found.")
    if found_item.status == "resolved":
        raise HTTPException(status_code=400, detail="This item has already been recovered and resolved.")

    claim = ClaimVerification(
        match_id=payload.match_id,
        lost_item_id=payload.lost_item_id,
        found_item_id=payload.found_item_id,
        claimant_id=current_user.id,
        proof_description=payload.proof_description.strip(),
        contact_info=payload.contact_info.strip() if payload.contact_info else current_user.phone or current_user.email,
        status="pending",
    )
    db.add(claim)
    found_item.status = "claim_pending"

    if payload.match_id:
        match_rec = db.query(MatchRecord).filter(MatchRecord.id == payload.match_id).first()
        if match_rec:
            match_rec.status = "claimed"

    db.add(
        Notification(
            user_id=found_item.user_id,
            title="New Ownership Claim Submitted",
            message=(
                f"{current_user.full_name} ({current_user.usn_or_id}) submitted a claim for "
                f"'{found_item.title}'. Please verify ownership."
            ),
            related_item_id=found_item.id,
        )
    )

    db.commit()
    db.refresh(claim)
    return _serialize_claim(claim)


@app.get("/api/claims", response_model=List[ClaimOut])
def list_claims(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claims = db.query(ClaimVerification).order_by(ClaimVerification.created_at.desc()).all()
    if current_user.role != "admin":
        claims = [
            c
            for c in claims
            if c.claimant_id == current_user.id
            or (c.found_item and c.found_item.user_id == current_user.id)
        ]
    return [_serialize_claim(c) for c in claims]


@app.patch("/api/claims/{claim_id}/review", response_model=ClaimOut)
def review_claim(
    claim_id: int,
    payload: ClaimReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    claim = db.query(ClaimVerification).filter(ClaimVerification.id == claim_id).first()
    if not claim:
        raise HTTPException(status_code=404, detail="Claim not found.")

    found_item = claim.found_item
    is_finder = found_item and found_item.user_id == current_user.id
    if not is_finder and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the finder or an admin can review this claim.")

    claim.status = payload.status
    claim.reviewer_notes = payload.reviewer_notes.strip() if payload.reviewer_notes else None
    claim.reviewed_at = datetime.now(timezone.utc)

    if payload.status == "approved":
        if found_item:
            found_item.status = "resolved"
        if claim.lost_item:
            claim.lost_item.status = "resolved"
        if claim.match_id:
            match_rec = db.query(MatchRecord).filter(MatchRecord.id == claim.match_id).first()
            if match_rec:
                match_rec.status = "resolved"

        db.add(
            Notification(
                user_id=claim.claimant_id,
                title="Ownership Verified — Item Ready for Recovery",
                message=(
                    f"Your claim for '{found_item.title if found_item else 'item'}' was approved! "
                    "The report is now marked as resolved."
                ),
                related_item_id=found_item.id if found_item else None,
            )
        )
    else:
        if found_item and found_item.status == "claim_pending":
            found_item.status = "matched"
        db.add(
            Notification(
                user_id=claim.claimant_id,
                title="Ownership Claim Rejected",
                message=(
                    f"Your claim for '{found_item.title if found_item else 'item'}' was not approved. "
                    f"Notes: {claim.reviewer_notes or 'Insufficient verification details.'}"
                ),
                related_item_id=found_item.id if found_item else None,
            )
        )

    db.commit()
    db.refresh(claim)
    return _serialize_claim(claim)


# -------------------- Notifications --------------------


@app.get("/api/notifications", response_model=List[NotificationOut])
def list_notifications(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    notifs = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(30)
        .all()
    )
    return [NotificationOut.model_validate(n) for n in notifs]


@app.patch("/api/notifications/{notif_id}/read", response_model=NotificationOut)
def mark_notification_read(
    notif_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    notif = (
        db.query(Notification)
        .filter(Notification.id == notif_id, Notification.user_id == current_user.id)
        .first()
    )
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")
    notif.is_read = True
    db.commit()
    db.refresh(notif)
    return NotificationOut.model_validate(notif)
