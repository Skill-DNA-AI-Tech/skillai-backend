import io
import json
import os
import uuid
from datetime import datetime
from typing import Any, Dict

import requests
from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from academy_schemas import (
    AcademyAccessRequest, AcademyAnswerSubmission, AcademyContentCreate,
    AcademyContentReview, AcademyContentUpdate, AcademyCourseCreate, AcademyCourseSuggestion,
    AcademyCourseSuggestionRequest, AcademyEvaluation,
    AcademyProgressUpdate, validate_zip_bytes,
)
from auth_handler import get_current_admin, get_current_user
from config import settings
from database import (
    academy_access_requests_collection, academy_answers_collection,
    academy_assignments_collection, academy_courses_collection,
    academy_enrollments_collection, academy_evaluations_collection,
    academy_learning_points_collection, academy_modules_collection,
    academy_notes_collection, academy_questions_collection,
    academy_roadmaps_collection, academy_student_progress_collection,
    academy_submissions_collection, academy_topics_collection,
    academy_subtopics_collection, academy_activity_logs_collection,
)

router = APIRouter(prefix="/academy", tags=["Skill DNA Academy"])


def sid(user: dict) -> str:
    return str(user.get("id") or user.get("userId") or user.get("sub") or user.get("email"))


def clean(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k not in {"private_blob"}}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def oid(value: str):
    return ObjectId(value) if ObjectId.is_valid(value) else value


async def active_enrollment(course_id: str, user: dict) -> dict:
    enrollment = await academy_enrollments_collection.find_one({"course_id": course_id, "student_id": sid(user), "status": "ACTIVE"})
    if not enrollment:
        raise HTTPException(status_code=403, detail="An approved active enrollment is required for this course")
    return enrollment


async def course_or_404(course_id: str) -> dict:
    course = await academy_courses_collection.find_one({"_id": oid(course_id)})
    if not course:
        raise HTTPException(status_code=404, detail="Academy course not found")
    return course


@router.get("/courses")
async def list_courses(current_user: dict = Depends(get_current_user)):
    courses = await academy_courses_collection.find({"status": "PUBLISHED"}).sort("created_at", -1).to_list(100)
    student_id = sid(current_user)
    enrollments = await academy_enrollments_collection.find({"student_id": student_id}).to_list(100)
    requests = await academy_access_requests_collection.find({"student_id": student_id}).to_list(100)
    return {"courses": clean(courses), "enrollments": clean(enrollments), "requests": clean(requests)}


@router.get("/courses/{course_id}")
async def get_course(course_id: str, current_user: dict = Depends(get_current_user)):
    course = await course_or_404(course_id)
    enrollment = await academy_enrollments_collection.find_one({"course_id": course_id, "student_id": sid(current_user), "status": "ACTIVE"})
    if course.get("status") != "PUBLISHED" and not enrollment:
        raise HTTPException(status_code=404, detail="Published Academy course not found")
    result = {"course": clean(course), "enrollment": clean(enrollment)}
    if enrollment:
        result["roadmaps"] = clean(await academy_roadmaps_collection.find({"course_id": course_id, "status": "PUBLISHED"}).to_list(20))
        result["progress"] = clean(await academy_student_progress_collection.find({"course_id": course_id, "student_id": sid(current_user)}).to_list(500))
    return result


@router.post("/access-requests")
async def request_access(payload: AcademyAccessRequest, current_user: dict = Depends(get_current_user)):
    await course_or_404(payload.course_id)
    student_id = sid(current_user)
    existing = await academy_access_requests_collection.find_one({"course_id": payload.course_id, "student_id": student_id, "status": "PENDING"})
    if existing:
        return clean(existing)
    doc = {"course_id": payload.course_id, "student_id": student_id, "email": current_user.get("email"), "payment_reference": payload.payment_reference, "status": "PENDING", "created_at": datetime.utcnow(), "updated_at": datetime.utcnow()}
    result = await academy_access_requests_collection.insert_one(doc)
    doc["_id"] = result.inserted_id
    return clean(doc)


@router.get("/lessons/{lesson_id}")
async def get_lesson(lesson_id: str, current_user: dict = Depends(get_current_user)):
    lesson = await academy_learning_points_collection.find_one({"_id": oid(lesson_id), "status": "PUBLISHED"})
    if not lesson:
        raise HTTPException(status_code=404, detail="Published lesson not found")
    await active_enrollment(lesson["course_id"], current_user)
    return clean(lesson)


