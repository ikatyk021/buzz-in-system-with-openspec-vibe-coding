from django.urls import include, path

urlpatterns = [
    path("", include("core.urls")),
    path("", include("accounts.urls")),
    path("", include("teams.urls")),
    path("", include("questions.urls")),
    path("", include("activities.urls")),
    path("", include("results.urls")),
]
