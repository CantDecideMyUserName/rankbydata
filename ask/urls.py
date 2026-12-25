from django.urls import path

from . import views

app_name = "ask"
urlpatterns = [
    path("api/ai-key/", views.ai_key, name="ai_key"),
    path("api/ai-key/agree/", views.agree, name="agree"),
    path("api/s/<str:domain>/ask/", views.ask, name="ask"),
]