@router.put("/lessons/{lesson_id}/progress")
async def update_progress(lesson_id: str, payload: AcademyProgressUpdate, current_user: dict = Depends(get_current_user)):
    lesson = await academy_learning_points_collection.find_one({"_id": oid(lesson_id), "status": "PUBLISHED"})
    if not lesson:
        raise HTTPException(status_code=404, detail="Published lesson not found")
    await active_enrollment(lesson["course_id"], current_user)
    completed = bool(payload.content_completed and payload.knowledge_check_passed)
    now = datetime.utcnow()
    doc = {"student_id": sid(current_user), "course_id": lesson["course_id"], "learning_point_id": lesson_id, "content_completed": payload.content_completed, "knowledge_check_passed": payload.knowledge_check_passed, "completed": completed, "last_position": payload.last_position, "updated_at": now}
    await academy_student_progress_collection.update_one({"student_id": sid(current_user), "learning_point_id": lesson_id}, {"$set": doc, "$setOnInsert": {"created_at": now}}, upsert=True)
    await academy_activity_logs_collection.insert_one({"student_id": sid(current_user), "course_id": lesson["course_id"], "action": "PROGRESS_UPDATED", "learning_point_id": lesson_id, "completed": completed, "created_at": now})
    return clean(doc)


@router.post("/lessons/{lesson_id}/answers")
async def submit_answers(lesson_id: str, payload: AcademyAnswerSubmission, current_user: dict = Depends(get_current_user)):
    lesson = await academy_learning_points_collection.find_one({"_id": oid(lesson_id), "status": "PUBLISHED"})
    if not lesson:
        raise HTTPException(status_code=404, detail="Published lesson not found")
    await active_enrollment(lesson["course_id"], current_user)
    doc = {"student_id": sid(current_user), "course_id": lesson["course_id"], "learning_point_id": lesson_id, "answers": payload.answers, "status": "SUBMITTED", "created_at": datetime.utcnow()}
    result = await academy_answers_collection.insert_one(doc); doc["_id"] = result.inserted_id
    return {"answer_id": str(result.inserted_id), "status": "SUBMITTED"}


@router.get("/assignments")
async def my_assignments(current_user: dict = Depends(get_current_user)):
    """Return published assignments only for the student's active courses."""
    enrollments = await academy_enrollments_collection.find({"student_id": sid(current_user), "status": "ACTIVE"}).to_list(100)
    course_ids = [item.get("course_id") for item in enrollments if item.get("course_id")]
    if not course_ids:
        return []
    return clean(await academy_assignments_collection.find({"course_id": {"$in": course_ids}, "status": "PUBLISHED"}).sort("created_at", -1).to_list(200))


@router.post("/submissions")
async def submit_assignment(assignment_id: str, file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    assignment = await academy_assignments_collection.find_one({"_id": oid(assignment_id), "status": "PUBLISHED"})
    if not assignment:
        raise HTTPException(status_code=404, detail="Published assignment not found")
    await active_enrollment(assignment["course_id"], current_user)
    data = await file.read()
    try: validate_zip_bytes(data, file.filename or "")
    except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc))
    doc = {"assignment_id": assignment_id, "course_id": assignment["course_id"], "student_id": sid(current_user), "filename": file.filename, "size": len(data), "private_blob": data, "status": "SUBMITTED", "created_at": datetime.utcnow(), "updated_at": datetime.utcnow()}
    result = await academy_submissions_collection.insert_one(doc)
    return {"submission_id": str(result.inserted_id), "status": "SUBMITTED"}


@router.get("/submissions")
async def my_submissions(current_user: dict = Depends(get_current_user)):
    return clean(await academy_submissions_collection.find({"student_id": sid(current_user)}).sort("created_at", -1).to_list(100))


@router.get("/progress")
async def my_progress(current_user: dict = Depends(get_current_user)):
    return clean(await academy_student_progress_collection.find({"student_id": sid(current_user)}).sort("updated_at", -1).to_list(500))


# Admin governance endpoints
@router.get("/admin/dashboard")
async def academy_dashboard(current_admin: dict = Depends(get_current_admin)):
    return {"courses": await academy_courses_collection.count_documents({}), "published_courses": await academy_courses_collection.count_documents({"status": "PUBLISHED"}), "draft_courses": await academy_courses_collection.count_documents({"status": {"$in": ["DRAFT", "AI_GENERATED"]}}), "pending_access_requests": await academy_access_requests_collection.count_documents({"status": "PENDING"}), "active_students": await academy_enrollments_collection.count_documents({"status": "ACTIVE"}), "pending_submissions": await academy_submissions_collection.count_documents({"status": "SUBMITTED"})}


