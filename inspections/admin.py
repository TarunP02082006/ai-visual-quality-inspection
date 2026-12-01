from django.contrib import admin
from .models import Product, InspectionBatch, Inspection, InspectionReview

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('product_id', 'product_name', 'description', 'created_at')
    search_fields = ('product_id', 'product_name')


@admin.register(InspectionBatch)
class InspectionBatchAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'total_count', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('id', 'user__username')


@admin.register(Inspection)
class InspectionAdmin(admin.ModelAdmin):
    list_display = ('id', 'product', 'original_filename', 'status', 'predicted_class', 'confidence', 'created_at')
    list_filter = ('status', 'predicted_class', 'product')
    search_fields = ('original_filename', 'user__username')
    readonly_fields = ('predicted_class', 'confidence', 'defect_probability', 'model_version', 'created_at')


@admin.register(InspectionReview)
class InspectionReviewAdmin(admin.ModelAdmin):
    list_display = ('id', 'inspection', 'reviewed_class', 'reviewer', 'reviewed_at')
    list_filter = ('reviewed_class', 'reviewed_at')
    search_fields = ('reviewer__username', 'comment')
