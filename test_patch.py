"""Offline smoke tests. No API calls, no production database connections."""
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from decimal import Decimal

# These tests isolate the patch from unavailable external services/dependencies.
def module(name, **attrs):
    m=types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name]=m; return m

def forbidden(*args,**kwargs):
    raise AssertionError('Unexpected real DB or API call in offline test')

module('psycopg',OperationalError=type('OperationalError',(Exception,),{}))
module('psycopg.types'); module('psycopg.types.json',Jsonb=lambda x:x)
module('dotenv',load_dotenv=lambda:None)
module('google',genai=NS(Client=forbidden))
module('database.db',get_connection=forbidden,get_article_datetime=lambda a:None,build_idf=lambda a:{},
       is_same_event=lambda *a,**k:(True,{'shared_title_anchors':['GATE','IIT'],'score':80,'weighted_overlap':.6,'title_overlap':.6}),
       TIME_WINDOW_HOURS=48,AMBIGUOUS_SCORE_GAP=5,create_table=forbidden,parse_date=lambda x:x)
module('database.report_jobs',create_report_job=forbidden)
module('embeddings.model',MODEL_NAME='BAAI/bge-small-en-v1.5',generate_embedding=forbidden)
import ranking, selection, pipeline, recovery
from database import event_validation as ev, hybrid_matcher as hm
from ai import url_evidence as ue, report_generator as rg


