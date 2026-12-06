import logging
from motor.motor_asyncio import AsyncIOMotorClient
from config import settings, sanitize_mongodb_uri

logger = logging.getLogger(__name__)

import os

# Initialize MongoDB Async Client with sanitized URI and safe fallback
_raw_uri = sanitize_mongodb_uri(settings.mongodb_uri) if settings.mongodb_uri else ""
is_prod = (
    os.getenv("RENDER") is not None
    or os.getenv("ENVIRONMENT", "").lower() == "production"
    or getattr(settings, "environment", "").lower() == "production"
)

if not _raw_uri:
    if is_prod:
        logger.critical(
            "CRITICAL: No MongoDB URI configured in production environment! "
            "Please check MONGODB_URI, MONGO_URI, or ATLAS_URI in Render dashboard."
        )
        raise RuntimeError(
            "Production MongoDB configuration missing. "
            "Ensure MONGODB_URI (or MONGO_URI, ATLAS_URI) is set in your Render environment variables."
        )
    logger.warning("No MongoDB URI configured in local environment; falling back to mongodb://localhost:27017/test")
    _raw_uri = "mongodb://localhost:27017/test"

client = AsyncIOMotorClient(_raw_uri)

# Select Database
# Extract database name from URI if present, fallback to 'test' (single unified database)
try:
    default_db = client.get_default_database()
    db_name = default_db.name if default_db else 'test'
except Exception:
    db_name = 'test'

if not db_name or db_name == 'admin':
    db_name = 'test'

db = client[db_name]

# Collections
users_collection = db["users"]
admins_collection = db["admins"]
otp_logs_collection = db["otp_logs"]
login_logs_collection = db["login_logs"]
footers_collection = db["footers"]
page_settings_collection = db["page_settings"]
feedbacks_collection = db["feedbacks"]
companies_collection = db["companies"]
jobs_collection = db["jobs"]
certificates_collection = db["certificates"]
profiles_collection = db["profiles"]
question_bank_collection = db["questionbanks"]
question_sessions_collection = db["questioninterviewsessions"]
applications_collection = db["applications"]
career_twin_memories_collection = db["career_twin_memories"]
student_answers_collection = db["studentanswers"]
audit_logs_collection = db["audit_logs"]
certificate_templates_collection = db["certificate_templates"]
reports_collection = db["reports"]
assessments_collection = db["assessments"]
helpdesk_tickets_collection = db["helpdesk_tickets"]
student_notes_collection = db["student_notes"]
student_note_progress_collection = db["student_note_progress"]
student_note_versions_collection = db["student_note_versions"]
note_regeneration_requests_collection = db["note_regeneration_requests"]
career_change_requests_collection = db["career_change_requests"]
career_gap_analyses_collection = db["career_gap_analyses"]
topic_notes_collection = db["topic_notes"]
question_batches_collection = db["question_batches"]
question_attempts_collection = db["question_attempts"]
job_locks_collection = db["job_locks"]
content_requests_collection = db["contentrequests"]
pdf_watermark_settings_collection = db["pdf_watermark_settings"]
academy_courses_collection = db["academy_courses"]
academy_enrollments_collection = db["academy_enrollments"]
academy_access_requests_collection = db["academy_access_requests"]
academy_modules_collection = db["academy_modules"]
academy_topics_collection = db["academy_topics"]
academy_subtopics_collection = db["academy_subtopics"]
academy_learning_points_collection = db["academy_learning_points"]
academy_roadmaps_collection = db["academy_roadmaps"]
academy_notes_collection = db["academy_notes"]
academy_examples_collection = db["academy_examples"]
academy_questions_collection = db["academy_questions"]
academy_answers_collection = db["academy_answers"]
academy_assignments_collection = db["academy_assignments"]
academy_submissions_collection = db["academy_submissions"]
academy_evaluations_collection = db["academy_evaluations"]
academy_student_progress_collection = db["academy_student_progress"]
academy_content_revisions_collection = db["academy_content_revisions"]
academy_activity_logs_collection = db["academy_activity_logs"]


