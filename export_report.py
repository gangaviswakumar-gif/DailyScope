"""Read-only HTML export. Works with both historical and five-category jobs."""
import argparse
from recovery import atomic_text, execution_lock
import webbrowser
from html import escape
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from database.db import get_connection
from ranking import CATEGORIES

LEGACY_CATEGORIES=["International","National","Kerala","Local","Sports","Business","Technology","Science","Education","Culture & Entertainment"]
REPORT_TIMEZONE=ZoneInfo("Asia/Kolkata")


def safe_text(v):
    return escape(str(v if v is not None else ''),quote=True)


def make_html(job,reports,article_count):
    present={r['category'] for r in reports}
    order=(CATEGORIES if present.issubset(CATEGORIES) else LEGACY_CATEGORIES)
    categories=[c for c in order if c in present]+sorted(present-set(order))
    sections=[]; nav=[]
    for i,category in enumerate(categories):
        rows=[r for r in reports if r['category']==category]
        nav.append(f'<a href="#category-{i}">{safe_text(category)}</a>')
        cards=[]
        for r in rows:
            links=[]
            for source in r['sources_json'] or []:
                if not isinstance(source,dict):
                    continue
                url=source.get('url') or ''
                if not isinstance(url,str) or urlparse(url).scheme not in ('http','https') or not urlparse(url).netloc:
                    continue
                label=source.get('source') or 'Source'
                status=source.get('url_context')
                if status=='evidence_used': label+=' (URL evidence available)'
                elif status in ('not_retrieved','retrieved_no_note','not_requested'): label+=' (collected excerpt)'
                links.append(f'<a href="{safe_text(url)}" target="_blank" rel="noopener noreferrer">{safe_text(label)}</a>')
            fields=''.join(f'<h4>{label}</h4><p>{safe_text(r[key])}</p>' for label,key in [('Summary','summary'),('Background','background'),('Impact','impact')])
            cards.append(f'<article><div class="meta">Rank #{safe_text(r["rank"])} · Score {safe_text(r["ranking_score"])}/100 · Event {safe_text(r["event_id"])}</div><h3>{safe_text(r["title"])}</h3>{fields}<div class="sources"><strong>Sources:</strong> {" · ".join(links) or "No source links available"}</div></article>')
        sections.append(f'<section id="category-{i}"><h2>{safe_text(category)} <small>{len(rows)} stories</small></h2>{"".join(cards)}</section>')
    date=job['cutoff_at'].astimezone(REPORT_TIMEZONE).strftime('%d %B %Y, %I:%M %p')
    generated=job['completed_at'].astimezone(REPORT_TIMEZONE).strftime('%d %B %Y, %I:%M %p')
    start=job['window_start'].astimezone(REPORT_TIMEZONE).strftime('%d %B %Y, %I:%M %p') if job['window_start'] else 'All previously collected articles'
    unique=len({r['event_id'] for r in reports})
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>DailyScope | Report {job['id']}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f4f0;color:#202020;font:17px/1.65 Georgia,serif}}header{{text-align:center;background:white;padding:38px 20px;border-bottom:4px double #222}}h1{{font-size:clamp(42px,8vw,82px);line-height:1.1;letter-spacing:-3px;margin:0}}.edition,.meta,nav,small,.stats,.sources,footer{{font-family:Arial,sans-serif}}.edition,.meta,small{{font-size:13px;color:#666}}nav{{background:#181818;padding:15px;display:flex;flex-wrap:wrap;justify-content:center;gap:18px}}nav a{{color:white;text-decoration:none;font-size:13px}}main{{max-width:1000px;margin:auto;padding:24px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:12px;background:white;border:1px solid #ddd;padding:20px;text-align:center;font-size:13px}}.stats strong{{display:block;font-size:30px}}h2{{border-bottom:3px solid #222;margin-top:40px;padding-bottom:10px;font-size:28px}}article{{background:white;border:1px solid #ddd;padding:24px;margin:0 0 18px;border-radius:4px}}h3{{font-size:25px;line-height:1.3;margin:12px 0}}h4{{font:bold 12px Arial,sans-serif;letter-spacing:1px;text-transform:uppercase;margin:18px 0 4px}}p{{margin-top:4px;overflow-wrap:anywhere}}.sources{{border-top:1px solid #ddd;padding-top:12px;font-size:13px}}.sources a{{color:#205b92;overflow-wrap:anywhere}}footer{{background:#181818;color:white;text-align:center;padding:28px;font-size:13px}}@media print{{nav{{display:none}}article{{break-inside:avoid}}}}
</style></head><body><header><div class="edition">REPORT #{job['id']} · {safe_text(date)} IST</div><h1>DailyScope</h1><p><em>Beyond Headlines. Into Context.</em></p><div class="edition">Collection window: {safe_text(start)} → {safe_text(date)} IST</div></header><nav>{''.join(nav)}</nav><main><div class="stats"><div><strong>{article_count}</strong>Frozen articles</div><div><strong>{unique}</strong>Unique events</div><div><strong>{len(reports)}</strong>Reports</div><div><strong>{len(categories)}</strong>Populated categories</div></div>{''.join(sections)}</main><footer>Generated {safe_text(generated)} IST · Experimental AI-assisted news digest. Verify claims using original sources.</footer></body></html>'''


def export_report(job_id,open_browser=True):
    with get_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        job=conn.execute('SELECT * FROM public.report_jobs WHERE id=%s',(job_id,)).fetchone()
        if not job or job['status']!='completed':
            raise RuntimeError('Only completed jobs can be exported')
        reports=conn.execute('''SELECT r.category,r.event_id,r.title,r.summary,r.background,r.impact,r.sources_json,sn.rank,sn.ranking_score
            FROM public.reports r JOIN public.selected_news sn ON r.job_id=sn.job_id AND r.category=sn.category AND r.event_id=sn.event_id
            WHERE r.job_id=%s ORDER BY r.category,sn.rank''',(job_id,)).fetchall()
        counts=conn.execute('''SELECT (SELECT count(*) FROM public.selected_news WHERE job_id=%s) AS expected,
            (SELECT count(*) FROM public.reports WHERE job_id=%s) AS saved,
            (SELECT count(*) FROM public.report_job_articles WHERE job_id=%s) AS articles''',(job_id,job_id,job_id)).fetchone()
    if not reports or len(reports)!=counts['expected'] or len(reports)!=counts['saved']:
        raise RuntimeError('Incomplete report')
    out=Path('exports')/f'DailyScope_Report_{job_id}.html'
    out.parent.mkdir(exist_ok=True)
    # Avoid replacing a previously exported historical edition.
    if out.exists():
        stem=out.stem; n=2
        while out.exists():
            out=out.with_name(f'{stem}_export_{n}.html'); n+=1
    atomic_text(out,make_html(job,reports,counts['articles']))
    print(f'Exported {len(reports)} reports to {out.resolve()}')
    if open_browser:
        webbrowser.open(out.resolve().as_uri())
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('job_id',type=int)
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    with execution_lock():
        export_report(args.job_id,not args.no_browser)
