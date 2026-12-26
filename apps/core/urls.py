from django.urls import path
from django.views.generic import TemplateView

from . import guides, views, views_management

app_name = "core"

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("about/", views.AboutView.as_view(), name="about"),
    path("contact/", views.ContactView.as_view(), name="contact"),

    # Public legal pages. Payment providers review these before enabling a live
    # account, so they must stay reachable without signing in.
    path("terms/", TemplateView.as_view(template_name="core/terms.html"),
         name="terms"),
    path("privacy/", TemplateView.as_view(template_name="core/privacy.html"),
         name="privacy"),
    path("refund-policy/", TemplateView.as_view(template_name="core/refund_policy.html"),
         name="refund_policy"),

    # Answer-first pages: the searches a student types before they know a brand.
    path("neet-test-series/", guides.NeetTestSeriesView.as_view(), name="neet_test_series"),
    path("neet-mock-test/", guides.NeetMockTestView.as_view(), name="neet_mock_test"),
    path("jee-main-mock-test/", guides.JeeMockTestView.as_view(), name="jee_mock_test"),
    path("neet-syllabus/", guides.NeetSyllabusView.as_view(), name="neet_syllabus"),

    # Role-based Dashboards
    path("dashboard/", views.DashboardRouterView.as_view(), name="dashboard_router"),
    path(
        "dashboard/super-admin/",
        views.SuperAdminDashboardView.as_view(),
        name="super_admin_dashboard",
    ),
    path(
        "dashboard/admin/",
        views.AdminDashboardView.as_view(),
        name="admin_dashboard",
    ),
    path(
        "dashboard/teacher/",
        views.TeacherDashboardView.as_view(),
        name="teacher_dashboard",
    ),
    path(
        "dashboard/student/",
        views.StudentDashboardView.as_view(),
        name="student_dashboard",
    ),

    # Super Admin Audit Logs
    path(
        "management/audit-logs/",
        views_management.AuditLogListView.as_view(),
        name="audit_log_list",
    ),
]
