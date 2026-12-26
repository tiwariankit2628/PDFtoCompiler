"""Answer-first landing pages for the searches students actually type.

"neet mock test", "jee main mock test" and "neet syllabus" are what a student
types before they know any brand name. A catalogue page cannot answer those; a
page that explains the pattern, the marking and what a good paper looks like can
— and it links to the series that sells it.

The copy stays inside what the product does: full-length papers, a real timer,
reviewed answer keys, one attempt per paper, the first test free. No invented
student counts, ranks or results.
"""
from __future__ import annotations

from django.views.generic import TemplateView

from apps.core.seo import breadcrumb_schema, faq_schema, item_list_schema
from apps.exams.series_public import live_series_cards

NEET_FAQ = [
    ("How many questions are in the NEET mock test?",
     "Every full-length paper has 180 questions — 45 Physics, 45 Chemistry and "
     "90 Biology — to be attempted in 180 minutes, the same shape as the NTA paper."),
    ("What is the marking scheme?",
     "Plus four marks for a correct answer and minus one for a wrong one. An "
     "unattempted question scores zero, which is why guessing randomly costs more "
     "than it returns."),
    ("Is the first NEET mock test really free?",
     "Yes. Every series opens with one free full-length paper: you answer it, you "
     "see your score and question-wise review, and only then decide whether to buy "
     "the rest of the series."),
    ("Can I attempt the same paper twice?",
     "No. Each paper allows one attempt, exactly like the real exam, so the score "
     "you see is the score you earned. You can review the paper and its solutions "
     "afterwards."),
    ("How is the paper different from a PDF downloaded from a coaching group?",
     "A PDF cannot time you, cannot stop at question 180, and usually has no "
     "verified answer key. Here the timer is server-side, the key is checked "
     "before the paper is published, and a wrong question is corrected, not hidden."),
]

JEE_FAQ = [
    ("How many questions are in the JEE Main mock test?",
     "The full-length paper follows the current NTA pattern: 75 questions — 25 "
     "Physics, 25 Chemistry and 25 Mathematics — in 180 minutes, with five "
     "numerical questions in each subject."),
    ("What is the marking scheme?",
     "Plus four for a correct answer, minus one for a wrong one. Numerical answers "
     "are whole numbers, and the app rejects a decimal value instead of silently "
     "rounding it."),
    ("Does the mock test match the 2025 pattern change?",
     "Yes. The pattern is stored as data, not hard-coded: the paper the app serves "
     "is the one published under the current bulletin, and an older pattern stays "
     "readable for students who bought it."),
    ("Is the first JEE Main mock test free?",
     "The first paper of every series is free, with the same timer, marking and "
     "review as the paid ones."),
    ("What do I get after submitting?",
     "Your score with the section-wise split, question-wise review with the "
     "reviewed key and solutions, and a comparison against other candidates who "
     "attempted the same paper."),
]

NEET_SERIES_FAQ = [
    ("What is included in a NEET test series?",
     "Every series is a set of full-length NEET papers on the NTA pattern with the "
     "timer, the reviewed answer key and worked solutions, plus the page-wise NCERT "
     "library on the NEET track. One payment covers the whole series — there is no "
     "per-test charge after that."),
    ("How much does a NEET test series cost?",
     "One payment per series, and the first paper is always free. The current price "
     "is printed on the series page itself, so it cannot go stale here."),
    ("Can I see a paper before paying?",
     "Yes. The first test of every series is free and complete: same timer, same "
     "marking, same review. Attempt it, read the explanations, then decide."),
    ("Is one test series enough for NEET?",
     "A series is practice, not a replacement for studying. What it does is force "
     "the revision: every paper after the first carries about 30% of its questions "
     "from earlier papers, so a chapter cannot be learned in July and forgotten by "
     "December."),
    ("Do I need to be online for the full three hours?",
     "Yes — the timer runs on the server, so the paper has to stay open in the "
     "browser. There is no download-and-attempt-later mode, which is deliberate: a "
     "pausable mock test is not a mock test."),
    ("Can I attempt a paper on my phone?",
     "Yes. The paper, the option palette and the review all work on a phone. A laptop "
     "is easier for long calculations, but the phone is the one you will have on the "
     "day you decide to practise."),
]


NEET_SYLLABUS_FAQ = [
    ("Which syllabus does the test series follow?",
     "The NTA NEET (UG) syllabus for the year printed on the series. A topic that "
     "NTA removes or adds becomes a change in the paper, not a surprise in the exam."),
    ("Is the syllabus the same for every paper in the series?",
     "No. Part tests carry the topics listed for that paper, and every paper after "
     "the first also carries 30% of its questions from the papers before it, so "
     "earlier chapters keep coming back."),
    ("Can I download the syllabus as a PDF?",
     "Yes — the same one-page-per-subject handout the series is built from is "
     "available on this page, free and without an account."),
    ("Where do I check the syllabus of a specific series?",
     "Each series page lists the papers it contains and carries its own syllabus "
     "PDF, so you can read it before paying for anything."),
]


class NeetMockTestView(TemplateView):
    template_name = "core/neet_mock_test.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["faq"] = NEET_FAQ
        context["series_cards"] = live_series_cards("neet")
        context["breadcrumb_json"] = breadcrumb_schema(
            [("Home", "/"), ("NEET mock test", "/neet-mock-test/")])
        context["faq_json"] = faq_schema(NEET_FAQ)
        return context


class JeeMockTestView(TemplateView):
    template_name = "core/jee_main_mock_test.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["faq"] = JEE_FAQ
        context["series_cards"] = live_series_cards("jee")
        context["breadcrumb_json"] = breadcrumb_schema(
            [("Home", "/"), ("JEE Main mock test", "/jee-main-mock-test/")])
        context["faq_json"] = faq_schema(JEE_FAQ)
        return context


class NeetSyllabusView(TemplateView):
    template_name = "core/neet_syllabus.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["faq"] = NEET_SYLLABUS_FAQ
        context["breadcrumb_json"] = breadcrumb_schema(
            [("Home", "/"), ("NEET syllabus", "/neet-syllabus/")])
        context["faq_json"] = faq_schema(NEET_SYLLABUS_FAQ)
        return context


class NeetTestSeriesView(TemplateView):
    """The commercial-intent page: "neet test series", not "what is NEET"."""

    template_name = "core/neet_test_series.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        cards = live_series_cards("neet")
        context["faq"] = NEET_SERIES_FAQ
        context["series_cards"] = cards
        context["item_list_json"] = item_list_schema(cards) if cards else ""
        context["breadcrumb_json"] = breadcrumb_schema(
            [("Home", "/"), ("NEET test series", "/neet-test-series/")])
        context["faq_json"] = faq_schema(NEET_SERIES_FAQ)
        return context
