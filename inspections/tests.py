import os
import io
from pathlib import Path
import numpy as np
from PIL import Image
from django.test import TestCase
from django.contrib.auth.models import User, Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from .models import Product, InspectionBatch, Inspection, InspectionReview
from .services import process_inspection, validate_image_bytes, INVALID_FRAMING_REASON
from .tasks import process_batch_item_task

class QualityInspectionTestCase(TestCase):
    def setUp(self):
        # Create user groups
        self.admin_group = Group.objects.create(name='Administrator')
        self.engineer_group = Group.objects.create(name='Engineer')
        self.supervisor_group = Group.objects.create(name='Supervisor')

        # Create test users
        self.admin_user = User.objects.create_user(
            username='test_admin', password='password123', is_staff=True, is_superuser=True
        )
        self.admin_user.groups.add(self.admin_group)

        self.engineer_user = User.objects.create_user(
            username='test_engineer', password='password123'
        )
        self.engineer_user.groups.add(self.engineer_group)

        self.supervisor_user = User.objects.create_user(
            username='test_supervisor', password='password123'
        )
        self.supervisor_user.groups.add(self.supervisor_group)

        # Create product P-PLATE01
        self.product = Product.objects.create(
            product_id='P-PLATE01',
            product_name='Demonstration metal plate',
            description='Synthetic centered plate with scratches or pits'
        )

        self.client = APIClient()

    def test_invalid_image_rejection(self):
        """
        1. Invalid image rejection: not_an_image.jpg, corrupt_image.png, and too_small.png
        from Validation/ each end as failed with a readable reason and no prediction.
        Also test the file size limit and batch size limits (0 files and 11 files rejected).
        """
        validation_dir = Path("Validation")

        # Test 1a: not_an_image.jpg
        not_img_path = validation_dir / "not_an_image.jpg"
        with open(not_img_path, 'rb') as f:
            not_img_file = SimpleUploadedFile("not_an_image.jpg", f.read(), content_type="image/jpeg")

        insp1 = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=not_img_file,
            original_filename="not_an_image.jpg",
            status="queued"
        )
        process_inspection(insp1)
        insp1.refresh_from_db()
        self.assertEqual(insp1.status, "failed")
        self.assertEqual(insp1.failure_reason, "File is not a valid image")
        self.assertIsNone(insp1.predicted_class)
        self.assertIsNone(insp1.confidence)

        # Test 1b: corrupt_image.png
        corrupt_path = validation_dir / "corrupt_image.png"
        with open(corrupt_path, 'rb') as f:
            corrupt_file = SimpleUploadedFile("corrupt_image.png", f.read(), content_type="image/png")

        insp2 = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=corrupt_file,
            original_filename="corrupt_image.png",
            status="queued"
        )
        process_inspection(insp2)
        insp2.refresh_from_db()
        self.assertEqual(insp2.status, "failed")
        self.assertEqual(insp2.failure_reason, "Image is corrupt or truncated")
        self.assertIsNone(insp2.predicted_class)

        # Test 1c: too_small.png
        small_path = validation_dir / "too_small.png"
        with open(small_path, 'rb') as f:
            small_file = SimpleUploadedFile("too_small.png", f.read(), content_type="image/png")

        insp3 = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=small_file,
            original_filename="too_small.png",
            status="queued"
        )
        process_inspection(insp3)
        insp3.refresh_from_db()
        self.assertEqual(insp3.status, "failed")
        self.assertEqual(insp3.failure_reason, "Image is smaller than 64x64 pixels")
        self.assertIsNone(insp3.predicted_class)

        # Test 1d: File size limit (> 5 MiB)
        large_bytes = b"0" * (5 * 1024 * 1024 + 1024)
        large_file = SimpleUploadedFile("large_file.png", large_bytes, content_type="image/png")
        insp4 = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=large_file,
            original_filename="large_file.png",
            status="queued"
        )
        process_inspection(insp4)
        insp4.refresh_from_db()
        self.assertEqual(insp4.status, "failed")
        self.assertEqual(insp4.failure_reason, "File exceeds 5 MiB")

        # Test 1e: Batch size limit: 0 files rejected (HTTP 400)
        self.client.force_authenticate(user=self.engineer_user)
        res_empty = self.client.post(
            reverse('api_batch_upload'),
            {'product_id': self.product.product_id, 'images': []},
            format='multipart'
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Test 1f: Batch size limit: 11 files rejected (HTTP 400)
        dummy_png = b"\x89PNG\r\n\x1a\n"
        eleven_files = [SimpleUploadedFile(f"dummy_{i}.png", dummy_png, content_type="image/png") for i in range(11)]
        res_oversized = self.client.post(
            reverse('api_batch_upload'),
            {'product_id': self.product.product_id, 'images': eleven_files},
            format='multipart'
        )
        self.assertEqual(res_oversized.status_code, status.HTTP_400_BAD_REQUEST)

    def test_supervisor_only_review(self):
        """
        2. Supervisor-only review: an Engineer is denied (403) via the API and the review URL,
        with nothing changed. A Supervisor succeeds.
        """
        # Create a completed inspection
        sample_path = Path("Samples/images/inspection_001.png")
        with open(sample_path, 'rb') as f:
            valid_file = SimpleUploadedFile("inspection_001.png", f.read(), content_type="image/png")

        inspection = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=valid_file,
            original_filename="inspection_001.png",
            status="queued"
        )
        process_inspection(inspection)
        inspection.refresh_from_db()
        self.assertEqual(inspection.status, "completed")
        orig_pred = inspection.predicted_class

        # Engineer attempts review via REST API -> Expect 403 Forbidden
        self.client.force_login(self.engineer_user)
        self.client.force_authenticate(user=self.engineer_user)
        api_url = reverse('api_inspection_review', kwargs={'pk': inspection.pk})
        res_api_eng = self.client.post(api_url, {'reviewed_class': 'Normal', 'comment': 'Engineer try'})
        self.assertEqual(res_api_eng.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(InspectionReview.objects.filter(inspection=inspection).exists())

        # Engineer attempts review via Web view URL -> Expect 403 Forbidden
        web_url = reverse('review_action', kwargs={'pk': inspection.pk})
        res_web_eng = self.client.post(web_url, {'reviewed_class': 'Normal', 'comment': 'Engineer try'})
        self.assertEqual(res_web_eng.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(InspectionReview.objects.filter(inspection=inspection).exists())

        # Original prediction remains untouched
        inspection.refresh_from_db()
        self.assertEqual(inspection.predicted_class, orig_pred)

        # Supervisor submits review via API -> Expect 200 OK
        self.client.force_login(self.supervisor_user)
        self.client.force_authenticate(user=self.supervisor_user)
        res_api_sup = self.client.post(api_url, {'reviewed_class': 'Normal', 'comment': 'Supervisor correction'})
        self.assertEqual(res_api_sup.status_code, status.HTTP_200_OK)
        self.assertTrue(InspectionReview.objects.filter(inspection=inspection).exists())

        review = InspectionReview.objects.get(inspection=inspection)
        self.assertEqual(review.reviewed_class, 'Normal')
        self.assertEqual(review.reviewer, self.supervisor_user)

    def test_result_persistence_and_immutability(self):
        """
        3. Result persistence: a completed inspection and its review are still correct after
        reloading from the database, and the original prediction stays unchanged after a review.
        """
        sample_path = Path("Samples/images/inspection_001.png")
        with open(sample_path, 'rb') as f:
            valid_file = SimpleUploadedFile("inspection_001.png", f.read(), content_type="image/png")

        inspection = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=valid_file,
            original_filename="inspection_001.png",
            status="queued"
        )
        process_inspection(inspection)
        inspection.refresh_from_db()

        # Check completed fields
        self.assertEqual(inspection.status, "completed")
        self.assertEqual(inspection.predicted_class, "Defective")
        self.assertEqual(inspection.confidence, 1.0)
        self.assertEqual(inspection.defect_probability, 1.0)
        self.assertEqual(inspection.model_version, "BIT-PLATE-CV-1.0")

        # Reload from DB completely
        reloaded = Inspection.objects.get(pk=inspection.pk)
        self.assertEqual(reloaded.predicted_class, "Defective")
        self.assertEqual(reloaded.confidence, 1.0)

        # Supervisor reviews and overrides class to 'Normal'
        review = InspectionReview.objects.create(
            inspection=reloaded,
            reviewer=self.supervisor_user,
            reviewed_class='Normal',
            comment='Corrected false alarm'
        )

        # Attempt to mutate original prediction on save
        reloaded.predicted_class = "Normal"
        reloaded.save()

        # Reload and verify immutability of original prediction
        after_save = Inspection.objects.get(pk=inspection.pk)
        self.assertEqual(after_save.predicted_class, "Defective")  # Immutability preserved!
        self.assertEqual(after_save.review.reviewed_class, "Normal")

    def test_mixed_batch_processing(self):
        """
        4. A mixed batch with valid and invalid files completes valid items
        while failing the invalid ones.
        """
        batch = InspectionBatch.objects.create(
            user=self.engineer_user,
            total_count=4
        )

        # Item 1: Valid sample image (inspection_001.png -> Defective)
        with open("Samples/images/inspection_001.png", 'rb') as f:
            f1 = SimpleUploadedFile("inspection_001.png", f.read(), content_type="image/png")
        insp1 = Inspection.objects.create(
            batch=batch, product=self.product, user=self.engineer_user,
            image=f1, original_filename="inspection_001.png", status="queued"
        )

        # Item 2: Invalid text file (not_an_image.jpg)
        with open("Validation/not_an_image.jpg", 'rb') as f:
            f2 = SimpleUploadedFile("not_an_image.jpg", f.read(), content_type="image/jpeg")
        insp2 = Inspection.objects.create(
            batch=batch, product=self.product, user=self.engineer_user,
            image=f2, original_filename="not_an_image.jpg", status="queued"
        )

        # Item 3: Valid sample image (inspection_002.jpg -> Normal)
        with open("Samples/images/inspection_002.jpg", 'rb') as f:
            f3 = SimpleUploadedFile("inspection_002.jpg", f.read(), content_type="image/jpeg")
        insp3 = Inspection.objects.create(
            batch=batch, product=self.product, user=self.engineer_user,
            image=f3, original_filename="inspection_002.jpg", status="queued"
        )

        # Item 4: Invalid undersized file (too_small.png)
        with open("Validation/too_small.png", 'rb') as f:
            f4 = SimpleUploadedFile("too_small.png", f.read(), content_type="image/png")
        insp4 = Inspection.objects.create(
            batch=batch, product=self.product, user=self.engineer_user,
            image=f4, original_filename="too_small.png", status="queued"
        )

        # Process each item via the task runner
        process_batch_item_task(insp1.id)
        process_batch_item_task(insp2.id)
        process_batch_item_task(insp3.id)
        process_batch_item_task(insp4.id)

        insp1.refresh_from_db()
        insp2.refresh_from_db()
        insp3.refresh_from_db()
        insp4.refresh_from_db()

        # Valid items complete
        self.assertEqual(insp1.status, "completed")
        self.assertEqual(insp1.predicted_class, "Defective")
        self.assertIsNotNone(insp1.confidence)

        self.assertEqual(insp3.status, "completed")
        self.assertEqual(insp3.predicted_class, "Normal")
        self.assertIsNotNone(insp3.confidence)

        # Invalid items fail gracefully with readable reasons
        self.assertEqual(insp2.status, "failed")
        self.assertEqual(insp2.failure_reason, "File is not a valid image")
        self.assertIsNone(insp2.predicted_class)

        self.assertEqual(insp4.status, "failed")
        self.assertEqual(insp4.failure_reason, "Image is smaller than 64x64 pixels")
        self.assertIsNone(insp4.predicted_class)

    def test_dashboard_administrator_content(self):
        """
        Dashboard for Administrator shows link to manage products (Django admin)
        and list of registered products.
        """
        self.client.force_login(self.admin_user)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.content.decode('utf-8')
        self.assertIn("Manage Products (Django Admin)", content)
        self.assertIn("/admin/inspections/product/", content)
        self.assertIn("P-PLATE01", content)
        self.assertIn("Demonstration metal plate", content)

    def test_dashboard_engineer_content(self):
        """
        Dashboard for Engineer shows 'Upload single image' and 'Upload batch' buttons,
        plus a short list of THEIR OWN recent inspections with status.
        """
        # Create inspection for engineer
        insp_eng = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            original_filename="engineer_only_part.png",
            status="completed",
            predicted_class="Normal",
            confidence=0.99
        )
        # Create inspection for another user (supervisor)
        insp_other = Inspection.objects.create(
            product=self.product,
            user=self.supervisor_user,
            original_filename="supervisor_other_part.png",
            status="completed",
            predicted_class="Defective",
            confidence=0.95
        )

        self.client.force_login(self.engineer_user)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.content.decode('utf-8')
        self.assertIn("Upload Single Image", content)
        self.assertIn("Upload Batch", content)
        # Engineer sees their own inspection
        self.assertIn("engineer_only_part.png", content)
        # Engineer DOES NOT see another user's inspection
        self.assertNotIn("supervisor_other_part.png", content)

    def test_dashboard_supervisor_content(self):
        """
        Dashboard for Supervisor shows recent inspections from ALL users,
        highlighting unreviewed items, with a link to full history.
        """
        insp1 = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            original_filename="unreviewed_defect.png",
            status="completed",
            predicted_class="Defective",
            confidence=0.98
        )
        insp2 = Inspection.objects.create(
            product=self.product,
            user=self.admin_user,
            original_filename="reviewed_normal.png",
            status="completed",
            predicted_class="Normal",
            confidence=0.99
        )
        InspectionReview.objects.create(
            inspection=insp2,
            reviewer=self.supervisor_user,
            reviewed_class="Normal",
            comment="Approved"
        )

        self.client.force_login(self.supervisor_user)
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.content.decode('utf-8')
        # Shows link to full history
        self.assertIn("View Full History", content)
        # Shows both users' inspections
        self.assertIn("unreviewed_defect.png", content)
        self.assertIn("reviewed_normal.png", content)
        # Highlights unreviewed item
        self.assertIn("Pending Review", content)

    def test_supervisor_upload_denied_403(self):
        """
        Confirm Supervisor receives HTTP 403 Forbidden on upload pages and APIs,
        and menu does not show Single Inspection or Batch Upload.
        """
        self.client.force_login(self.supervisor_user)
        self.client.force_authenticate(user=self.supervisor_user)

        # Supervisor menu checks
        res_home = self.client.get(reverse('home'))
        self.assertEqual(res_home.status_code, status.HTTP_200_OK)
        home_content = res_home.content.decode('utf-8')
        self.assertIn("Dashboard", home_content)
        self.assertIn("History", home_content)
        # Single Inspection and Batch Upload navigation links must not be present
        self.assertNotIn("Single Inspection", home_content)
        self.assertNotIn("Batch Upload", home_content)

        with open("Samples/images/inspection_001.png", "rb") as f:
            img_data = f.read()

        # 1. Single inspection web page GET and POST -> 403
        res_single_get = self.client.get(reverse('single_inspection'))
        self.assertEqual(res_single_get.status_code, status.HTTP_403_FORBIDDEN)

        upload_file = SimpleUploadedFile("plate.png", img_data, content_type="image/png")
        res_single_post = self.client.post(reverse('single_inspection'), {
            'product_id': self.product.product_id,
            'image': upload_file
        })
        self.assertEqual(res_single_post.status_code, status.HTTP_403_FORBIDDEN)

        # 2. Batch inspection web page GET and POST -> 403
        res_batch_get = self.client.get(reverse('batch_inspection'))
        self.assertEqual(res_batch_get.status_code, status.HTTP_403_FORBIDDEN)

        upload_file2 = SimpleUploadedFile("plate2.png", img_data, content_type="image/png")
        res_batch_post = self.client.post(reverse('batch_inspection'), {
            'product_id': self.product.product_id,
            'images': [upload_file2]
        })
        self.assertEqual(res_batch_post.status_code, status.HTTP_403_FORBIDDEN)

        # 3. Single inspection API POST -> 403
        upload_api_file = SimpleUploadedFile("plate_api.png", img_data, content_type="image/png")
        res_api_single = self.client.post(reverse('api_single_inspection'), {
            'product_id': self.product.product_id,
            'image': upload_api_file
        }, format='multipart')
        self.assertEqual(res_api_single.status_code, status.HTTP_403_FORBIDDEN)

        # 4. Batch inspection API POST -> 403
        upload_api_batch_file = SimpleUploadedFile("plate_batch_api.png", img_data, content_type="image/png")
        res_api_batch = self.client.post(reverse('api_batch_upload'), {
            'product_id': self.product.product_id,
            'images': [upload_api_batch_file]
        }, format='multipart')
        self.assertEqual(res_api_batch.status_code, status.HTTP_403_FORBIDDEN)

    def test_engineer_upload_allowed(self):
        """
        Confirm Engineer has access to upload pages and can successfully upload.
        Also confirm Engineer menu retains Dashboard, Single Inspection, Batch Upload, History.
        """
        self.client.force_login(self.engineer_user)
        self.client.force_authenticate(user=self.engineer_user)

        # Engineer menu checks
        res_home = self.client.get(reverse('home'))
        self.assertEqual(res_home.status_code, status.HTTP_200_OK)
        home_content = res_home.content.decode('utf-8')
        self.assertIn("Dashboard", home_content)
        self.assertIn("Single Inspection", home_content)
        self.assertIn("Batch Upload", home_content)
        self.assertIn("History", home_content)

        with open("Samples/images/inspection_001.png", "rb") as f:
            img_data = f.read()

        # 1. Single inspection web page GET and POST
        res_single_get = self.client.get(reverse('single_inspection'))
        self.assertEqual(res_single_get.status_code, status.HTTP_200_OK)

        upload_file = SimpleUploadedFile("eng_plate.png", img_data, content_type="image/png")
        res_single_post = self.client.post(reverse('single_inspection'), {
            'product_id': self.product.product_id,
            'image': upload_file
        })
        self.assertEqual(res_single_post.status_code, status.HTTP_302_FOUND)

        # 2. Batch inspection web page GET
        res_batch_get = self.client.get(reverse('batch_inspection'))
        self.assertEqual(res_batch_get.status_code, status.HTTP_200_OK)

        # 3. Single inspection API POST
        upload_api_file = SimpleUploadedFile("eng_api_plate.png", img_data, content_type="image/png")
        res_api_single = self.client.post(reverse('api_single_inspection'), {
            'product_id': self.product.product_id,
            'image': upload_api_file
        }, format='multipart')
        self.assertEqual(res_api_single.status_code, status.HTTP_201_CREATED)

    def test_brushed_steel_plate_accepted(self):
        """
        Item 3: The brushed steel plate photo on a black textured background
        (WhatsApp_Image_2026-11-03_at_3.52.51_AM.jpeg) is accepted under relaxed
        framing thresholds (45 <= border_mean <= 70 and border_std <= 15) and
        shows the Classification Verdict card with the model's actual output.
        """
        img_path = Path("media/inspections/2026/11/03/WhatsApp_Image_2026-11-03_at_3.52.51_AM.jpeg")
        if not img_path.exists():
            self.skipTest(f"Sample file {img_path} not found")

        with open(img_path, 'rb') as f:
            img_bytes = f.read()

        # 1. Validation check
        is_valid, reason = validate_image_bytes(img_bytes)
        self.assertTrue(is_valid)
        self.assertIsNone(reason)

        # 2. Process inspection check
        upload_file = SimpleUploadedFile("brushed_steel.jpeg", img_bytes, content_type="image/jpeg")
        inspection = Inspection.objects.create(
            product=self.product,
            user=self.engineer_user,
            image=upload_file,
            original_filename="brushed_steel.jpeg",
            status="queued"
        )
        process_inspection(inspection)
        inspection.refresh_from_db()

        self.assertEqual(inspection.status, "completed")
        self.assertIsNone(inspection.failure_reason)
        self.assertEqual(inspection.predicted_class, "Defective")
        self.assertEqual(inspection.confidence, 1.0)
        self.assertEqual(inspection.defect_probability, 1.0)
        self.assertEqual(inspection.model_version, "BIT-PLATE-CV-1.0")

        # 3. Web view check: displays Classification Verdict
        self.client.force_login(self.engineer_user)
        res = self.client.get(f"{reverse('single_inspection')}?result_id={inspection.pk}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        content = res.content.decode('utf-8')
        self.assertIn("Classification Verdict", content)
        self.assertIn("Defective", content)
        self.assertNotIn("Invalid Image", content)

    def test_non_metal_plate_and_synthetics_rejection(self):
        """
        Item 4: Coloured photos, synthetic test images (dark grey border with solid
        red, green, blue, skin-tone, pure white, and near-black centre squares),
        and out-of-framing photos remain rejected with the Invalid Image panel and
        no verdict card.
        """
        # 1. Check out-of-framing plate if present
        scratched_steel = Path("media/inspections/2026/11/03/Scratched_Brushed_Steel_Plate.png")
        if scratched_steel.exists():
            with open(scratched_steel, 'rb') as f:
                data = f.read()
            is_valid, reason = validate_image_bytes(data)
            self.assertFalse(is_valid)
            self.assertEqual(reason, INVALID_FRAMING_REASON)

        # 2. Synthetic test images: 256x256 with dark grey border (56) and centre squares
        def make_synthetic_file(color, name):
            arr = np.full((256, 256, 3), 56, dtype=np.uint8)
            arr[32:224, 32:224] = color
            im = Image.fromarray(arr)
            bio = io.BytesIO()
            im.save(bio, format='PNG')
            return SimpleUploadedFile(name, bio.getvalue(), content_type="image/png")

        synthetics = [
            ('red.png', (255, 0, 0)),
            ('green.png', (0, 255, 0)),
            ('blue.png', (0, 0, 255)),
            ('skin_tone.png', (220, 160, 130)),
            ('white.png', (255, 255, 255)),
            ('near_black.png', (10, 10, 10)),
        ]

        for filename, color in synthetics:
            upload_file = make_synthetic_file(color, filename)
            is_valid, reason = validate_image_bytes(upload_file.read())
            upload_file.seek(0)
            self.assertFalse(is_valid)
            self.assertEqual(reason, INVALID_FRAMING_REASON)

            inspection = Inspection.objects.create(
                product=self.product,
                user=self.engineer_user,
                image=upload_file,
                original_filename=filename,
                status="queued"
            )
            process_inspection(inspection)
            inspection.refresh_from_db()

            self.assertEqual(inspection.status, "failed")
            self.assertEqual(inspection.failure_reason, INVALID_FRAMING_REASON)
            self.assertIsNone(inspection.predicted_class)
            self.assertIsNone(inspection.confidence)
            self.assertIsNone(inspection.defect_probability)
            self.assertIsNone(inspection.model_version)

        # 3. Web view check: displays Invalid Image short panel and NOT Classification Verdict
        self.client.force_login(self.engineer_user)
        res = self.client.get(f"{reverse('single_inspection')}?result_id={inspection.pk}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        content = res.content.decode('utf-8')
        self.assertIn("Invalid Image", content)
        self.assertIn("This is not a silver/grey metal plate in the expected framing.", content)
        self.assertNotIn("Classification Verdict", content)
