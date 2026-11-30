from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.core import views as core_views

admin.site.site_header = f"{getattr(settings, 'PLATFORM_NAME', 'PARIKSHARA')} Administration"
admin.site.site_title = f"{getattr(settings, 'PLATFORM_NAME', 'PARIKSHARA')} Portal"
admin.site.index_title = "Commercial CBT Platform Management"

urlpatterns = [
    path("healthz/", core_views.HealthCheckView.as_view(), name="healthz"),
    path("admin/", admin.site.urls),
    path("founder/", include("apps.core.founder_urls", namespace="founder")),
    path("", include("apps.core.urls", namespace="core")),
    path("auth/", include("apps.accounts.urls", namespace="accounts")),
    path("exams/", include("apps.exams.urls", namespace="exams")),
    path("questions/", include("apps.questions.urls", namespace="questions")),
    path("payments/", include("apps.payments.urls", namespace="payments")),
    path("library/", include("apps.library.urls", namespace="library")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
