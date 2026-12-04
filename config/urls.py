from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.core import seo
from apps.core import views as core_views
from apps.exams import series_public

admin.site.site_header = f"{getattr(settings, 'PLATFORM_NAME', 'PARIKSHARA')} Administration"
admin.site.site_title = f"{getattr(settings, 'PLATFORM_NAME', 'PARIKSHARA')} Portal"
admin.site.index_title = "Commercial CBT Platform Management"

urlpatterns = [
    path("healthz/", core_views.HealthCheckView.as_view(), name="healthz"),
    # Search engines: what may be crawled, and where the pages are listed.
    path("robots.txt", seo.robots_txt, name="robots_txt"),
    path("sitemap.xml", seo.sitemap_xml, name="sitemap"),
    *([path(f"{settings.DJANGO_ADMIN_PATH}/", admin.site.urls)] if settings.ENABLE_DJANGO_ADMIN else []),
    path("founder/", include("apps.core.founder_urls", namespace="founder")),
    # Public, login-free series pages for sharing and search engines.
    path("test-series/", series_public.PublicSeriesCatalogView.as_view(), name="public_series"),
    path("test-series/<int:pk>/", series_public.PublicSeriesDetailView.as_view(),
         name="public_series_detail"),
    path("", include("apps.core.urls", namespace="core")),
    path("auth/", include("apps.accounts.urls", namespace="accounts")),
    path("exams/", include("apps.exams.urls", namespace="exams")),
    path("questions/", include("apps.questions.urls", namespace="questions")),
    path("payments/", include("apps.payments.urls", namespace="payments")),
    path("library/", include("apps.library.urls", namespace="library")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Branded, database-free error pages. Django's defaults are bare text; these say
# what happened without naming a file, a traceback or a database error.
handler400 = "apps.core.views.error_400"
handler403 = "apps.core.views.error_403"
handler404 = "apps.core.views.error_404"
handler500 = "apps.core.views.error_500"
