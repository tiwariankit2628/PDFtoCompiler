"""Seed the published paper patterns NTA actually uses.

JEE Main Paper 1 was 90 questions until the 2024 cycle: 20 MCQs plus ten
numerical per subject, of which any five were attempted. The 2025 bulletin
removed that choice and the 2026 bulletin kept it: 75 questions, five numerical
per subject, every one of them counting, with the same -1 penalty in both
sections. The numerical answer is the integer nearest to the computed value.

Keep this data in a migration so a fresh install can publish a compliant paper
without anyone re-typing the pattern, and so the next bulletin is a new row
rather than a code change.
"""
from django.db import migrations

JEE_MAIN_2026 = {
    "name": "JEE Main 2026 — Paper 1 (75 questions)",
    "track": "jee",
    "expected_questions": 75,
    "duration_minutes": 180,
    "positive_marks": 4,
    "negative_marks": 1,
    "answer_format": "integer",
    "decimal_places": 0,
    "sections": [
        (1, "Physics — Section A", "Physics", "mcq_single", 1, 20),
        (2, "Physics — Section B", "Physics", "numerical", 21, 25),
        (3, "Chemistry — Section A", "Chemistry", "mcq_single", 26, 45),
        (4, "Chemistry — Section B", "Chemistry", "numerical", 46, 50),
        (5, "Mathematics — Section A", "Mathematics", "mcq_single", 51, 70),
        (6, "Mathematics — Section B", "Mathematics", "numerical", 71, 75),
    ],
}

NEET_2026 = {
    "name": "NEET (UG) 2026 — 180 questions",
    "track": "neet",
    "expected_questions": 180,
    "duration_minutes": 180,
    "positive_marks": 4,
    "negative_marks": 1,
    "answer_format": "integer",
    "decimal_places": 0,
    "sections": [
        (1, "Physics", "Physics", "mcq_single", 1, 45),
        (2, "Chemistry", "Chemistry", "mcq_single", 46, 90),
        (3, "Botany", "Botany", "mcq_single", 91, 135),
        (4, "Zoology", "Zoology", "mcq_single", 136, 180),
    ],
}


def seed(apps, schema_editor):
    ExamPattern = apps.get_model("exams", "ExamPattern")
    PatternSection = apps.get_model("exams", "PatternSection")
    for spec in (JEE_MAIN_2026, NEET_2026):
        sections = spec["sections"]
        payload = {key: value for key, value in spec.items() if key != "sections"}
        pattern, _ = ExamPattern.objects.update_or_create(name=payload.pop("name"), defaults=payload)
        pattern.sections.all().delete()
        PatternSection.objects.bulk_create([
            PatternSection(pattern=pattern, order=order, label=label, subject=subject,
                           question_type=question_type, from_number=start, to_number=end)
            for order, label, subject, question_type, start, end in sections
        ])


def unseed(apps, schema_editor):
    ExamPattern = apps.get_model("exams", "ExamPattern")
    ExamPattern.objects.filter(name__in=(JEE_MAIN_2026["name"], NEET_2026["name"])).delete()


class Migration(migrations.Migration):
    dependencies = [("exams", "0020_exam_patterns")]
    operations = [migrations.RunPython(seed, unseed)]
