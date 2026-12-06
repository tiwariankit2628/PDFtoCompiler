import os, tempfile
import pymupdf as fitz
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from apps.accounts.models import User
from apps.exams.models import Category
from apps.questions.extractor import PDFQuestionExtractor
from apps.questions.models import QuestionPaperUpload

import glob

PDFS = sorted(glob.glob("/tmp/arena-coding-uploads/*.pdf"))


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class FigTests(TestCase):
    def test_dump(self):
        out = []
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=os.path.join(root.name, "m"),
                                            PRIVATE_PRACTICE_ROOT=os.path.join(root.name, "p")))
        user = User.objects.create_user("fig-admin", email="f@example.test", role="ADMIN")
        for index, path in enumerate(PDFS):
            if "Udyam" in path:
                continue
            with open(path, "rb") as handle:
                data = handle.read()
            doc = fitz.open(stream=data, filetype="pdf")
            category, _ = Category.objects.get_or_create(slug=f"c{index}", defaults={"name": f"C{index}"})
            paper = QuestionPaperUpload.objects.create(
                title=os.path.basename(path)[:60], category=category, subject="Physics",
                target_type="jee_main",
                pdf_file=SimpleUploadedFile(f"p{index}.pdf", data, content_type="application/pdf"),
                private_pdf_file=SimpleUploadedFile(f"pp{index}.pdf", data, content_type="application/pdf"),
                uploaded_by=user, is_classroom_private=True, image_first=True, extraction_mode="local")
            PDFQuestionExtractor(paper).extract()
            counts = {}
            for q in paper.extracted_questions.order_by("question_number"):
                for region in q.source_regions or []:
                    page = doc[region["page"] - 1]
                    box = region["box"]
                    rect = fitz.Rect(box[0] * page.rect.width, box[1] * page.rect.height,
                                     box[2] * page.rect.width, box[3] * page.rect.height)
                    height = rect.height / page.rect.height
                    other = []
                    if height > 0.16 or other:
                        out.append(f"{os.path.basename(path)[:40]} Q{q.question_number} p{region['page']} "
                                   f"h={height:.2f} box={[round(v, 3) for v in box]} others={other}")
                counts[q.question_number] = 0
        open("/tmp/repro/boxes.txt", "w").write("\n".join(out) or "none")
