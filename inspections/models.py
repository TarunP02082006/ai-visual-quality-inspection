import uuid
from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

class Product(models.Model):
    product_id = models.CharField(max_length=50, primary_key=True)
    product_name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.product_id} - {self.product_name}"


class InspectionBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='inspection_batches')
    created_at = models.DateTimeField(auto_now_add=True)
    total_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Batch {self.id} ({self.total_count} items)"


class Inspection(models.Model):
    STATUS_CHOICES = [
        ('queued', 'Queued'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    CLASS_CHOICES = [
        ('Normal', 'Normal'),
        ('Defective', 'Defective'),
    ]

    batch = models.ForeignKey(
        InspectionBatch,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='inspections'
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='inspections')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='inspections')
    image = models.ImageField(upload_to='inspections/%Y/%m/%d/', max_length=500, null=True, blank=True)
    original_filename = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='queued', db_index=True)

    # Immutable model output fields
    predicted_class = models.CharField(max_length=20, choices=CLASS_CHOICES, null=True, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    defect_probability = models.FloatField(null=True, blank=True)
    model_version = models.CharField(max_length=50, null=True, blank=True)

    # Failure tracking
    failure_reason = models.CharField(max_length=255, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Inspection #{self.pk} - {self.original_filename} ({self.status})"

    @property
    def is_reviewed(self):
        return hasattr(self, 'review') and self.review is not None

    @property
    def confidence_percentage(self):
        if self.confidence is not None:
            return f"{self.confidence * 100:.1f}%"
        return "N/A"

    def save(self, *args, **kwargs):
        # Enforce immutability of original prediction if previously completed
        if self.pk:
            orig = Inspection.objects.filter(pk=self.pk).values(
                'status', 'predicted_class', 'confidence', 'defect_probability', 'model_version'
            ).first()
            if orig and orig['status'] == 'completed':
                # If it was already completed, do not allow changing prediction fields
                self.predicted_class = orig['predicted_class']
                self.confidence = orig['confidence']
                self.defect_probability = orig['defect_probability']
                self.model_version = orig['model_version']
        super().save(*args, **kwargs)


class InspectionReview(models.Model):
    CLASS_CHOICES = [
        ('Normal', 'Normal'),
        ('Defective', 'Defective'),
    ]

    inspection = models.OneToOneField(Inspection, on_delete=models.CASCADE, related_name='review')
    reviewer = models.ForeignKey(User, on_delete=models.PROTECT, related_name='inspection_reviews')
    reviewed_class = models.CharField(max_length=20, choices=CLASS_CHOICES)
    comment = models.TextField(blank=True, default='')
    reviewed_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.inspection.status != 'completed':
            raise ValidationError("Only completed inspections can be reviewed.")

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Review #{self.pk} for Inspection #{self.inspection_id}: {self.reviewed_class}"
