"""DailyScope single-worker orchestrator. Collection and reporting are independent.
Run from the project root. Website integration: call enqueue_report() only.
"""
import argparse
import json
import logging
import os
import time
from pathlib import Path

from database.db import get_connection
from database.report_jobs import create_report_job
from recovery import STATE_DIR, atomic_json, execution_lock, retry_db

ROOT = Path(__file__).resolve().parent
JOB_MARKER = STATE_DIR / 'pipeline_job.json'
SCHEDULE = STATE_DIR / 'pipeline_schedule.json'
LOG = logging.getLogger('DailyScope')


def read_state(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def job_status(job_id):
    def read():
        with get_connection() as conn:
            row = conn.execute('SELECT status FROM public.report_jobs WHERE id=%s', (job_id,)).fetchone()
        if not row:
            raise ValueError(f'Job {job_id} does not exist')
        return row['status']
    return retry_db(read)


def pending_job():
    """Include failed jobs so their frozen window is not silently abandoned."""
    def read():
        with get_connection() as conn:
            row = conn.execute('''SELECT id FROM public.report_jobs
                WHERE status IN ('queued','processing') OR
                  (status='failed' AND cutoff_at > COALESCE(
                    (SELECT max(cutoff_at) FROM public.report_jobs WHERE status='completed'),
                    '-infinity'::timestamptz))
                ORDER BY cutoff_at, id LIMIT 1''').fetchone()
        return row['id'] if row else None
    return retry_db(read)


def current_job():
    marker = read_state(JOB_MARKER, {})
    return marker.get('job_id') or pending_job()


def ensure_assigned():
    # Lazy import: the embedding model is not needed just to enqueue a job.
    def count():
        with get_connection() as conn:
            return conn.execute('SELECT count(*) AS n FROM public.articles WHERE event_id IS NULL').fetchone()['n']
    if retry_db(count):
        from collectors.news_collector import assign_missing_events_hybrid
        assign_missing_events_hybrid()


def _enqueue_locked():
    existing = current_job()
    if existing is not None:
        LOG.info('Using existing unfinished job %s', existing)
        return existing
    # The existing helper freezes membership in a DB transaction.
    # It returns None when there are no new articles.
    job_id = retry_db(create_report_job)
    if job_id is not None:
        record_stage(job_id, 'queued')
        LOG.info('Report job %s queued', job_id)
    return job_id


def enqueue_report():
    """Future website endpoint: queue only; return ID, do not call Gemini.
    If the local lock is busy, return a retryable busy response at the HTTP layer.
    """
    with execution_lock():
        return _enqueue_locked()


def run_collection():
    from collectors.news_collector import collect_news
    with execution_lock():
        return collect_news()


def cleanup_completed_checkpoints(job_id):
    """Only after DB completion and successful export. Never touch other jobs."""
    if job_status(job_id)!='completed':
        raise RuntimeError('Refusing cleanup for unfinished job')
    paths=[ROOT/f'ranking_job_{job_id}_checkpoint.json',ROOT/f'dedup_job_{job_id}_checkpoint.json',STATE_DIR/f'coherence_job_{job_id}.json']
    for prefix in ('report','evidence'):
        paths.extend(STATE_DIR.glob(f'{prefix}_{job_id}_*.json'))
    for path in paths:
        try: path.unlink(missing_ok=True)
        except OSError: LOG.warning('Could not clean completed checkpoint %s',path.name)


def record_stage(job_id, stage):
    """Last recorded stage for the website; not a process liveness signal."""
    atomic_json(JOB_MARKER, {'job_id': job_id, 'stage': stage, 'updated_at': time.time()})


def _run_report_locked(job_id):
    try:
        return _process_report_locked(job_id)
    except (Exception, KeyboardInterrupt):
        # Preserve the existing marker and frozen job for recovery. Do not
        # overwrite a different job's marker if the caller supplied a wrong ID.
        try:
            if read_state(JOB_MARKER, {}).get('job_id') == job_id:
                record_stage(job_id, 'interrupted')
        except Exception:
            LOG.exception('Could not record interrupted stage')
        raise


def _process_report_locked(job_id):
    from ranking import rank_events
    from selection import select_news
    from ai.report_generator import generate_reports
    from export_report import export_report

    existing = current_job()
    if existing is not None and existing != job_id:
        raise RuntimeError(f'Job {existing} must finish before job {job_id}')
    status = job_status(job_id)
    record_stage(job_id, 'starting')
    if status == 'queued':
        record_stage(job_id, 'matching')
        ensure_assigned()
        record_stage(job_id, 'ranking')
        LOG.info('Job %s: ranking', job_id)
        ranked = rank_events(job_id)
        record_stage(job_id, 'selection')
        LOG.info('Job %s: semantic deduplication and selection', job_id)
        select_news(job_id, ranked)
        status = job_status(job_id)
    if status in ('queued', 'failed', 'processing'):
        record_stage(job_id, 'writing')
        LOG.info('Job %s: report generation/resume', job_id)
        # Safe only under the single-worker/local-lock policy.
        generate_reports(job_id, resume_interrupted=(status == 'processing'))
    elif status != 'completed':
        raise RuntimeError(f'Unexpected job status: {status}')
    if job_status(job_id) != 'completed':
        raise RuntimeError(f'Job {job_id} is not completed; export refused')
    record_stage(job_id, 'exporting')
    out = ROOT / 'exports' / f'DailyScope_Report_{job_id}.html'
    if not out.is_file():
        out = export_report(job_id, open_browser=False)
    cleanup_completed_checkpoints(job_id)
    JOB_MARKER.unlink(missing_ok=True)
    LOG.info('Job %s complete: %s', job_id, out)
    return out


def generate_report(job_id=None):
    """Manual end-to-end report, no collection and no repeated completed generation."""
    with execution_lock():
        if job_id is None:
            job_id = _enqueue_locked()
        if job_id is None:
            LOG.info('No new articles since the last completed report.')
            return None
        return _run_report_locked(job_id)


def scheduler(interval_hours=1.0, poll_seconds=15):
    """Run collection when due and process explicitly requested report jobs.
    One active worker; no lock is held while sleeping. Delayed cycles do not burst.
    """
    if interval_hours <= 0 or poll_seconds <= 0:
        raise ValueError('Intervals must be positive')
    interval = interval_hours * 3600
    LOG.info('Scheduler started. Full collection interval: %s hours; report queue poll: %ss', interval_hours, poll_seconds)
    # A persisted last-attempt time avoids extra collection on restarts.
    while True:
        try:
            with execution_lock():
                state = read_state(SCHEDULE, {})
                now = time.time()
                job_id = current_job()
                report_retry = state.get('report_retry', {})
                if job_id is not None and (report_retry.get('job_id') != job_id or now >= report_retry.get('after', 0)):
                    # Persist backoff before starting so a restart will not spin on a failed API.
                    state['report_retry'] = {'job_id': job_id, 'after': now + 3600}
                    atomic_json(SCHEDULE, state)
                    try:
                        _run_report_locked(job_id)
                    except Exception:
                        LOG.exception('Report job %s interrupted/failed; retry in about an hour or resume manually', job_id)
                        state['report_retry']['after'] = time.time() + 3600
                    else:
                        state.pop('report_retry', None)
                    atomic_json(SCHEDULE, state)
                now = time.time()
                if now >= state.get('last_collection_attempt', 0) + interval:
                    from collectors.news_collector import collect_news, QuotaDeferred
                    state['last_collection_attempt'] = now
                    atomic_json(SCHEDULE, state)
                    try:
                        collect_news()
                    except QuotaDeferred as exc:
                        LOG.info('Collection deferred: %s', exc)
                    except Exception:
                        LOG.exception('Collection failed; checkpoint retained. Will retry at next interval.')
        except Exception:
            LOG.exception('Worker tick failed (possibly another local command running); will retry')
        time.sleep(poll_seconds)


def main():
    os.chdir(ROOT)  # existing ranking/export paths are relative to project root
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command')
    sched = sub.add_parser('scheduler', help='Scheduled collection + queued report worker')
    sched.add_argument('--interval-hours', type=float, default=1)
    sub.add_parser('collect', help='One manual collection cycle')
    sub.add_parser('enqueue', help='Freeze and queue a report job without generation')
    gen = sub.add_parser('generate', help='Create/resume a report and export it')
    gen.add_argument('--job-id', type=int)
    args = parser.parse_args()
    try:
        if args.command in (None, 'scheduler'):
            scheduler(getattr(args, 'interval_hours', 1))
        elif args.command == 'collect':
            run_collection()
        elif args.command == 'enqueue':
            job_id = enqueue_report()
            print(f'Job ID: {job_id}' if job_id is not None else 'No new articles.')
        elif args.command == 'generate':
            generate_report(args.job_id)
    except KeyboardInterrupt:
        LOG.info('Interrupted. Committed data and checkpoints remain available.')
        raise SystemExit(130)


if __name__ == '__main__':
    main()
