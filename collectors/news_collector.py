"""One manual GNews cycle, resumable from a durable local checkpoint."""
import hashlib
import json
import os
import requests
import time
from dotenv import load_dotenv
from database.db import get_connection, create_table, parse_date
from database.hybrid_matcher import assign_event_hybrid
from recovery import STATE_DIR, atomic_json, execution_lock, retry_db, url_identity

load_dotenv()
API_KEY = os.getenv('GNEWS_API_KEY')
BASE_URL = 'https://gnews.io/api/v4'
MAX_ARTICLES = 10
CHECKPOINT = STATE_DIR / 'collection.json'
QUOTA_FILE = STATE_DIR / 'gnews_quota.json'
COLLECTION_STATUS = STATE_DIR / 'last_collection.json'
REQUEST_BUDGET = 96
WINDOW_SECONDS = 24 * 3600


class QuotaDeferred(RuntimeError):
    pass


def quota_state(now=None):
    now = time.time() if now is None else now
    state = json.loads(QUOTA_FILE.read_text(encoding='utf-8')) if QUOTA_FILE.exists() else {'attempts': [], 'blocked_until': 0}
    state['attempts'] = [t for t in state['attempts'] if t > now - WINDOW_SECONDS]
    return state


def check_quota(required=1):
    state = quota_state()
    if time.time() < state.get('blocked_until', 0):
        raise QuotaDeferred('GNews returned HTTP 429; collection paused for 24 hours from that response.')
    if len(state['attempts']) + required > REQUEST_BUDGET:
        raise QuotaDeferred(f'Local rolling 24h GNews budget: {len(state["attempts"])}/{REQUEST_BUDGET}. Need {required} more request(s).')
    return state


def reserve_request():
    state = check_quota()
    state['attempts'].append(time.time())
    atomic_json(QUOTA_FILE, state)


def block_quota():
    state = quota_state()
    state['blocked_until'] = time.time() + WINDOW_SECONDS
    atomic_json(QUOTA_FILE, state)



def headlines(category, country=None):
    params = {'category':category}
    if country:
        params['country'] = country
    return {'endpoint':'top-headlines','params':params}


def search(q, country=None):
    params = {'q':q}
    if country:
        params['country'] = country
    return {'endpoint':'search','params':params}


CATEGORIES = {
    'International':headlines('world'),
    'National':headlines('nation','in'),
    'Kerala':search('Kerala OR Keralam','in'),
    'Local':search('Thrissur OR Irinjalakuda OR Kochi OR Kozhikode OR Kannur OR Palakkad OR Kollam OR Kottayam OR Kasaragod OR Alappuzha OR Thiruvananthapuram OR Karunagappally OR Amritapuri','in'),
    'Business':headlines('business','in'),
    'Global Business':headlines('business'),
    'Technology':headlines('technology'),
    'Science':headlines('science'),
    'Health & Medicine':headlines('health'),
    'Climate & Environment':search('"climate change" OR "renewable energy" OR biodiversity OR pollution OR conservation OR "extreme weather"'),
    'Education':search('university OR education OR examination OR scholarship OR internship OR apprenticeship OR "campus placement"','in'),
    'Global Education':search('"higher education" OR "research funding" OR scholarship OR fellowship OR "university research" OR "job market"'),
    'Sports':headlines('sports','in'),
    'Global Sports':headlines('sports'),
    'Culture & Entertainment':search('(India OR Kerala) AND (culture OR festival OR cinema OR art OR heritage OR literature)','in'),
    'Global Culture':headlines('entertainment'),
}


def fetch_news(category, config):
    if not API_KEY:
        raise ValueError('GNEWS_API_KEY is missing in .env')
    reserve_request()
    response = requests.get(f"{BASE_URL}/{config['endpoint']}",
        params={**config['params'],'lang':'en','max':MAX_ARTICLES},
        headers={'X-Api-Key':API_KEY},timeout=30)
    if response.status_code == 429:
        block_quota()
        raise QuotaDeferred('GNews returned HTTP 429. Check account quota; collection checkpoint preserved.')
    response.raise_for_status()
    articles = response.json().get('articles')
    if not isinstance(articles,list) or any(not isinstance(a,dict) for a in articles):
        raise ValueError(f'Invalid GNews response for {category}')
    print(f'{category}: {len(articles)} articles fetched',flush=True)
    return articles


