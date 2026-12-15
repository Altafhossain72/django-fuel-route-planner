from django.urls import path
from routes import views

urlpatterns = [
    path('', views.index),
    path('api/routes/', views.route),
    path('api/docs/', views.swagger_ui),
    path('api/schema/', views.api_schema),
]
