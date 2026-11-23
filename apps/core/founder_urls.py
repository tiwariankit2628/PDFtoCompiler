from django.urls import path
from . import founder_series, founder_views

app_name = "founder"

urlpatterns = [
    path("", founder_views.FounderOverviewView.as_view(), name="overview"),
    path("verify/", founder_views.FounderVerifyView.as_view(), name="verify"),
    path("lock/", founder_views.FounderLockView.as_view(), name="lock"),
    path("accounts/", founder_views.FounderAccountsView.as_view(), name="accounts"),
    path("accounts/<int:pk>/", founder_views.FounderAccountDetailView.as_view(), name="account_detail"),
    path("series/", founder_views.FounderSeriesView.as_view(), name="series"),
    path("series/create/", founder_series.FounderSeriesCreateView.as_view(), name="series_create"),
    path("series/<int:pk>/", founder_series.FounderSeriesDetailView.as_view(), name="series_detail"),
    path("series/<int:pk>/edit/", founder_series.FounderSeriesEditView.as_view(), name="series_edit"),
    path("series/<int:pk>/visibility/", founder_series.FounderSeriesVisibilityView.as_view(), name="series_visibility"),
    path("series/<int:series_pk>/tests/<int:pk>/upload/", founder_series.FounderSeriesUploadView.as_view(), name="series_upload"),
    path("series/<int:series_pk>/tests/<int:pk>/reorder/", founder_series.FounderSeriesReorderView.as_view(), name="series_reorder"),
    path("series/tests/<int:pk>/release-keys/", founder_series.FounderSeriesReleaseKeysView.as_view(), name="series_release_keys"),
    path("papers/<int:pk>/review/", founder_series.FounderPaperReviewView.as_view(), name="paper_review"),
    path("papers/<int:pk>/pdf/", founder_series.FounderPdfView.as_view(), name="paper_pdf"),
    path("papers/<int:pk>/questions/add/", founder_series.FounderQuestionAddView.as_view(), name="question_add"),
    path("papers/<int:pk>/figures/", founder_series.FounderFigurePoolView.as_view(), name="figure_pool"),
    path("questions/<int:pk>/edit/", founder_series.FounderQuestionEditView.as_view(), name="question_edit"),
    path("questions/<int:pk>/include/", founder_series.FounderQuestionIncludeView.as_view(), name="question_include"),
    path("questions/<int:pk>/figures/", founder_series.FounderFigureManageView.as_view(), name="figures"),
    path("questions/<int:pk>/source/<int:page_number>/", founder_series.FounderSourcePageView.as_view(), name="source_page"),
    path("questions/<int:pk>/image/", founder_series.FounderExtractedImageView.as_view(), name="extracted_image"),
    path("figures/<int:pk>/file/", founder_series.FounderFigureFileView.as_view(), name="figure_file"),
    path("payments/",  founder_views.FounderPaymentsView.as_view(), name="payments"),
    path("activity/", founder_views.FounderActivityView.as_view(), name="activity"),

    # Quick test creation (founder → student, no PDF workflow)
    path("quick/series/create/", founder_series.FounderQuickSeriesCreateView.as_view(), name="quick_series_create"),
    path("quick/series/<int:pk>/", founder_series.FounderQuickSeriesDetailView.as_view(), name="quick_series_detail"),
    path("quick/series/<int:series_pk>/test/<int:slot_pk>/setup/",
         founder_series.FounderQuickTestSetupView.as_view(), name="quick_test_setup"),
    path("quick/series/<int:series_pk>/test/<int:slot_pk>/questions/",
         founder_series.FounderQuickQuestionAddView.as_view(), name="quick_questions"),
    path("quick/series/<int:pk>/publish/",
         founder_series.FounderQuickPublishView.as_view(), name="quick_publish"),

    # PDF-based test creation flow (founder → student)
    path("pdf/upload/", founder_series.FounderPDFUploadView.as_view(), name="pdf_upload"),
    path("pdf/review/<int:paper_id>/", founder_series.FounderPDFReviewView.as_view(), name="pdf_review"),
    path("pdf/success/<int:exam_id>/", founder_series.FounderPDFSuccessView.as_view(), name="pdf_success"),

    # Admin-controlled test series (first free, rest paid)
    path("admin/series/", founder_series.AdminSeriesManagementView.as_view(), name="admin_series"),
    path("admin/series/create/", founder_series.AdminSeriesCreateView.as_view(), name="admin_series_create"),
    path("admin/series/<int:pk>/", founder_series.AdminSeriesDetailView.as_view(), name="admin_series_detail"),
    path("admin/series/<int:pk>/publish/", founder_series.AdminSeriesPublishView.as_view(), name="admin_series_publish"),
    path("admin/series/<int:series_pk>/slot/<int:slot_pk>/upload/",
         founder_series.AdminSlotPDFUploadView.as_view(), name="admin_slot_pdf_upload"),
    path("admin/series/<int:series_pk>/slot/<int:slot_pk>/review/<int:paper_id>/",
         founder_series.AdminSlotReviewView.as_view(), name="admin_slot_review"),
]
