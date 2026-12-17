from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

CONTENT_STATUSES = {"DRAFT", "AI_GENERATED", "UNDER_REVIEW", "APPROVED", "PUBLISHED", "ARCHIVED"}

class AcademyCourseCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=160)
    description: str = Field(..., min_length=20, max_length=4000)
    category: str = Field(..., min_length=2, max_length=80)
    level: str = Field("BEGINNER", pattern="^(BEGINNER|INTERMEDIATE|ADVANCED)$")
    duration_days: int = Field(30, ge=1, le=365)
    daily_hours: float = Field(1, ge=0.25, le=12)
    objectives: List[str] = Field(default_factory=list, max_length=20)
    prerequisites: List[str] = Field(default_factory=list, max_length=20)
    price: float = Field(0, ge=0)
    certificate_available: bool = False


class AcademyCourseSuggestionRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=160)
    category: Optional[str] = Field(None, max_length=80)
    level: str = Field("BEGINNER", pattern="^(BEGINNER|INTERMEDIATE|ADVANCED)$")
    duration_days: int = Field(30, ge=1, le=365)
    target_audience: Optional[str] = Field(None, max_length=160)


class AcademyCourseSuggestion(BaseModel):
    title: str = Field(..., min_length=3, max_length=160)
    description: str = Field(..., min_length=20, max_length=4000)
    category: str = Field(..., min_length=2, max_length=80)
    level: str = Field(..., pattern="^(BEGINNER|INTERMEDIATE|ADVANCED)$")
    duration_days: int = Field(..., ge=1, le=365)
    daily_hours: float = Field(..., ge=0.25, le=12)
    objectives: List[str] = Field(default_factory=list, max_length=20)
    prerequisites: List[str] = Field(default_factory=list, max_length=20)

class AcademyContentCreate(BaseModel):
    course_id: str = Field(..., min_length=1)
    module_title: str = Field(..., min_length=2, max_length=160)
    topic_title: str = Field(..., min_length=2, max_length=160)
    subtopic_title: Optional[str] = Field(None, max_length=160)
    title: str = Field(..., min_length=2, max_length=200)
    notes: Dict[str, Any] = Field(default_factory=dict)
    examples: List[Dict[str, Any]] = Field(default_factory=list, max_length=30)
    questions: List[Dict[str, Any]] = Field(default_factory=list, max_length=50)
    status: str = Field("DRAFT")

    @field_validator("status")
    @classmethod
    def valid_status(cls, value: str) -> str:
        if value not in CONTENT_STATUSES:
            raise ValueError("Unsupported content status")
        return value


class AcademyContentUpdate(BaseModel):
    module_title: Optional[str] = Field(None, min_length=2, max_length=160)
    topic_title: Optional[str] = Field(None, min_length=2, max_length=160)
    subtopic_title: Optional[str] = Field(None, max_length=160)
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    notes: Optional[Dict[str, Any]] = None
    examples: Optional[List[Dict[str, Any]]] = Field(None, max_length=30)
    questions: Optional[List[Dict[str, Any]]] = Field(None, max_length=50)
    status: Optional[str] = None

    @field_validator("status")
    @classmethod
    def valid_update_status(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in CONTENT_STATUSES:
            raise ValueError("Unsupported content status")
        return value


class AcademyContentReview(BaseModel):
    status: str
    reviewer_notes: Optional[str] = Field(None, max_length=2000)

    @field_validator("status")
    @classmethod
    def review_status(cls, value: str) -> str:
        if value not in {"DRAFT", "UNDER_REVIEW", "APPROVED", "PUBLISHED", "ARCHIVED"}:
            raise ValueError("Unsupported review status")
        return value

class AcademyEvaluation(BaseModel):
    score: float = Field(..., ge=0, le=100)
    feedback: str = Field(..., min_length=2, max_length=5000)
    approved_answer: Optional[str] = Field(None, max_length=10000)

class AcademyProgressUpdate(BaseModel):
    content_completed: bool = False
    knowledge_check_passed: bool = False
    last_position: Optional[str] = Field(None, max_length=200)

class AcademyAccessRequest(BaseModel):
    course_id: str = Field(..., min_length=1)
    payment_reference: Optional[str] = Field(None, max_length=200)

class AcademyAnswerSubmission(BaseModel):
    answers: Dict[str, Any] = Field(default_factory=dict)


def validate_zip_bytes(data: bytes, filename: str, max_bytes: int = 25 * 1024 * 1024) -> None:
    import io
    import zipfile
    if not filename.lower().endswith(".zip"):
        raise ValueError("Only .zip submissions are accepted")
    if len(data) > max_bytes:
        raise ValueError("ZIP submission exceeds the 25 MB limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total_uncompressed = 0
            for item in archive.infolist():
                name = item.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ValueError("ZIP contains an unsafe path")
                if item.is_dir():
                    continue
                total_uncompressed += item.file_size
                if item.file_size > max_bytes or total_uncompressed > 100 * 1024 * 1024:
                    raise ValueError("ZIP expands beyond the safe extraction limit")
    except zipfile.BadZipFile as exc:
        raise ValueError("The uploaded file is not a valid ZIP archive") from exc