async def init_db():
    """
    Initialize database indexes:
    - Unique index on user and admin emails
    - TTL index on otp_logs (expires_at) for automatic garbage collection of expired OTPs
    - Unique index on helpdesk ticketId
    - Indexes on certificates for fast verification and versioning
    - Verify super admin account exists without deleting real users or existing admins
    """
    try:
        # User unique email index
        await users_collection.create_index("email", unique=True)
        # Admin unique email index
        await admins_collection.create_index("email", unique=True)
        # OTP logs TTL index (expires_at)
        await otp_logs_collection.create_index("expires_at", expireAfterSeconds=0)
        # Helpdesk ticketId index
        await helpdesk_tickets_collection.create_index("ticketId", unique=True)
        # Certificates lookup and versioning index
        await certificates_collection.create_index([("certificateId", 1), ("isCurrentVersion", -1)])
        # Topic notes lookup index
        await topic_notes_collection.create_index([("domain", 1), ("topic", 1), ("subtopic", 1)])
        # One canonical shared AI note per curriculum identity; sparse preserves existing admin notes.
        await topic_notes_collection.create_index("canonicalKey", unique=True, sparse=True)
        # A student may save/bookmark a canonical note once; progress is always separate from content.
        await student_notes_collection.create_index([("userId", 1), ("sharedNoteId", 1)], unique=True, partialFilterExpression={"sharedNoteId": {"$exists": True}})
        await student_note_progress_collection.create_index([("userId", 1), ("noteId", 1)], unique=True)
        await student_note_versions_collection.create_index([("userId", 1), ("topic", 1), ("version", -1)])
        await note_regeneration_requests_collection.create_index([("userId", 1), ("createdAt", -1)])
        await career_gap_analyses_collection.create_index([("userId", 1), ("createdAt", -1)])
        await question_batches_collection.create_index([("curriculumId", 1), ("batchNumber", -1)], unique=True)
        await question_attempts_collection.create_index([("userId", 1), ("batchId", 1), ("createdAt", -1)])
        await academy_courses_collection.create_index([("status", 1), ("created_at", -1)])
        await academy_enrollments_collection.create_index([("course_id", 1), ("student_id", 1), ("status", 1)], unique=True)
        await academy_access_requests_collection.create_index([("course_id", 1), ("student_id", 1), ("status", 1)])
        await academy_learning_points_collection.create_index([("course_id", 1), ("status", 1), ("module_title", 1), ("topic_title", 1)])
        await academy_roadmaps_collection.create_index([("course_id", 1), ("status", 1)])
        await academy_questions_collection.create_index([("learning_point_id", 1), ("status", 1)])
        await academy_assignments_collection.create_index([("course_id", 1), ("status", 1)])
        await academy_submissions_collection.create_index([("student_id", 1), ("course_id", 1), ("status", 1)])
        await academy_student_progress_collection.create_index([("student_id", 1), ("course_id", 1), ("learning_point_id", 1)], unique=True)
        await academy_content_revisions_collection.create_index([("entity_id", 1), ("created_at", -1)])
        await academy_activity_logs_collection.create_index([("student_id", 1), ("course_id", 1), ("created_at", -1)])
        logger.info("MongoDB indexes created successfully on unified database: %s", db_name)

        from auth_handler import get_password_hash
        from datetime import datetime
        super_email = (settings.super_admin_email or "").strip().lower()
        super_pass = (settings.super_admin_password or "").strip()
        if super_email and super_pass:
            hashed_pass = get_password_hash(super_pass)
            super_admin = await admins_collection.find_one({"email": super_email})
            if not super_admin:
                await admins_collection.insert_one({
                    "email": super_email,
                    "hashed_password": hashed_pass,
                    "role": "MAIN_ADMIN",
                    "created_at": datetime.utcnow()
                })
                logger.info(f"Seeded super admin account: {super_email}")
            else:
                # Preserve existing administrator password; only assign default MAIN_ADMIN role if missing
                if not super_admin.get("role"):
                    await admins_collection.update_one(
                        {"email": super_email},
                        {"$set": {"role": "MAIN_ADMIN"}}
                    )
                logger.info(f"Verified existing super admin account (credentials preserved): {super_email}")
    except Exception as e:
        logger.exception("MongoDB index initialization or super-admin seeding failed")
        if is_prod:
            raise RuntimeError("MongoDB initialization failed; refusing to start without verified indexes") from e
