import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from academy_schemas import AcademyContentCreate, validate_zip_bytes
from main import app

client = TestClient(app)


def test_academy_student_routes_require_authentication():
    assert client.get('/api/academy/courses').status_code == 401
    assert client.get('/api/academy/progress').status_code == 401


def test_academy_admin_routes_require_admin_authentication():
    assert client.get('/api/academy/admin/dashboard').status_code == 401
    assert client.post('/api/academy/admin/courses', json={}).status_code == 401


def test_academy_content_status_is_constrained():
    with pytest.raises(ValueError):
        AcademyContentCreate(
            course_id='course', module_title='Module', topic_title='Topic',
            title='Point', status='PUBLISHED_BY_STUDENT'
        )


def test_academy_zip_validation_rejects_traversal():
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('../unsafe.py', 'print(1)')
    with pytest.raises(ValueError, match='unsafe path'):
        validate_zip_bytes(output.getvalue(), 'submission.zip')


def test_academy_zip_validation_accepts_small_safe_archive():
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('README.md', 'submitter notes')
    validate_zip_bytes(output.getvalue(), 'submission.zip')
