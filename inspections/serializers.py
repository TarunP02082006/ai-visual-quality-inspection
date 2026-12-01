from rest_framework import serializers
from .models import Product, InspectionBatch, Inspection, InspectionReview

class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = Product
        fields = ['product_id', 'product_name', 'description']


class InspectionReviewSerializer(serializers.ModelSerializer):
    reviewer_username = serializers.CharField(source='reviewer.username', read_only=True)

    class Meta:
        model = InspectionReview
        fields = ['id', 'reviewed_class', 'comment', 'reviewer_username', 'reviewed_at']
        read_only_fields = ['id', 'reviewer_username', 'reviewed_at']


class InspectionSerializer(serializers.ModelSerializer):
    product_id = serializers.CharField(source='product.product_id', read_only=True)
    product_name = serializers.CharField(source='product.product_name', read_only=True)
    user_username = serializers.CharField(source='user.username', read_only=True)
    review = InspectionReviewSerializer(read_only=True)
    confidence_display = serializers.CharField(source='confidence_percentage', read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = Inspection
        fields = [
            'id', 'batch', 'product_id', 'product_name', 'user_username',
            'original_filename', 'status', 'predicted_class', 'confidence',
            'confidence_display', 'defect_probability', 'model_version',
            'failure_reason', 'created_at', 'review', 'image_url'
        ]
        read_only_fields = fields

    def get_image_url(self, obj):
        if obj.image:
            request = self.context.get('request')
            if request:
                return request.build_absolute_uri(obj.image.url)
            return obj.image.url
        return None


class InspectionBatchStatusSerializer(serializers.ModelSerializer):
    inspections = InspectionSerializer(many=True, read_only=True)

    class Meta:
        model = InspectionBatch
        fields = ['id', 'total_count', 'created_at', 'inspections']