@router.post("/admin/courses")
async def create_course(payload: AcademyCourseCreate, current_admin: dict = Depends(get_current_admin)):
    now = datetime.utcnow(); doc = payload.model_dump(); doc.update({"status": "DRAFT", "created_by": current_admin.get("email") or sid(current_admin), "created_at": now, "updated_at": now, "video_status": "NOT_AVAILABLE"})
    result = await academy_courses_collection.insert_one(doc); doc["_id"] = result.inserted_id
    return clean(doc)


@router.post("/admin/courses/suggestions", response_model=AcademyCourseSuggestion)
async def suggest_course(payload: AcademyCourseSuggestionRequest, current_admin: dict = Depends(get_current_admin)):
    key = getattr(settings, "groq_api_key", None) or os.getenv("GROQ_API_KEY")
    if not key:
        raise HTTPException(status_code=503, detail="AI suggestions are unavailable: GROQ_API_KEY is not configured")
    prompt = (
        "Create one original, copyright-safe Academy course suggestion as JSON. "
        "Return only these keys: title, description, category, level, duration_days, "
        "daily_hours, objectives, prerequisites. The description must be at least 20 characters. "
        f"Topic: {payload.topic}. Category hint: {payload.category or 'choose the most accurate category'}. "
        f"Level: {payload.level}. Duration: {payload.duration_days} days. "
        f"Target audience: {payload.target_audience or 'learners at this level'}. "
        "Use practical, specific learning objectives and realistic prerequisites."
    )
    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": settings.groq_model,
                "messages": [
                    {"role": "system", "content": "Return only valid JSON matching the requested fields."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.4,
                "max_tokens": 2500,
                "response_format": {"type": "json_object"},
            },
            timeout=45,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        suggestion = AcademyCourseSuggestion.model_validate(json.loads(content))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI course suggestion failed validation: {exc}")
    return suggestion


@router.get("/admin/courses")
async def admin_courses(current_admin: dict = Depends(get_current_admin)):
    return clean(await academy_courses_collection.find({}).sort("updated_at", -1).to_list(200))


@router.patch("/admin/courses/{course_id}/status")
async def course_status(course_id: str, status_value: str, current_admin: dict = Depends(get_current_admin)):
    if status_value not in {"DRAFT", "PUBLISHED", "ARCHIVED"}: raise HTTPException(status_code=400, detail="Unsupported course status")
    result = await academy_courses_collection.update_one({"_id": oid(course_id)}, {"$set": {"status": status_value, "updated_at": datetime.utcnow()}})
    if not result.matched_count: raise HTTPException(status_code=404, detail="Course not found")
    return {"course_id": course_id, "status": status_value}


@router.post("/admin/content")
async def create_content(payload: AcademyContentCreate, current_admin: dict = Depends(get_current_admin)):
    await course_or_404(payload.course_id)
    now = datetime.utcnow(); doc = payload.model_dump(); doc.update({"status": "AI_GENERATED" if payload.status == "AI_GENERATED" else "DRAFT", "created_by": current_admin.get("email") or sid(current_admin), "updated_at": now, "created_at": now, "revision": 1, "video_status": "NOT_AVAILABLE"})
    result = await academy_learning_points_collection.insert_one(doc); doc["_id"] = result.inserted_id
    return clean(doc)


@router.put("/admin/content/{lesson_id}")
async def update_content(lesson_id: str, payload: AcademyContentUpdate, current_admin: dict = Depends(get_current_admin)):
    lesson = await academy_learning_points_collection.find_one({"_id": oid(lesson_id)})
    if not lesson:
        raise HTTPException(status_code=404, detail="Learning point not found")
    update = {key: value for key, value in payload.model_dump(exclude_unset=True).items() if value is not None}
    if not update:
        raise HTTPException(status_code=422, detail="Add note content or another field before saving")
    update.update({"updated_at": datetime.utcnow(), "updated_by": current_admin.get("email") or sid(current_admin)})
    result = await academy_learning_points_collection.update_one(
        {"_id": lesson["_id"]},
        {"$set": update, "$inc": {"revision": 1}},
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="Learning point not found")
    return clean(await academy_learning_points_collection.find_one({"_id": lesson["_id"]}))


@router.post("/admin/content/{lesson_id}/generate")
async def generate_content(lesson_id: str, current_admin: dict = Depends(get_current_admin)):
    lesson = await academy_learning_points_collection.find_one({"_id": oid(lesson_id)})
    if not lesson: raise HTTPException(status_code=404, detail="Learning point not found")
    key = getattr(settings, "groq_api_key", None) or os.getenv("GROQ_API_KEY")
    if not key: raise HTTPException(status_code=503, detail="AI generation is unavailable: GROQ_API_KEY is not configured")
    prompt = f"Create original, copyright-safe learning content as JSON for {lesson['title']}. Include notes with introduction, definition, purpose, explanation, syntax, steps, mistakes, corrections, best practices, interview relevance, summary and takeaways; examples with basic/intermediate/advanced and expected output; questions with type, statement, difficulty, marks, expected answer, explanation and evaluation criteria. Do not invent citations."
    try:
        response = requests.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json={"model": settings.groq_model, "messages": [{"role": "system", "content": "Return only valid JSON."}, {"role": "user", "content": prompt}], "temperature": 0.5, "max_tokens": 8000, "response_format": {"type": "json_object"}}, timeout=60)
        response.raise_for_status(); generated = response.json()["choices"][0]["message"]["content"]
        import json; generated = json.loads(generated)
        if not isinstance(generated.get("notes"), dict) or not isinstance(generated.get("examples"), list) or not isinstance(generated.get("questions"), list): raise ValueError("invalid structure")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI content generation failed validation: {exc}")
    await academy_learning_points_collection.update_one({"_id": lesson["_id"]}, {"$set": {"notes": generated["notes"], "examples": generated["examples"], "questions": generated["questions"], "status": "AI_GENERATED", "updated_at": datetime.utcnow()}, "$inc": {"revision": 1}})
    return clean(await academy_learning_points_collection.find_one({"_id": lesson["_id"]}))


