"""Mocked Flask route tests; no database or API requests. Requires requirements-web.txt."""
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import app as web

NOW = datetime(2026, 12, 17, 17, 9, tzinfo=timezone.utc)
JOB = {'id': 4, 'status': 'completed', 'window_start': NOW, 'cutoff_at': NOW, 'completed_at': NOW}
DASH = {'last_report': {'id':4, 'completed_at':NOW.isoformat()}, 'last_collection':None,
        'last_article':NOW.isoformat(), 'total_articles': 400, 'new_articles': 50, 'active_job':None}
HEADERS = {'X-DailyScope-Request': 'queue'}

class WebsiteTest(unittest.TestCase):
    def setUp(self):
        self.client = web.create_app().test_client()
    def test_home(self):
        self.assertIn(b'Generate report', self.client.get('/').data)
    def test_dashboard(self):
        with patch.object(web, 'get_dashboard', return_value=DASH):
            self.assertEqual(self.client.get('/api/dashboard').json['new_articles'],50)
    def test_queue(self):
        with patch.object(web, 'queue_report', return_value=5) as queue:
            r=self.client.post('/api/reports',json={},headers=HEADERS)
            self.assertEqual(r.status_code,202);self.assertEqual(r.json['processing_url'],'/processing/5');queue.assert_called_once()
    def test_no_articles(self):
        with patch.object(web, 'queue_report', return_value=None):
            self.assertEqual(self.client.post('/api/reports',json={},headers=HEADERS).json['code'],'no_articles')
    def test_busy(self):
        with patch.object(web, 'queue_report', side_effect=RuntimeError('Another DailyScope command holds the local execution lock.')):
            self.assertEqual(self.client.post('/api/reports',json={},headers=HEADERS).json['code'],'busy')
    def test_write_guard(self):
        with patch.object(web, 'queue_report') as queue:
            self.assertEqual(self.client.post('/api/reports',json={}).status_code,400)
            self.assertEqual(self.client.post('/api/reports',json={},headers={**HEADERS,'Origin':'https://example.com'}).status_code,403)
            queue.assert_not_called()
    def test_status(self):
        with patch.object(web,'get_job',return_value={'id':5,'status':'processing','selected':10,'generated':3}):
            self.assertEqual(self.client.get('/api/reports/5').json['generated'],3)
        with patch.object(web,'get_job',return_value=None):
            self.assertEqual(self.client.get('/api/reports/99').status_code,404)
    def test_report_escaping(self):
        row={'rank':1,'ranking_score':66.0,'title':'<script>bad</script>','summary':'Summary','background':'Context','impact':'Impact','sources':[]}
        with patch.object(web,'get_report',return_value=(JOB,[('Science & Technology',[row])],131)):
            page=self.client.get('/report/4');self.assertEqual(page.status_code,200);self.assertIn(b'&lt;script&gt;bad',page.data)
    def test_incomplete_report_redirects(self):
        with patch.object(web,'get_report',return_value=({**JOB,'status':'queued'},[],0)):
            self.assertTrue(self.client.get('/report/4').location.endswith('/processing/4'))
    def test_source_safety(self):
        urls=web.safe_sources([{'url':'javascript:alert(1)'},{'url':'https://example.com/news','source':'Test','url_context':'evidence_used'}]);self.assertEqual(len(urls),1);self.assertTrue(urls[0]['evidence'])

if __name__=='__main__':unittest.main(verbosity=2)