def assign_missing_events_hybrid():
    def load():
        with get_connection() as conn:
            return conn.execute('''SELECT id FROM public.articles WHERE event_id IS NULL
                ORDER BY fetched_at ASC NULLS LAST,id ASC''').fetchall()
    pending=retry_db(load)
    print(f'Unassigned articles to process: {len(pending)}',flush=True)
    for row in pending:
        event_id=retry_db(lambda:assign_event_hybrid(row['id']))
        if event_id is None:
            raise RuntimeError(f"Hybrid assignment failed for {row['id']}")
    return len(pending)


def save_articles(articles, category):
    """Commit the whole fetched category before any embedding work."""
    saved=skipped=0
    with get_connection() as conn:
        for article in articles:
            source=article.get('source') or {}
            title,url=article.get('title'),article.get('url')
            if not title or not url_identity(url):
                skipped+=1; continue
            from urllib.parse import urldefrag, urlsplit, urlunsplit
            parts=urlsplit(urldefrag(url.strip())[0])
            url=urlunsplit((parts.scheme,parts.netloc,parts.path,parts.query,""))
            alternate=('https://' + url[7:]) if url.startswith('http://') else ('http://' + url[8:])
            # Keep original source URL; skip equivalent protocol variants.
            if conn.execute('SELECT 1 FROM public.articles WHERE url=ANY(%s) LIMIT 1',([url,alternate],)).fetchone():
                skipped+=1; continue
            row=conn.execute('''INSERT INTO public.articles
                (title,description,source,url,published_at,category,fetched_at)
                VALUES (%s,%s,%s,%s,%s,%s,clock_timestamp())
                ON CONFLICT (url) DO NOTHING RETURNING id''',
                (title,article.get('description'),source.get('name'),url,
                 parse_date(article.get('publishedAt')),category)).fetchone()
            if row is None: skipped+=1
            else: saved+=1
    return saved,skipped


def load_cycle():
    signature=hashlib.sha256(json.dumps({'queries':list(CATEGORIES.items()),
        'max':MAX_ARTICLES,'base':BASE_URL,'lang':'en'},sort_keys=True).encode()).hexdigest()
    if CHECKPOINT.exists():
        cycle=json.loads(CHECKPOINT.read_text(encoding='utf-8'))
        if cycle.get('signature')!=signature:
            raise RuntimeError('Collection configuration changed during an unfinished cycle. Restore the previous configuration before resuming.')
        print('Resuming unfinished collection cycle.',flush=True)
        return cycle
    cycle={'signature':signature,'requests_attempted':0,'categories':{}}
    atomic_json(CHECKPOINT,cycle)
    return cycle


def collect_news():
    if not API_KEY:
        raise ValueError('GNEWS_API_KEY is missing in .env')
    retry_db(create_table)
    cycle=load_cycle()
    # Do not start a fresh partial cycle merely because the local budget is low.
    # An existing cycle with all responses cached can still finish matching.
    remaining = sum(name not in cycle['categories'] for name in CATEGORIES)
    if remaining:
        check_quota(remaining)
    try:
        for category,config in CATEGORIES.items():
            record=cycle['categories'].get(category)
            if record is None:
                # Count before calling: conservative if interrupted before transmission.
                cycle['requests_attempted']+=1
                atomic_json(CHECKPOINT,cycle)
                articles=fetch_news(category,config)
                record={'articles':articles,'stored':False}
                cycle['categories'][category]=record
                atomic_json(CHECKPOINT,cycle)
            else:
                print(f'{category}: using checkpoint',flush=True)
            if not record['stored']:
                saved,skipped=retry_db(lambda:save_articles(record['articles'],category))
                record.update(stored=True,saved=saved,skipped=skipped)
                atomic_json(CHECKPOINT,cycle)
        # No additional GNews requests if matching was interrupted after fetching.
        processed=assign_missing_events_hybrid()
        records=list(cycle['categories'].values())
        result={'requests_attempted':cycle['requests_attempted'],
            'fetched':sum(len(r['articles']) for r in records),
            'saved':sum(r['saved'] for r in records),'skipped':sum(r['skipped'] for r in records),
            'assigned_this_run':processed}
        print('\n========== COLLECTION SUMMARY ==========')
        print(f'Categories processed: {len(records)}')
        for key,value in result.items(): print(f'{key}: {value}')
        print('Insert counts may undercount after an interrupted commit; stored URLs are protected.')
        atomic_json(COLLECTION_STATUS, {'completed_at': time.time(), **result})
        CHECKPOINT.unlink()
        print('News collection completed!',flush=True)
        return result
    except (Exception,KeyboardInterrupt):
        print('Collection interrupted. Rerun the same command to resume cached responses and pending assignments.',flush=True)
        raise


if __name__=='__main__':
    with execution_lock():
        collect_news()
