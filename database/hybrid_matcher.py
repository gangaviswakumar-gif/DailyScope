"""Conservative article-to-event matcher. Prefer a split over a false merge."""
from datetime import timedelta
from database.db import (get_connection, get_article_datetime, build_idf,
                         is_same_event, TIME_WINDOW_HOURS, AMBIGUOUS_SCORE_GAP)
from embeddings.model import MODEL_NAME, generate_embedding

# Initial conservative settings, not a calibrated accuracy guarantee.
MIN_COSINE = 0.84
GENERIC = set('exam exams examination examinations schedule schedules date dates board boards result results study studies research report reports new announces announced announcement release released university students student treatment disease health india indian kerala world global'.split())


def conservative_match(article, candidate, idf):
    matched, details = is_same_event(article, candidate, idf=idf)
    anchors = set(details.get('shared_title_anchors', [])) - GENERIC
    # Lexical safeguards remain necessary; cosine alone confuses similar topics.
    ok = (matched and float(candidate['similarity']) >= MIN_COSINE
          and len(anchors) >= 2 and details['weighted_overlap'] >= .30
          and details['title_overlap'] >= .30)
    return ok, details['score'] * .5 + float(candidate['similarity']) * 50


def assign_event_hybrid(article_id, top_k=40):
    with get_connection() as conn:
        # All local writers use the execution lock. Row lock prevents a second
        # worker from assigning the exact same article during this transaction.
        article = conn.execute('SELECT * FROM public.articles WHERE id=%s FOR UPDATE', (article_id,)).fetchone()
        if article is None:
            raise ValueError(f'Article {article_id} not found')
        if article['event_id'] is not None:
            return article['event_id']
        date = get_article_datetime(article)
        if date is None:
            raise ValueError('Article has no valid date')
        text = ((article['title'] or '') + '. ' + (article['description'] or '')).strip()
        vector = str(generate_embedding(text).tolist())
        conn.execute('''INSERT INTO public.article_embeddings (article_id,embedding,model_name)
            VALUES (%s,%s::extensions.vector(384),%s)
            ON CONFLICT (article_id,model_name) DO NOTHING''', (article_id, vector, MODEL_NAME))
        low, high = date-timedelta(hours=TIME_WINDOW_HOURS), date+timedelta(hours=TIME_WINDOW_HOURS)
        base = '''SELECT a.id,a.title,a.description,a.source,a.event_id,a.published_at,a.fetched_at,
            1-(e.embedding OPERATOR(extensions.<=>) %s::extensions.vector(384)) AS similarity
            FROM public.articles a JOIN public.article_embeddings e ON a.id=e.article_id
            WHERE e.model_name=%s AND a.id<>%s AND a.event_id IS NOT NULL
            AND COALESCE(a.published_at,a.fetched_at) BETWEEN %s AND %s'''
        params = (vector, MODEL_NAME, article_id, low, high)
        candidates = conn.execute(base + ' ORDER BY similarity DESC,a.id LIMIT %s', (*params,top_k)).fetchall()
        idf = build_idf([article]+candidates)
        scores = {}
        for candidate in candidates:
            ok, score = conservative_match(article,candidate,idf)
            if ok:
                eid = candidate['event_id']
                scores[eid] = max(score,scores.get(eid,0))
        ranked = sorted(scores.items(),key=lambda x:(-x[1],x[0]))
        event_id = None
        if ranked and (len(ranked)==1 or ranked[0][1]-ranked[1][1]>=AMBIGUOUS_SCORE_GAP):
            best = ranked[0][0]
            # Complete-link check against ALL nearby members of the proposed event.
            # Do not let one article bridge otherwise different developments.
            members = conn.execute(base+' AND a.event_id=%s ORDER BY a.id',(*params,best)).fetchall()
            missing = conn.execute('''SELECT count(*) AS n FROM public.articles a
                WHERE a.event_id=%s AND COALESCE(a.published_at,a.fetched_at) BETWEEN %s AND %s
                AND NOT EXISTS (SELECT 1 FROM public.article_embeddings e WHERE e.article_id=a.id
                    AND e.model_name=%s AND e.embedding IS NOT NULL)''',(best,low,high,MODEL_NAME)).fetchone()['n']
            if members and not missing and all(conservative_match(article,m,idf)[0] for m in members):
                event_id = best
        if event_id is None:
            event_id = conn.execute('INSERT INTO public.events (canonical_title,created_at) VALUES (%s,now()) RETURNING id',(article['title'],)).fetchone()['id']
        conn.execute('UPDATE public.articles SET event_id=%s WHERE id=%s',(event_id,article_id))
    print(f'Article {article_id} assigned to event {event_id}.',flush=True)
    return event_id