class Tests(unittest.TestCase):
    def test_partition(self):
        expected={659:{1,2}}
        good={'events':[{'event_id':659,'groups':[[1],[2]]}]}
        self.assertEqual(ev.validate_partition(good,expected),good['events'])
        for groups in ([[1,1]],[[1]],[[1,2,3]],[[1],[]],[[True],[2]]):
            with self.assertRaises(ValueError): ev.validate_partition({'events':[{'event_id':659,'groups':groups}]},expected)

    def test_conservative_match(self):
        details={'shared_title_anchors':['exam','schedule','board'],'score':90,'weighted_overlap':.7,'title_overlap':.7}
        with patch.object(hm,'is_same_event',return_value=(True,details)):
            self.assertFalse(hm.conservative_match({}, {'similarity':.95}, {})[0])
        self.assertFalse(hm.conservative_match({}, {'similarity':.79}, {})[0])
        self.assertTrue(hm.conservative_match({}, {'similarity':.95}, {})[0])

    def test_urls(self):
        self.assertEqual(recovery.url_identity('http://example.com/a#x'),recovery.url_identity('https://example.com/a'))
        self.assertNotEqual(recovery.url_identity('https://example.com/a?id=1'),recovery.url_identity('https://example.com/a?id=2'))
        self.assertIsNone(recovery.url_identity('javascript:bad'))
        records=[{'article_id':1,'url':'https://example.com/a'}, {'article_id':2,'url':'https://example.com/b'}]
        response=NS(steps=[NS(type='url_context_result',result=[NS(url=records[0]['url'],status='success'),NS(url=records[1]['url'],status='paywall')])],output_text='{"notes":[{"article_id":1,"url":"https://example.com/a","note":"Useful context"},{"article_id":2,"url":"https://example.com/b","note":"Unverified"},{"article_id":3,"url":"https://example.com/a","note":"Wrong ID"}]}')
        self.assertEqual(ue.extract_notes(response,records),{'notes':{'1':'Useful context'},'retrieved':[1]})
        response.steps=[]
        self.assertEqual(ue.extract_notes(response,records)['notes'],{})

    def test_number_validation(self):
        with self.assertRaises(ValueError): rg.validate_conversions('39.62 million (39.62 lakh)')
        rg.validate_conversions('3.962 million (39.62 lakh)')
        self.assertIn(Decimal(100000),rg.numeric_tokens('1,00,000 people'))
        event={'event_id':667,'articles':[{'title':'Scholarships','description':'The proposal is worth $70 million and covers 50 schools.'}]}
        report={'event_id':667, 'title':'Scholarships','summary':'The proposal is worth $70 million.','background':'School funding.','impact':'Covers 50 schools.'}
        rg.validate_response({'reports':[report]},[event])
        for text in ('Worth $70.','Worth $70 billion.','Worth $700 million.'):
            with self.assertRaises(ValueError): rg.validate_response({'reports':[dict(report,summary=text)]},[event])

    def test_retry_invalid_json(self):
        class Client:
            def __init__(self): self.interactions=self
            def create(self,**kwargs):
                calls.append(kwargs['input']); return NS(output_text='bad json' if len(calls)==1 else '{"ok": true}')
            def close(self): pass
        calls=[]
        with patch.object(ranking,'get_gemini_client',return_value=Client()),patch.object(ranking.time,'sleep'):
            result=ranking.request_json('prompt',{},lambda d:None)
        self.assertEqual(result,{'ok':True}); self.assertIn('CORRECTION',calls[1])

    def test_review_and_repair(self):
        event={'event_id':1,'cutoff':'2026-12-17','articles':[]}
        draft={'reports':[{'event_id':1,'title':'A','summary':'B','background':'C','impact':'D'}]}
        bad={'reviews':[{'event_id':1,'supported':False,'reason':'Missing evidence'}]}
        good={'reviews':[{'event_id':1,'supported':True,'reason':'Supported'}]}
        calls=[]
        def mock_request(prompt,schema,validator):
            calls.append(prompt); d=[draft,bad,draft,good][len(calls)-1]; validator(d); return d
        with patch.object(rg,'request_json',side_effect=mock_request),patch.object(rg.time,'sleep'):
            self.assertEqual(rg.reviewed_generation('Prompt',[event]),draft)
        self.assertIn('Missing evidence',calls[2]); self.assertEqual(len(calls),4)

    def test_selection(self):
        def row(i,score): return {'id':i,'category':ranking.CATEGORIES[0],'total':score,'importance':20,'credibility':10,'latest_publication':None}
        result=selection.choose_events([row(1,80),row(2,70),row(3,49),row(4,60)],{frozenset((1,2))})
        self.assertEqual([r['id'] for r in result[ranking.CATEGORIES[0]]],[1,4])

    def test_category_coverage(self):
        def row(i,c,score,importance=21,relevance=9):
            return {'id':i,'category':c,'total':score,'importance':importance,
                    'relevance':relevance,'credibility':10,'latest_publication':None}
        cats=ranking.CATEGORIES
        rows=[row(i,c,70) for i,c in enumerate(cats[:4],1)]
        rows += [row(i,cats[4],49-(i-10)) for i in range(10,17)]
        rows += [row(20,cats[4],49,11.2),row(21,cats[4],49,21,3),row(22,cats[4],41)]
        result=selection.choose_events(rows,{frozenset((1,10))})
        self.assertEqual([r['id'] for r in result[cats[4]]],[11,12,13,14,15])
        self.assertTrue(all(result[c] for c in cats))
        self.assertEqual(result[cats[4]][0]['total'],48)
        self.assertEqual(selection.choose_events([rows[-1]],[])[cats[4]],[])

    def test_category_caps(self):
        c=ranking.CATEGORIES[4]
        rows=[{'id':i,'category':c,'total':60,'importance':21,'relevance':15,
               'credibility':10,'latest_publication':None} for i in range(20)]
        self.assertEqual(len(selection.choose_events(rows)[c]),15)
        self.assertTrue(ranking.standard_eligible(rows[0]))
        self.assertTrue(ranking.coverage_eligible(dict(rows[0],total=45)))
        self.assertFalse(ranking.coverage_eligible(dict(rows[0],total=45,importance=11.2)))

    def test_coverage_dedup_candidates(self):
        c=ranking.CATEGORIES[4]
        rows=[{'id':1,'category':c,'total':45,'importance':21,'relevance':9},
              {'id':2,'category':ranking.CATEGORIES[0],'total':60,'importance':28,'relevance':15},
              {'id':3,'category':c,'total':48,'importance':11.2,'relevance':9}]
        calls=[]
        class Conn:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,params=None):
                if params: calls.append(params)
                return NS(fetchone=lambda:{'n':0},fetchall=lambda:[])
        with patch.object(selection,'get_connection',return_value=Conn()):
            self.assertEqual(selection.semantic_candidates(4,rows),[])
        self.assertEqual(calls[0][1],[1,2]); self.assertEqual(calls[1][1],[1,2])

    def test_split_guard(self):
        class Conn:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,params):
                if 'SELECT status' in sql:return NS(fetchone=lambda:{'status':'completed'})
                raise AssertionError('Write or extra query on historical job')
        with patch.object(ev,'get_connection',return_value=Conn()):
            with self.assertRaises(RuntimeError): ev.apply_splits(3,{1:[{'id':1},{'id':2}]},{1:[[1],[2]]})

    def test_split_success(self):
        class Conn:
            def __init__(self): self.updates=[]
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def execute(self,sql,params):
                if 'SELECT status' in sql:return NS(fetchone=lambda:{'status':'queued'})
                if 'FOR UPDATE OF a' in sql:return NS(fetchall=lambda:[{'id':1,'event_id':9},{'id':2,'event_id':9}])
                if sql.startswith('SELECT 1'):return NS(fetchone=lambda:None)
                if sql.startswith('INSERT INTO public.events'):return NS(fetchone=lambda:{'id':10})
                if sql.startswith('UPDATE public.events'):return NS(rowcount=1)
                if sql.startswith('UPDATE public.articles'):self.updates.append(params);return NS(rowcount=len(params[2]))
                raise AssertionError(sql)
        conn=Conn()
        with patch.object(ev,'get_connection',return_value=conn):
            self.assertEqual(ev.apply_splits(4,{9:[{'id':1,'title':'Exam A'},{'id':2,'title':'Exam B'}]},{9:[[1],[2]]}),1)
        self.assertEqual(conn.updates,[(10,9,[2])])

    def test_cleanup(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); state=root/'state';state.mkdir()
            paths=[root/'ranking_job_4_checkpoint.json',root/'dedup_job_4_checkpoint.json',state/'coherence_job_4.json',state/'evidence_4_x.json',state/'report_4_x.json']
            keep=[root/'ranking_job_3_checkpoint.json',state/'evidence_40_x.json',state/'collection.json']
            for p in paths+keep:p.write_text('{}')
            with patch.object(pipeline,'ROOT',root),patch.object(pipeline,'STATE_DIR',state),patch.object(pipeline,'job_status',return_value='completed'):
                pipeline.cleanup_completed_checkpoints(4)
            self.assertTrue(all(not p.exists() for p in paths)); self.assertTrue(all(p.exists() for p in keep))

if __name__=='__main__': unittest.main(verbosity=2)
