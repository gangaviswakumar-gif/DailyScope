"""DailyScope local Flask reader and job queue. Run the pipeline separately."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from flask import Flask, jsonify, render_template, request, redirect, url_for

ROOT = Path(__file__).resolve().parent
STATE = ROOT / '.dailyscope_state'
IST = ZoneInfo('Asia/Kolkata')
CATEGORIES = ['Politics & Public Affairs', 'Business & Economy', 'Science & Technology',
              'Education & Career', 'Sports, Culture & Entertainment']


def connection():
    from database.db import get_connection
    return get_connection()


def local_json(name):
    try:
        return json.loads((STATE / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def iso(value):
    return value.isoformat() if value is not None else None


def from_epoch(value):
    try:
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def date_label(value):
    return value.astimezone(IST).strftime('%d %b %Y · %I:%M %p IST') if value else 'Not recorded'


def safe_sources(value):
    if isinstance(value, str):
        try: value = json.loads(value)
        except ValueError: return []
    result = []
    for s in value if isinstance(value, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get('url'), str): continue
        try:
            p = urlsplit(s['url'])
            if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password: continue
        except ValueError: continue
        result.append({'url': s['url'], 'name': str(s.get('source') or p.hostname),
                       'evidence': s.get('url_context') == 'evidence_used'})
    return result


def get_dashboard():
    with connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        latest = conn.execute("""SELECT id, cutoff_at, completed_at FROM public.report_jobs
            WHERE status='completed' ORDER BY cutoff_at DESC, id DESC LIMIT 1""").fetchone()
        counts = conn.execute("""SELECT count(*) AS total, max(fetched_at) AS latest_article,
            count(*) FILTER (WHERE fetched_at > COALESCE(%s::timestamptz, '-infinity'::timestamptz)) AS new_articles
            FROM public.articles""", (latest['cutoff_at'] if latest else None,)).fetchone()
        active = conn.execute("""SELECT id,status FROM public.report_jobs WHERE status IN ('queued','processing')
            OR (status='failed' AND cutoff_at > COALESCE(%s::timestamptz,'-infinity'::timestamptz))
            ORDER BY cutoff_at,id LIMIT 1""", (latest['cutoff_at'] if latest else None,)).fetchone()
        marker = local_json('pipeline_job.json')
        if not active and marker.get('job_id'):
            active = conn.execute('SELECT id,status FROM public.report_jobs WHERE id=%s', (marker['job_id'],)).fetchone()
    collection = local_json('last_collection.json')
    completed = from_epoch(collection.get('completed_at'))
    return {'last_report': {'id': latest['id'], 'completed_at': iso(latest['completed_at'])} if latest else None,
            'total_articles': counts['total'], 'new_articles': counts['new_articles'],
            'last_collection': completed, 'last_article': iso(counts['latest_article']),
            'collection_saved': collection.get('saved') if completed else None,
            'active_job': dict(active) if active else None}


def get_job(job_id):
    with connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        row = conn.execute("""SELECT j.id,j.status,j.cutoff_at,j.completed_at,
            (SELECT count(*) FROM public.report_job_articles WHERE job_id=j.id) AS articles,
            (SELECT count(*) FROM public.selected_news WHERE job_id=j.id) AS selected,
            (SELECT count(*) FROM public.reports WHERE job_id=j.id) AS generated
            FROM public.report_jobs j WHERE j.id=%s""", (job_id,)).fetchone()
    if not row: return None
    marker = local_json('pipeline_job.json')
    retry = local_json('pipeline_schedule.json').get('report_retry', {})
    stage = marker.get('stage') if marker.get('job_id') == job_id else None
    if row['status'] == 'completed': stage = 'completed'
    elif row['status'] == 'failed': stage = 'interrupted'
    return {'id': row['id'], 'status': row['status'], 'stage': stage or row['status'],
            'articles': row['articles'], 'selected': row['selected'], 'generated': row['generated'],
            'cutoff_at': iso(row['cutoff_at']), 'completed_at': iso(row['completed_at']),
            'stage_at': from_epoch(marker.get('updated_at')) if marker.get('job_id') == job_id else None,
            'retry_at': from_epoch(retry.get('after')) if retry.get('job_id') == job_id and stage == 'interrupted' else None}


def get_report(job_id):
    with connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        job = conn.execute('SELECT id,status,window_start,cutoff_at,completed_at FROM public.report_jobs WHERE id=%s', (job_id,)).fetchone()
        if not job or job['status'] != 'completed': return job, [] , 0
        rows = conn.execute('''SELECT r.category,r.event_id,r.title,r.summary,r.background,r.impact,r.sources_json,sn.rank,sn.ranking_score
            FROM public.reports r JOIN public.selected_news sn ON r.job_id=sn.job_id AND r.category=sn.category AND r.event_id=sn.event_id
            WHERE r.job_id=%s ORDER BY r.category,sn.rank''', (job_id,)).fetchall()
        count = conn.execute('SELECT count(*) AS n FROM public.report_job_articles WHERE job_id=%s', (job_id,)).fetchone()['n']
    groups = {}
    for row in rows:
        item = dict(row)
        item['sources'] = safe_sources(item.pop('sources_json'))
        groups.setdefault(item['category'], []).append(item)
    order = [c for c in CATEGORIES if c in groups] + sorted(set(groups)-set(CATEGORIES))
    return job, [(c, groups[c]) for c in order], count


def queue_report():
    from pipeline import enqueue_report
    return enqueue_report()


def create_app():
    app = Flask(__name__)
    # Local development only. Reject arbitrary Host headers and cross-origin writes.
    app.config.update(TRUSTED_HOSTS=['localhost', '127.0.0.1', '[::1]'], MAX_CONTENT_LENGTH=4096)
    app.jinja_env.filters['edition_date'] = date_label

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        if request.path.startswith('/api/'): response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/')
    def home(): return render_template('index.html')

    @app.get('/processing/<int:job_id>')
    def processing(job_id): return render_template('processing.html', job_id=job_id)

    @app.get('/report/<int:job_id>')
    def report(job_id):
        job, groups, count = get_report(job_id)
        if not job: return render_template('error.html', message='This edition does not exist.'), 404
        if job['status'] != 'completed': return redirect(url_for('processing', job_id=job_id))
        return render_template('report.html', job=job, groups=groups, article_count=count,
                               story_count=sum(len(rows) for _, rows in groups))

    @app.get('/latest')
    def latest():
        with connection() as conn:
            row = conn.execute("SELECT id FROM public.report_jobs WHERE status='completed' ORDER BY cutoff_at DESC,id DESC LIMIT 1").fetchone()
        if not row: return render_template('error.html', message='No completed edition yet.'), 404
        return redirect(url_for('report', job_id=row['id']))

    @app.get('/api/dashboard')
    def dashboard(): return jsonify(get_dashboard())

    @app.post('/api/reports')
    def generate():
        if not request.is_json or request.headers.get('X-DailyScope-Request') != 'queue':
            return jsonify(error='Invalid report request.'), 400
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error='Cross-origin request refused.'), 403
        try:
            job_id = queue_report()
        except RuntimeError as exc:
            if 'holds the local execution lock' in str(exc):
                return jsonify(error='The worker is busy collecting or generating. Try again after the current operation.', code='busy'), 409
            raise
        if job_id is None: return jsonify(error='No new articles since the last completed report.', code='no_articles'), 409
        return jsonify(job_id=job_id, processing_url=url_for('processing', job_id=job_id)), 202

    @app.get('/api/reports/<int:job_id>')
    def status(job_id):
        job = get_job(job_id)
        if not job: return jsonify(error='Report job not found.'), 404
        return jsonify({**job, 'report_url': url_for('report', job_id=job_id)})

    @app.errorhandler(500)
    def error(_):
        if request.path.startswith('/api/'): return jsonify(error='DailyScope could not reach its backend. Check the Flask terminal and database connection.'), 503
        return render_template('error.html', message='The edition is temporarily unavailable. Check the Flask terminal and database connection.'), 503

    return app


app = create_app()
if __name__ == '__main__':
    os.chdir(ROOT)
    app.run(host='127.0.0.1', port=5000, debug=False, use_reloader=False)
