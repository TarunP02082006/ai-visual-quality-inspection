from django.urls import path
from . import views

urlpatterns = [
    # Web views
    path('', views.dashboard_view, name='home'),
    path('inspect/single/', views.single_inspection_view, name='single_inspection'),
    path('inspect/batch/', views.batch_inspection_view, name='batch_inspection'),
    path('inspect/batch/<uuid:batch_id>/', views.batch_progress_view, name='batch_progress'),
    path('history/', views.history_view, name='history'),
    path('inspections/<int:pk>/', views.inspection_detail_view, name='inspection_detail'),
    path('inspections/<int:pk>/review/', views.review_action_view, name='review_action'),

    # REST API endpoints
    path('api/inspections/single/', views.SingleInspectionAPIView.as_view(), name='api_single_inspection'),
    path('api/inspections/batch/', views.BatchUploadAPIView.as_view(), name='api_batch_upload'),
    path('api/batches/<uuid:batch_id>/status/', views.BatchStatusAPIView.as_view(), name='api_batch_status'),
    path('api/inspections/', views.InspectionListAPIView.as_view(), name='api_inspection_list'),
    path('api/inspections/<int:pk>/', views.InspectionDetailAPIView.as_view(), name='api_inspection_detail'),
    path('api/inspections/<int:pk>/review/', views.InspectionReviewAPIView.as_view(), name='api_inspection_review'),
]

