

def test_python_curriculum_is_complete_and_subject_specific():
    from routes.admin_ops import DISCIPLINE_CATALOG, curriculum_for_active_subject

    topics = curriculum_for_active_subject(DISCIPLINE_CATALOG["tech"], "Python")
    assert len(topics) == 8
    assert topics[0][0] == "Python Foundations & Problem Solving"
    assert topics[-1][0] == "Advanced Python: Async, Performance & Production"
    assert all("Python" in topic[0] for topic in topics)
    assert not any("Java" in topic[0] or "SQL" in topic[0] for topic in topics)
