from django.urls import path

from . import views

app_name = "library"

urlpatterns = [
    path("", views.LibraryIndexView.as_view(), name="index"),
    path("chapter/<int:pk>/", views.LibraryChapterView.as_view(), name="chapter"),
    path("page/<int:pk>/", views.LibraryPageView.as_view(), name="page"),
    path("page/<int:pk>/image/", views.LibraryPageImageView.as_view(), name="page_image"),
]
