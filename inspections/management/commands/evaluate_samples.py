import csv
from pathlib import Path
from django.core.management.base import BaseCommand
from inspections.services import validate_image_bytes, execute_model_inference

class Command(BaseCommand):
    help = "Evaluates all 60 labeled samples using the application's exact validation and inference pipeline"

    def handle(self, *args, **options):
        samples_dir = Path("Samples")
        labels_file = samples_dir / "labels.csv"

        if not labels_file.exists():
            self.stderr.write(self.style.ERROR(f"Labels file not found: {labels_file}"))
            return

        self.stdout.write(self.style.NOTICE("Running evaluation on 60 labeled samples from Samples/labels.csv...\n"))

        records = []
        with open(labels_file, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                records.append(row)

        total_samples = len(records)
        self.stdout.write(f"Loaded {total_samples} sample records from labels.csv.")

        tp = 0
        fn = 0
        fp = 0
        tn = 0
        failed_items = []
        missing_items = []

        for row in records:
            img_rel = row['relative_path']
            actual_label = row['label'].strip()
            img_path = samples_dir / img_rel

            if not img_path.exists():
                missing_items.append((row['image_id'], str(img_path)))
                continue

            # Read and validate image content through the app's validation pipeline
            with open(img_path, 'rb') as f:
                data = f.read()

            is_valid, failure_reason = validate_image_bytes(data)
            if not is_valid:
                failed_items.append((row['image_id'], failure_reason))
                continue

            # Run model inference through the app's inference pipeline
            prediction_dict = execute_model_inference(img_path)
            predicted_label = prediction_dict['predicted_class']

            # Defective is the positive class
            if actual_label == 'Defective' and predicted_label == 'Defective':
                tp += 1
            elif actual_label == 'Defective' and predicted_label == 'Normal':
                fn += 1
            elif actual_label == 'Normal' and predicted_label == 'Defective':
                fp += 1
            elif actual_label == 'Normal' and predicted_label == 'Normal':
                tn += 1

        # Print 2x2 Confusion Matrix (Rows = Actual, Columns = Predicted; Order: Normal, Defective)
        self.stdout.write("\n=======================================================")
        self.stdout.write("             2x2 CONFUSION MATRIX")
        self.stdout.write("=======================================================")
        self.stdout.write("                Predicted Normal    Predicted Defective")
        self.stdout.write(f"Actual Normal         TN = {tn:<12} FP = {fp:<12}")
        self.stdout.write(f"Actual Defective      FN = {fn:<12} TP = {tp:<12}")
        self.stdout.write("-------------------------------------------------------")

        # Metrics computation
        denominator = tp + fn
        defect_recall = (tp / denominator) if denominator > 0 else 0.0

        self.stdout.write("\n=======================================================")
        self.stdout.write("                EVALUATION METRICS")
        self.stdout.write("=======================================================")
        self.stdout.write(f"Total Samples Evaluated: {total_samples}")
        self.stdout.write(f"True Positives  (TP)   : {tp}")
        self.stdout.write(f"False Negatives (FN)   : {fn}")
        self.stdout.write(f"False Positives (FP)   : {fp}")
        self.stdout.write(f"True Negatives  (TN)   : {tn}")
        self.stdout.write(f"Defect Recall (TP/(TP+FN)): {defect_recall * 100:.1f}%\n")

        # Report missing or failed predictions explicitly
        if missing_items:
            self.stdout.write(self.style.ERROR(f"Missing sample files ({len(missing_items)}):"))
            for img_id, p in missing_items:
                self.stdout.write(f"  - {img_id}: {p}")
        else:
            self.stdout.write("Missing Samples: None (0 missing)")

        if failed_items:
            self.stdout.write(self.style.ERROR(f"Failed pipeline validations ({len(failed_items)}):"))
            for img_id, reason in failed_items:
                self.stdout.write(f"  - {img_id}: {reason}")
        else:
            self.stdout.write("Failed Pipeline Validations: None (0 failed)")

        # Sanity Check
        self.stdout.write("\n=======================================================")
        self.stdout.write("                    SANITY CHECK")
        self.stdout.write("=======================================================")
        expected = (tp == 30 and fn == 0 and fp == 0 and tn == 30 and defect_recall == 1.0)
        if expected and len(failed_items) == 0 and len(missing_items) == 0:
            self.stdout.write(self.style.SUCCESS(
                "PASS: Output matches baseline (TP=30, FN=0, FP=0, TN=30, Recall=100.0%)."
            ))
        else:
            self.stdout.write(self.style.ERROR(
                f"FAIL: Output differs from expected benchmark! Check pipeline wiring."
            ))
        self.stdout.write("=======================================================\n")