@router.patch("/admin/content/{lesson_id}/review")
async def review_content(lesson_id: str, payload: AcademyContentReview, current_admin: dict = Depends(get_current_admin)):
    update = {"status": payload.status, "updated_at": datetime.utcnow(), "reviewed_by": current_admin.get("email") or sid(current_admin), "reviewer_notes": payload.reviewer_notes}
    result = await academy_learning_points_collection.update_one({"_id": oid(lesson_id)}, {"$set": update})
    if not result.matched_count: raise HTTPException(status_code=404, detail="Learning point not found")
    return clean(await academy_learning_points_collection.find_one({"_id": oid(lesson_id)}))


@router.get("/admin/access-requests")
async def access_requests(current_admin: dict = Depends(get_current_admin)):
    return clean(await academy_access_requests_collection.find({"status": "PENDING"}).sort("created_at", 1).to_list(200))


@router.patch("/admin/access-requests/{request_id}")
async def review_access(request_id: str, status_value: str, current_admin: dict = Depends(get_current_admin)):
    if status_value not in {"APPROVED", "REJECTED"}: raise HTTPException(status_code=400, detail="Status must be APPROVED or REJECTED")
    request = await academy_access_requests_collection.find_one({"_id": oid(request_id), "status": "PENDING"})
    if not request: raise HTTPException(status_code=404, detail="Pending access request not found")
    now = datetime.utcnow(); await academy_access_requests_collection.update_one({"_id": request["_id"]}, {"$set": {"status": status_value, "reviewed_by": current_admin.get("email"), "updated_at": now}})
    if status_value == "APPROVED": await academy_enrollments_collection.update_one({"course_id": request["course_id"], "student_id": request["student_id"]}, {"$set": {"status": "ACTIVE", "approved_at": now, "updated_at": now}, "$setOnInsert": {"course_id": request["course_id"], "student_id": request["student_id"], "created_at": now}}, upsert=True)
    return {"request_id": request_id, "status": status_value}


@router.get("/admin/submissions")
async def admin_submissions(current_admin: dict = Depends(get_current_admin)):
    return clean(await academy_submissions_collection.find({}).sort("created_at", -1).to_list(200))


@router.post("/admin/submissions/{submission_id}/evaluate")
async def evaluate_submission(submission_id: str, payload: AcademyEvaluation, current_admin: dict = Depends(get_current_admin)):
    submission = await academy_submissions_collection.find_one({"_id": oid(submission_id)})
    if not submission: raise HTTPException(status_code=404, detail="Submission not found")
    now = datetime.utcnow(); doc = {"submission_id": submission_id, "student_id": submission["student_id"], "course_id": submission["course_id"], "score": payload.score, "feedback": payload.feedback, "approved_answer": payload.approved_answer, "evaluator": current_admin.get("email"), "created_at": now}
    result = await academy_evaluations_collection.insert_one(doc)
    await academy_submissions_collection.update_one({"_id": submission["_id"]}, {"$set": {"status": "EVALUATED", "updated_at": now, "latest_evaluation_id": str(result.inserted_id)}})
    return clean(doc)
