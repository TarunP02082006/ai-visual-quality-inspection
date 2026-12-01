import os
from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'quality_inspection.settings')

app = Celery('quality_inspection')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

