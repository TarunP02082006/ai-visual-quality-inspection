import logging
from celery import shared_task
from .models import Inspection
from .services import process_inspection

logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=1)
def process_batch_item_task(self, inspection_id):
    """
    Celery task that validates and runs inference on a single inspection item.
    Any failure is captured and recorded on the item itself so valid items in
    the same batch continue unimpeded.
    """
    try:
        inspection = Inspection.objects.get(pk=inspection_id)
        if inspection.status in ('completed', 'failed'):
            return {
                'id': inspection.id,
                'status': inspection.status,
                'predicted_class': inspection.predicted_class,
                'confidence': inspection.confidence,
                'failure_reason': inspection.failure_reason,
            }

        processed = process_inspection(inspection)
        return {
            'id': processed.id,
            'status': processed.status,
            'predicted_class': processed.predicted_class,
            'confidence': processed.confidence,
            'failure_reason': processed.failure_reason,
        }
    except Inspection.DoesNotExist:
        logger.error(f"Inspection {inspection_id} does not exist.")
        return {'id': inspection_id, 'status': 'failed', 'failure_reason': 'Record not found'}
    except Exception as exc:
        logger.exception(f"Unexpected error processing inspection {inspection_id}: {exc}")
        try:
            insp = Inspection.objects.get(pk=inspection_id)
            insp.status = 'failed'
            insp.failure_reason = f"Execution error: {str(exc)}"
            insp.save()
        except Exception:
            pass
        return {'id': inspection_id, 'status': 'failed', 'failure_reason': str(exc)}

