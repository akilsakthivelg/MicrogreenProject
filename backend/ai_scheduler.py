"""Independent advisory-analysis schedule; never controls relays or grow lights."""

import logging

from apscheduler.schedulers.background import BackgroundScheduler


logger = logging.getLogger(__name__)
scheduler = BackgroundScheduler(timezone="UTC")


def _run_sensor_analysis(service):
    try:
        service.analyze_sensors()
        logger.info("scheduled_sensor_analysis_completed")
    except Exception as error:
        logger.warning("scheduled_sensor_analysis_failed error_type=%s", type(error).__name__)


def _run_image_analysis(service):
    try:
        service.analyze_fresh_image()
        logger.info("scheduled_image_analysis_completed")
    except Exception as error:
        logger.warning("scheduled_image_analysis_failed error_type=%s", type(error).__name__)


def start_ai_scheduler(service, settings):
    if not settings.get("enable_ai_scheduler") or service is None:
        return
    if scheduler.running:
        return
    scheduler.add_job(
        _run_sensor_analysis, "interval", hours=3, args=[service],
        id="ai_sensor_analysis", replace_existing=True, coalesce=True, max_instances=1,
    )
    scheduler.add_job(
        _run_image_analysis, "interval", hours=8, args=[service],
        id="ai_image_analysis", replace_existing=True, coalesce=True, max_instances=1,
    )
    scheduler.start()
    logger.info("advisory_ai_scheduler_started sensor_hours=3 image_hours=8")


def stop_ai_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=False)
