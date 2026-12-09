from typing import List
from sqlalchemy.orm import Session

from app.ai_engine import ai_engine
from app.config import settings
from app.models import ItemReport, MatchRecord, Notification


def run_matching_for_report(db: Session, report: ItemReport) -> List[MatchRecord]:
    """
    Compare a newly created (or updated) report against opposite-type open reports,
    persist/update MatchRecord rows above threshold, and notify owners.
    """
    opposite_type = "found" if report.report_type == "lost" else "lost"
    candidates = (
        db.query(ItemReport)
        .filter(
            ItemReport.report_type == opposite_type,
            ItemReport.status.in_(["open", "matched"]),
            ItemReport.id != report.id,
        )
        .all()
    )

    created_or_updated: List[MatchRecord] = []

    for candidate in candidates:
        lost_item = report if report.report_type == "lost" else candidate
        found_item = candidate if report.report_type == "lost" else report

        text_s, img_s, loc_s, date_s, overall_s = ai_engine.score_pair(
            lost_category=lost_item.category,
            lost_text_emb=lost_item.text_embedding,
            lost_img_emb=lost_item.image_embedding,
            lost_location=lost_item.location,
            lost_date=lost_item.incident_date,
            found_category=found_item.category,
            found_text_emb=found_item.text_embedding,
            found_img_emb=found_item.image_embedding,
            found_location=found_item.location,
            found_date=found_item.incident_date,
        )

        if overall_s < settings.MIN_MATCH_THRESHOLD:
            continue

        existing = (
            db.query(MatchRecord)
            .filter(
                MatchRecord.lost_item_id == lost_item.id,
                MatchRecord.found_item_id == found_item.id,
            )
            .first()
        )

        is_new = existing is None
        if existing:
            existing.text_score = text_s
            existing.image_score = img_s
            existing.location_score = loc_s
            existing.date_score = date_s
            existing.overall_score = overall_s
            match_rec = existing
        else:
            match_rec = MatchRecord(
                lost_item_id=lost_item.id,
                found_item_id=found_item.id,
                text_score=text_s,
                image_score=img_s,
                location_score=loc_s,
                date_score=date_s,
                overall_score=overall_s,
                status="suggested",
            )
            db.add(match_rec)

        if lost_item.status == "open":
            lost_item.status = "matched"
        if found_item.status == "open":
            found_item.status = "matched"

        if is_new:
            pct = int(round(overall_s * 100))
            db.add(
                Notification(
                    user_id=lost_item.user_id,
                    title=f"Potential Match Found ({pct}%)",
                    message=(
                        f"Your lost item '{lost_item.title}' matched with found report "
                        f"'{found_item.title}' at {found_item.location}."
                    ),
                    related_item_id=found_item.id,
                )
            )
            if found_item.user_id != lost_item.user_id:
                db.add(
                    Notification(
                        user_id=found_item.user_id,
                        title=f"Potential Owner Match ({pct}%)",
                        message=(
                            f"Found item '{found_item.title}' matched with lost report "
                            f"'{lost_item.title}'."
                        ),
                        related_item_id=lost_item.id,
                    )
                )

        created_or_updated.append(match_rec)

    db.commit()
    for m in created_or_updated:
        db.refresh(m)
    return created_or_updated
