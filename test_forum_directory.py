"""Synthetic, offline checks for the standalone renderer; no production access."""
import copy
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
import forum_directory as directory

HERE=Path(__file__).resolve().parent
class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.root=Path(self.temporary.name)
        self.data=json.loads((HERE/'example-public-topics.json').read_text())
        self.source=self.root/'public.json';self.output=self.root/'output'
    def tearDown(self):self.temporary.cleanup()
    def build(self,data=None,**options):
        self.source.write_text(json.dumps(self.data if data is None else data,ensure_ascii=False))
        return directory.build(self.source,self.output,model_json=True,**options)
    def test_topic_coverage_sitemaps_and_titles(self):
        result=self.build(page_size=1,author_page_size=1,latest_size=2)
        self.assertEqual(result['coverage']['covered_tid_count'],4)
        current=self.output/'current';manifest=directory.verify_generation(current)
        titles=[];locations=set()
        for name,info in manifest['files'].items():
            if info['kind']=='html':
                raw=(current/name).read_text();titles.append(re.search('<title>(.*?)</title>',raw).group(1))
                self.assertNotIn('<script',raw)
            if info['kind']=='sitemap':
                for entry in ET.fromstring((current/name).read_bytes()).findall('{'+directory.NS+'}url'):
                    locations.add(entry.find('{'+directory.NS+'}loc').text)
        self.assertEqual(len(titles),len(set(titles)))
        for row in self.data['records']:self.assertIn('https://forum.example.invalid'+row['canonical_path'],locations)
    def test_duplicate_and_nonpublic_rows_refused(self):
        for mutate in ('duplicate','nonpublic'):
            with self.subTest(mutate=mutate):
                data=copy.deepcopy(self.data)
                if mutate=='duplicate':data['records'].append(data['records'][0].copy())
                else:data['records'][0]['public']=False
                with self.assertRaises((directory.InvalidSnapshot,sqlite3.IntegrityError)):self.build(data)
        self.assertFalse((self.output/'current').exists())
    def test_path_traversal_and_cross_site_refused(self):
        for value in ('/topic/1/../private','https://outside.example/topic/1','/topic/1/%3Cscript%3E'):
            data=copy.deepcopy(self.data);data['records'][0]['canonical_path']=value
            with self.subTest(value=value),self.assertRaises(directory.InvalidSnapshot):self.build(data)
    def test_future_timestamp_refused(self):
        data=copy.deepcopy(self.data);data['records'][0]['published_at']='2027-01-01T00:00:00Z'
        with self.assertRaises(directory.InvalidSnapshot):self.build(data)
    def test_html_is_escaped(self):
        data=copy.deepcopy(self.data);data['records'][0]['title']='<script>alert(1)</script> & title';self.build(data)
        raw=(self.output/'current/masters/index.html').read_text()
        self.assertNotIn('<script>',raw);self.assertIn('&lt;script&gt;',raw)
    def test_stage_and_compare_before_activation(self):
        self.build();old=(self.output/'current').resolve().name
        data=copy.deepcopy(self.data);data['source_revision']='revision-2';data['records'][0]['title']='A reviewed title'
        result=self.build(data,publish=False)
        self.assertEqual((self.output/'current').resolve().name,old)
        with self.assertRaises(directory.InvalidSnapshot):directory.activate(self.output,result['generation'],'unexpected-current')
        directory.activate(self.output,result['generation'],old)
        self.assertEqual((self.output/'current').resolve().name,result['generation'])
    def test_rollback_cannot_restore_withdrawn_topic(self):
        self.build();data=copy.deepcopy(self.data);removed=data['records'].pop(0);data['removed']=[dict(tid=removed['tid'],changed_at=data['snapshot_at'])];data['source_revision']='withdrawn-1'
        self.build(data)
        with self.assertRaises(directory.InvalidSnapshot):directory.rollback(self.output)
    def test_business_database_not_accepted(self):
        p=self.root/'business.sqlite';db=sqlite3.connect(p);db.execute('CREATE TABLE accounts(id INTEGER,password TEXT)');db.close()
        with self.assertRaises(directory.InvalidSnapshot):directory.build(p,self.output)

if __name__=='__main__':unittest.main()
