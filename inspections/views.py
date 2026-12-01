import uuid
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.core.paginator import Paginator
from django.db.models import Q
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status as http_status
from rest_framework.permissions import IsAuthenticated

from .models import Product, InspectionBatch, Inspection, InspectionReview
from .services import process_inspection
from .tasks import process_batch_item_task
from .permissions import (
    is_supervisor,
    is_engineer,
    is_administrator,
    supervisor_required,
    inspection_participant_required,
    upload_access_required,
    UploadPermission,
)
from .serializers import (
    InspectionSerializer,
    InspectionBatchStatusSerializer,
    InspectionReviewSerializer,
    ProductSerializer,
)

# -----------------------------------------------------------------------------
# Authentication Views
# -----------------------------------------------------------------------------

def login_view(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f"Welcome back, {user.username}!")
            next_url = request.GET.get('next')
            if next_url:
                return redirect(next_url)
            return redirect('home')
        else:
            messages.error(request, "Invalid username or password.")
    else:
        form = AuthenticationForm()

    return render(request, 'auth/login.html', {'form': form})


def logout_view(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect('login')


# -----------------------------------------------------------------------------
# HTML Template Views
# -----------------------------------------------------------------------------

@login_required
def dashboard_view(request):
    """
    Role-specific dashboard (home page after login):
    - Administrator: a link to manage products (Django admin) and the list of registered products.
    - Engineer: buttons to 'Upload single image' and 'Upload batch', plus a short list of THEIR OWN recent inspections with status.
    - Supervisor: a short list of recent inspections from ALL users, highlighting the ones not yet reviewed, with a link to the full history.
    """
    context = {}
    if is_administrator(request.user):
        context['role'] = 'Administrator'
        context['products'] = Product.objects.all().order_by('product_id')
    elif is_supervisor(request.user):
        context['role'] = 'Supervisor'
        context['recent_inspections'] = Inspection.objects.all().select_related('product', 'user', 'review').order_by('-created_at')[:10]
    else:
        context['role'] = 'Engineer'
        context['recent_inspections'] = Inspection.objects.filter(user=request.user).select_related('product', 'review').order_by('-created_at')[:8]

    return render(request, 'inspections/dashboard.html', context)


@login_required
@upload_access_required
def single_inspection_view(request):
    products = Product.objects.all()
    recent_inspection = None

    inspection_id = request.GET.get('result_id')
    if inspection_id:
        try:
            if is_supervisor(request.user):
                recent_inspection = Inspection.objects.get(pk=inspection_id)
            else:
                recent_inspection = Inspection.objects.get(pk=inspection_id, user=request.user)
        except Inspection.DoesNotExist:
            recent_inspection = None

    if request.method == 'POST':
        product_id = request.POST.get('product_id')
        uploaded_file = request.FILES.get('image')

        if not product_id or not uploaded_file:
            messages.error(request, "Please select a product and choose an image file.")
            return render(request, 'inspections/single.html', {'products': products, 'recent_inspection': recent_inspection})

        try:
            product = Product.objects.get(product_id=product_id)
        except Product.DoesNotExist:
            messages.error(request, "Selected product does not exist.")
            return render(request, 'inspections/single.html', {'products': products, 'recent_inspection': recent_inspection})

        # Create inspection record
        inspection = Inspection.objects.create(
            product=product,
            user=request.user,
            image=uploaded_file,
            original_filename=uploaded_file.name,
            status='queued'
        )

        # Synchronously validate and run inference for the single inspection view
        process_inspection(inspection)

        return redirect(f"{request.path}?result_id={inspection.pk}")

    # Operator dashboard metrics
    user_inspections = Inspection.objects.filter(user=request.user)
    stats = {
        'total': user_inspections.count(),
        'normal': user_inspections.filter(predicted_class='Normal').count(),
        'defective': user_inspections.filter(predicted_class='Defective').count(),
        'pending_review': user_inspections.filter(status='completed', review__isnull=True).count(),
    }
    recent_screenings = user_inspections.select_related('product', 'review').order_by('-created_at')[:5]

    return render(request, 'inspections/single.html', {
        'products': products,
        'recent_inspection': recent_inspection,
        'stats': stats,
        'recent_screenings': recent_screenings,
    })


@login_required
@upload_access_required
def batch_inspection_view(request):
    products = Product.objects.all()

    if request.method == 'POST':
        product_id = request.POST.get('product_id')
        files = request.FILES.getlist('images')

        if not product_id:
            messages.error(request, "Please select a product.")
            return render(request, 'inspections/batch.html', {'products': products})

        try:
            product = Product.objects.get(product_id=product_id)
        except Product.DoesNotExist:
            messages.error(request, "Selected product does not exist.")
            return render(request, 'inspections/batch.html', {'products': products})

        # Batch size validation: 1 to 10 files
        if len(files) < 1:
            messages.error(request, "A batch must contain at least 1 file.")
            return render(request, 'inspections/batch.html', {'products': products})

        if len(files) > 10:
            messages.error(request, "A batch cannot contain more than 10 files. You uploaded " + str(len(files)) + " files.")
            return render(request, 'inspections/batch.html', {'products': products})

        # Create batch record
        batch = InspectionBatch.objects.create(
            user=request.user,
            total_count=len(files)
        )

        # Create inspection items with status 'queued' and dispatch to Celery
        for f in files:
            inspection = Inspection.objects.create(
                batch=batch,
                product=product,
                user=request.user,
                image=f,
                original_filename=f.name,
                status='queued'
            )
            # Dispatch background worker task
            process_batch_item_task.delay(inspection.id)

        messages.success(request, f"Batch of {len(files)} files submitted successfully. Tracking progress...")
        return redirect('batch_progress', batch_id=batch.id)

    return render(request, 'inspections/batch.html', {'products': products})


@login_required
@inspection_participant_required
def batch_progress_view(request, batch_id):
    if is_supervisor(request.user):
        batch = get_object_or_404(InspectionBatch, id=batch_id)
    else:
        batch = get_object_or_404(InspectionBatch, id=batch_id, user=request.user)

    return render(request, 'inspections/batch_progress.html', {'batch': batch})


@login_required
@inspection_participant_required
def history_view(request):
    # Role scoping: Engineer sees ONLY their own, Supervisor sees all
    if is_supervisor(request.user):
        queryset = Inspection.objects.all().select_related('product', 'user', 'review')
    else:
        queryset = Inspection.objects.filter(user=request.user).select_related('product', 'user', 'review')

    # Filter: predicted_class
    pred_filter = request.GET.get('prediction', '').strip()
    if pred_filter in ('Normal', 'Defective'):
        queryset = queryset.filter(predicted_class=pred_filter)

    # Filter: review status
    review_filter = request.GET.get('review_status', '').strip()
    if review_filter == 'reviewed':
        queryset = queryset.filter(review__isnull=False)
    elif review_filter == 'not_reviewed':
        queryset = queryset.filter(review__isnull=True)

    paginator = Paginator(queryset, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'inspections/history.html', {
        'page_obj': page_obj,
        'selected_prediction': pred_filter,
        'selected_review_status': review_filter,
    })


@login_required
@inspection_participant_required
def inspection_detail_view(request, pk):
    # Scoped retrieval: Engineer cannot view other users' inspections
    if is_supervisor(request.user):
        inspection = get_object_or_404(Inspection.objects.select_related('product', 'user', 'review', 'review__reviewer'), pk=pk)
    else:
        inspection = get_object_or_404(Inspection.objects.select_related('product', 'user', 'review', 'review__reviewer'), pk=pk)
        if inspection.user != request.user:
            return HttpResponseForbidden("Access Denied: You cannot view inspections submitted by another user.")

    return render(request, 'inspections/detail.html', {
        'inspection': inspection,
    })


@login_required
@supervisor_required
def review_action_view(request, pk):
    """
    Submits a review (confirmation or correction).
    Strictly restricted to Supervisor role. Engineers calling this URL receive 403 Forbidden.
    """
    inspection = get_object_or_404(Inspection, pk=pk)

    if inspection.status != 'completed':
        messages.error(request, "Only completed inspections can be reviewed.")
        return redirect('inspection_detail', pk=pk)

    if request.method == 'POST':
        reviewed_class = request.POST.get('reviewed_class')
        comment = request.POST.get('comment', '').strip()

        if reviewed_class not in ('Normal', 'Defective'):
            messages.error(request, "Please select a valid review class (Normal or Defective).")
            return redirect('inspection_detail', pk=pk)

        # Create or update review
        review, created = InspectionReview.objects.update_or_create(
            inspection=inspection,
            defaults={
                'reviewer': request.user,
                'reviewed_class': reviewed_class,
                'comment': comment,
            }
        )

        action_word = "created" if created else "updated"
        messages.success(request, f"Inspection #{inspection.pk} review {action_word} successfully: {reviewed_class}.")
        return redirect('inspection_detail', pk=pk)

    return redirect('inspection_detail', pk=pk)


# -----------------------------------------------------------------------------
# REST API Endpoints
# -----------------------------------------------------------------------------

class SingleInspectionAPIView(APIView):
    permission_classes = [UploadPermission]

    def post(self, request):
        product_id = request.data.get('product_id')
        image = request.FILES.get('image')

        if not product_id or not image:
            return Response(
                {'error': 'product_id and image are required.'},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        try:
            product = Product.objects.get(product_id=product_id)
        except Product.DoesNotExist:
            return Response(
                {'error': f"Product '{product_id}' not found."},
                status=http_status.HTTP_404_NOT_FOUND
            )

        inspection = Inspection.objects.create(
            product=product,
            user=request.user,
            image=image,
            original_filename=image.name,
            status='queued'
        )

        process_inspection(inspection)

        serializer = InspectionSerializer(inspection, context={'request': request})
        return Response(serializer.data, status=http_status.HTTP_201_CREATED)


class BatchUploadAPIView(APIView):
    permission_classes = [UploadPermission]

    def post(self, request):
        product_id = request.data.get('product_id')
        files = request.FILES.getlist('images')

        if not product_id:
            return Response(
                {'error': 'product_id is required.'},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        try:
            product = Product.objects.get(product_id=product_id)
        except Product.DoesNotExist:
            return Response(
                {'error': f"Product '{product_id}' not found."},
                status=http_status.HTTP_404_NOT_FOUND
            )

        # Batch size validation (1 to 10 files)
        if len(files) < 1:
            return Response(
                {'error': 'A batch must contain at least 1 file.'},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        if len(files) > 10:
            return Response(
                {'error': f'A batch cannot contain more than 10 files. Received {len(files)}.'},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        batch = InspectionBatch.objects.create(
            user=request.user,
            total_count=len(files)
        )

        created_items = []
        for f in files:
            inspection = Inspection.objects.create(
                batch=batch,
                product=product,
                user=request.user,
                image=f,
                original_filename=f.name,
                status='queued'
            )
            process_batch_item_task.delay(inspection.id)
            created_items.append(inspection.id)

        return Response({
            'batch_id': str(batch.id),
            'total_count': len(files),
            'inspection_ids': created_items,
            'message': f"Batch created and {len(files)} items queued for inference."
        }, status=http_status.HTTP_201_CREATED)


class BatchStatusAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, batch_id):
        try:
            if is_supervisor(request.user):
                batch = InspectionBatch.objects.get(id=batch_id)
            else:
                batch = InspectionBatch.objects.get(id=batch_id, user=request.user)
        except InspectionBatch.DoesNotExist:
            return Response(
                {'error': 'Batch not found.'},
                status=http_status.HTTP_404_NOT_FOUND
            )

        serializer = InspectionBatchStatusSerializer(batch, context={'request': request})
        return Response(serializer.data, status=http_status.HTTP_200_OK)


class InspectionListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if is_supervisor(request.user):
            queryset = Inspection.objects.all().select_related('product', 'user', 'review')
        else:
            queryset = Inspection.objects.filter(user=request.user).select_related('product', 'user', 'review')

        pred = request.query_params.get('predicted_class')
        if pred in ('Normal', 'Defective'):
            queryset = queryset.filter(predicted_class=pred)

        reviewed = request.query_params.get('reviewed')
        if reviewed is not None:
            if reviewed.lower() in ('true', '1'):
                queryset = queryset.filter(review__isnull=False)
            elif reviewed.lower() in ('false', '0'):
                queryset = queryset.filter(review__isnull=True)

        serializer = InspectionSerializer(queryset, many=True, context={'request': request})
        return Response(serializer.data, status=http_status.HTTP_200_OK)


class InspectionDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            if is_supervisor(request.user):
                inspection = Inspection.objects.get(pk=pk)
            else:
                inspection = Inspection.objects.get(pk=pk, user=request.user)
        except Inspection.DoesNotExist:
            return Response(
                {'error': 'Inspection not found or access denied.'},
                status=http_status.HTTP_404_NOT_FOUND
            )

        serializer = InspectionSerializer(inspection, context={'request': request})
        return Response(serializer.data, status=http_status.HTTP_200_OK)


class InspectionReviewAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        """
        Submits supervisor review for an inspection.
        Returns 403 Forbidden if called by an Engineer or non-supervisor.
        """
        if not is_supervisor(request.user):
            return Response(
                {'error': 'Forbidden: Only Supervisors can submit reviews.'},
                status=http_status.HTTP_403_FORBIDDEN
            )

        try:
            inspection = Inspection.objects.get(pk=pk)
        except Inspection.DoesNotExist:
            return Response(
                {'error': 'Inspection not found.'},
                status=http_status.HTTP_404_NOT_FOUND
            )

        if inspection.status != 'completed':
            return Response(
                {'error': 'Only completed inspections can be reviewed.'},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        reviewed_class = request.data.get('reviewed_class')
        comment = request.data.get('comment', '').strip()

        if reviewed_class not in ('Normal', 'Defective'):
            return Response(
                {'error': "reviewed_class must be 'Normal' or 'Defective'."},
                status=http_status.HTTP_400_BAD_REQUEST
            )

        review, _ = InspectionReview.objects.update_or_create(
            inspection=inspection,
            defaults={
                'reviewer': request.user,
                'reviewed_class': reviewed_class,
                'comment': comment,
            }
        )

        serializer = InspectionReviewSerializer(review)
        return Response(serializer.data, status=http_status.HTTP_200_OK)
