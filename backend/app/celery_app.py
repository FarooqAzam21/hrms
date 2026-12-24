from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery("peopleops_hrms", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    beat_schedule={
        "workforce-leave-accrual": {"task": "app.tasks.workforce.run_scheduled_accrual", "schedule": crontab(minute=15, hour=2)},
        "workforce-leave-carry-forward-and-expiry": {"task": "app.tasks.workforce.run_scheduled_carry_forward", "schedule": crontab(minute=30, hour=2)},
        "workforce-missing-checkout-reconciliation": {"task": "app.tasks.workforce.reconcile_missing_checkouts", "schedule": crontab(minute="*/15")},
    },
)
celery_app.autodiscover_tasks(["app.tasks"])
