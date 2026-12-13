#!/usr/bin/env python3
"""Offline public SQLite export -> immutable static directory, no network.

Serve ONLY current/masters as /masters/. State, audits and old generations must
never receive a public alias. This renderer performs no business-DB reads.
"""
from __future__ import annotations
import argparse
from bisect import bisect_left
from datetime import datetime, timezone
import fcntl
import hashlib
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

VERSION = 'forum-directory-0.1.0'
PREFIX = '/masters/'
CHANNELS = {'channel-a': '分类一', 'channel-b': '分类二', 'other': '其他分类'}
COLUMNS = ('tid','author_id','nickname','cid','category_name','channel','title','issue','published_at','updated_at','canonical_path','public','http_status')
META = {'schema_version','scope','canonical_origin','snapshot_at','source_revision'}
NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
ET.register_namespace('', NS)
CSS = """:root{color-scheme:light;--ink:#263430;--muted:#6b7773;--line:#dbe5e0;--accent:#086647;--soft:#edf8f2}*{box-sizing:border-box}body{margin:0;background:#f1f5f4;color:var(--ink);font:16px/1.65 -apple-system,BlinkMacSystemFont,system-ui,sans-serif;-webkit-font-smoothing:antialiased}body[data-channel=channel-b]{--accent:#9e2833;--soft:#fff2f2}main,header,footer{max-width:1060px;margin:auto;padding:20px}header{padding-block:22px 6px}a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}a:focus-visible{outline:2px solid var(--accent);outline-offset:4px}h1{font-size:28px;line-height:1.4;margin:12px 0}h2{font-size:20px;margin:0 0 8px}p{margin:6px 0}.card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:18px;margin:12px 0;overflow-wrap:anywhere}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:12px}.grid .card{margin:0}.muted,time{color:var(--muted);font-size:13px}.topics{list-style:none;margin:0;padding:0}.topics>li{padding:14px 0;border-bottom:1px solid var(--line)}.topics>li:last-child{border:0}.title{display:block;font-weight:600;font-size:18px}.issue{display:inline-block;margin-right:8px;color:var(--accent)}.pager{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:18px 0}.pager a,.pager span{display:inline-block;border:1px solid var(--line);border-radius:8px;padding:7px 12px;background:#fff}.pager [aria-current]{background:var(--soft);font-weight:600}.crumb{display:flex;flex-wrap:wrap;gap:8px;font-size:14px}.months{display:flex;flex-wrap:wrap;gap:8px}.months a{border:1px solid var(--line);border-radius:8px;padding:6px 10px}footer{font-size:13px;color:var(--muted)}@media(max-width:600px){main,header,footer{padding-inline:14px}.card{padding:14px;border-radius:12px}h1{font-size:24px}.title{font-size:17px}}\n""".encode()

class InvalidSnapshot(ValueError):
    pass

def sha256(raw):
    return hashlib.sha256(raw).hexdigest()

def file_digest(path):
    digest=hashlib.sha256(); size=0
    with path.open('rb') as stream:
        for raw in iter(lambda:stream.read(1024*1024),b''):
            digest.update(raw); size+=len(raw)
    return digest.hexdigest(),size

def canonical_json(value):
    return (json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n').encode()

def durable_write(path,raw):
    with path.open('xb') as stream:
        os.fchmod(stream.fileno(),0o600)
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())

CSS_PATH = PREFIX+'assets/directory-'+sha256(CSS)[:16]+'.css'

def utc(value):
    if not isinstance(value,str) or len(value)>40:
        raise InvalidSnapshot('timestamp must be a timezone-aware ISO8601 string')
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError as exc:
        raise InvalidSnapshot('invalid timestamp') from exc
    if parsed.tzinfo is None or not 1970<=parsed.year<=9998:
        raise InvalidSnapshot('timestamp lacks timezone or is outside supported range')
    return parsed.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')

def valid_origin(value):
    if not isinstance(value,str) or any(ord(c)<33 or ord(c)==127 for c in value):
        raise InvalidSnapshot('canonical_origin must be a string')
    try:
        p=urlsplit(value)
        if (p.scheme!='https' or p.path not in ('','/') or p.query or p.fragment or p.username or p.password or
            p.port not in (None,443) or not p.hostname or not re.fullmatch(r'[a-z0-9.-]+',p.hostname) or
            '..' in p.hostname or p.hostname.startswith('.') or p.hostname.endswith('.')):
            raise ValueError()
    except ValueError as exc:
        raise InvalidSnapshot('canonical_origin must be one HTTPS hostname') from exc
    return 'https://'+p.hostname

def integer(value,label,zero=False):
    if type(value) is not int or value<(0 if zero else 1) or value>2**53-1:
        raise InvalidSnapshot('invalid '+label)
    return value

def text(value,label,maximum,empty=False):
    if (not isinstance(value,str) or len(value)>maximum or (not value.strip() and not empty) or
        any(ord(c)<32 or ord(c)==127 for c in value)):
        raise InvalidSnapshot('invalid '+label)
    return value

def topic_path(value,tid):
    if not isinstance(value,str) or len(value)>8192 or not value.startswith('/topic/') or any(ord(c)<33 or ord(c)==127 for c in value):
        raise InvalidSnapshot('invalid canonical topic path')
    p=urlsplit(value)
    try: decoded=unquote(p.path,errors='strict')
    except UnicodeDecodeError as exc: raise InvalidSnapshot('invalid UTF8 in canonical path') from exc
    if (p.scheme or p.netloc or p.query or p.fragment or '\\' in decoded or
        any(ord(c)<33 or ord(c)==127 for c in decoded) or
        not re.fullmatch(r'/topic/'+str(tid)+r'(?:/[^/]+)?',decoded) or
        any(s in ('.','..') for s in decoded.split('/')) or '%' in decoded or any(c in decoded for c in '<>"\'`')):
        raise InvalidSnapshot('canonical path must name this topic without query/fragment/traversal')
    encoded=quote(decoded,safe='/-_.@~')
    if len(encoded)>8192: raise InvalidSnapshot('encoded canonical path exceeds size limit')
    return encoded

def normalize_metadata(raw):
    if set(raw)!=META or str(raw['schema_version'])!='1' or raw['scope']!='all_public_topics':
        raise InvalidSnapshot('complete all_public_topics v1 metadata required')
    revision=text(raw['source_revision'],'source_revision',128)
    if not re.fullmatch(r'[A-Za-z0-9_.:-]+',revision):
        raise InvalidSnapshot('source_revision must be an opaque non-secret identifier')
    return {'schema_version':1,'scope':'all_public_topics','canonical_origin':valid_origin(raw['canonical_origin']),
            'snapshot_at':utc(raw['snapshot_at']),'source_revision':revision}

def normalize_row(raw,snapshot_at):
    if set(raw)!=set(COLUMNS):
        raise InvalidSnapshot('public topic has missing or unexpected fields')
    r=dict(raw)
    integer(r['tid'],'tid'); integer(r['author_id'],'author_id',True); integer(r['cid'],'cid')
    expected='channel-a' if r['cid']==1 else 'channel-b' if r['cid']==2 else 'other'
    if r['channel']!=expected:
        raise InvalidSnapshot('channel does not match cid')
    if r['public'] is not True and not (type(r['public']) is int and r['public']==1):
        raise InvalidSnapshot('only public topics may be exported')
    if type(r['http_status']) is not int or r['http_status']!=200:
        raise InvalidSnapshot('only verified HTTP 200 topics may be exported')
    for key,maximum,empty in [('nickname',255,False),('category_name',255,False),('title',1000,False),('issue',100,True)]:
        r[key]=text(r[key],key,maximum,empty)
    r['published_at']=utc(r['published_at'])
    r['updated_at']=utc(r['updated_at']) if r['updated_at'] is not None else None
    if r['published_at']>snapshot_at or (r['updated_at'] and not r['published_at']<=r['updated_at']<=snapshot_at):
        raise InvalidSnapshot('actual publication/update times exceed snapshot or precede publication')
    r['canonical_path']=topic_path(r['canonical_path'],r['tid']); r['public']=1
    return r

def sqlite_readonly(path):
    db=sqlite3.connect('file:'+quote(str(path.resolve()),safe='/')+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row; db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
    return db

def initialize_state(path):
    db=sqlite3.connect(path); db.row_factory=sqlite3.Row
    path.chmod(0o600)
    db.executescript(Path(__file__).with_name('schema.sql').read_text())
    db.executescript('''CREATE TABLE fingerprints(kind TEXT,key TEXT,digest TEXT,PRIMARY KEY(kind,key));
        CREATE TABLE coverage(tid INTEGER PRIMARY KEY,history_path TEXT,canonical_path TEXT);
        CREATE TABLE sitemap_entries(url TEXT PRIMARY KEY,lastmod TEXT,bucket TEXT);
        CREATE INDEX sitemap_bucket ON sitemap_entries(bucket,url);''')
    return db

def ingest(source,state,allow_json=False):
    """Validate one row at a time; no full topic collection is held in memory."""
    destination=initialize_state(state); source_db=None
    try:
        if source.suffix.lower()=='.json':
            if not allow_json:
                raise InvalidSnapshot('JSON is for models/import only; use --model-json')
            data=json.loads(source.read_bytes())
            if not isinstance(data,dict) or set(data)-META-{'records','removed'}:
                raise InvalidSnapshot('unexpected JSON snapshot fields')
            metadata=normalize_metadata({k:data[k] for k in META})
            rows=iter(data['records']); removed=iter(data.get('removed',[]))
        else:
            source_db=sqlite_readonly(source)
            tables={r[0] for r in source_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables!={'metadata','public_topics','removed_topics'}:
                raise InvalidSnapshot('input must be a dedicated public export, never the business DB')
            for table,columns in [('metadata',('key','value')),('public_topics',COLUMNS),('removed_topics',('tid','changed_at'))]:
                if tuple(r[1] for r in source_db.execute('PRAGMA table_info('+table+')'))!=columns:
                    raise InvalidSnapshot('unexpected '+table+' columns')
            metadata=normalize_metadata(dict(source_db.execute('SELECT key,value FROM metadata')))
            rows=source_db.execute('SELECT '+','.join(COLUMNS)+' FROM public_topics ORDER BY tid')
            removed=source_db.execute('SELECT tid,changed_at FROM removed_topics ORDER BY tid')
        destination.executemany('INSERT INTO metadata VALUES (?,?)',[(k,str(v)) for k,v in metadata.items()])
        categories={}
        for raw in rows:
            r=normalize_row(dict(raw),metadata['snapshot_at'])
            if r['cid'] in categories and categories[r['cid']]!=r['category_name']:
                raise InvalidSnapshot('category_name is inconsistent for cid')
            categories[r['cid']]=r['category_name']
            destination.execute('INSERT INTO public_topics VALUES ('+','.join('?' for _ in COLUMNS)+')',[r[k] for k in COLUMNS])
        for raw in removed:
            r=dict(raw)
            if set(r)!={'tid','changed_at'}:
                raise InvalidSnapshot('withdrawals contain only tid and actual change time')
            tid=integer(r['tid'],'withdrawn tid'); when=utc(r['changed_at'])
            if when>metadata['snapshot_at'] or destination.execute('SELECT 1 FROM public_topics WHERE tid=?',(tid,)).fetchone():
                raise InvalidSnapshot('invalid withdrawal')
            destination.execute('INSERT INTO removed_topics VALUES (?,?)',(tid,when))
        destination.commit()
        return destination,metadata
    except Exception:
        destination.close(); raise
    finally:
        if source_db: source_db.close()

def relpath(path):
    if not path.startswith(PREFIX) or any(v in path for v in ('..','\\','?','#')):
        raise InvalidSnapshot('unsafe generated path')
    return path.lstrip('/')+('index.html' if path.endswith('/') else '')

def author_path(channel,cid,uid):
    return PREFIX+channel+'/category/'+str(cid)+'/author/'+str(uid)+'/'

def paged(root,n):
    return root if n==1 else root+'p/'+str(n)+'/'

def link(path,label):
    return '<a href="'+escape(path,quote=True)+'">'+escape(label)+'</a>'

def pager(root,n,count):
    if count<=1: return ''
    numbers=sorted({1,count,*range(max(1,n-2),min(count,n+2)+1)})
    parts=[link(paged(root,n-1),'上一页')] if n>1 else []; previous=0
    for number in numbers:
        if previous and number>previous+1: parts.append('<span aria-hidden="true">…</span>')
        parts.append('<span aria-current="page">'+str(number)+'</span>' if number==n else link(paged(root,number),str(number)))
        previous=number
    if n<count: parts.append(link(paged(root,n+1),'下一页'))
    return '<nav class="pager" aria-label="分页">'+''.join(parts)+'</nav>'

def topic_list(rows):
    out=[]
    for t in rows:
        issue='<span class="issue">'+escape(t['issue'])+'</span>' if t['issue'] else ''
        stamp=t['published_at']; times='发布 <time datetime="'+stamp+'">'+stamp.replace('T',' ').replace('Z',' UTC')+'</time>'
        if t['updated_at']:
            stamp=t['updated_at']; times+=' · 更新 <time datetime="'+stamp+'">'+stamp.replace('T',' ').replace('Z',' UTC')+'</time>'
        out.append('<li><a class="title" data-topic-id="'+str(t['tid'])+'" href="'+escape(t['canonical_path'],quote=True)+'">'+issue+escape(t['title'])+'</a><div class="muted">'+escape(t['nickname'])+' · '+times+'</div></li>')
    return '<ul class="topics">'+''.join(out)+'</ul>'

def document_title(path,title):
    if path == PREFIX:
        return '论坛公开帖子与作者目录｜分类归档与每月历史记录查询'
    match = re.fullmatch(r'/masters/(channel-a|channel-b|other)/(?:p/(\d+)/)?',path)
    if match:
        label = CHANNELS[match.group(1)]
        page = ' · 第'+match.group(2)+'页' if match.group(2) else ''
        return label+'公开帖子与作者目录'+page+'｜论坛公开帖子与历史记录查询'
    return title+'｜论坛公开帖子查询'

def html_page(base,path,title,body,channel='',previous=None,next_=None):
    nav=''.join('<link rel="'+rel+'" href="'+escape(base+target,quote=True)+'">' for rel,target in [('prev',previous),('next',next_)] if target)
    return ('<!doctype html><html lang="zh-Hans"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="index,follow"><title>'+escape(document_title(path,title))+'</title><meta name="description" content="'+escape(title+'，按作者与期号浏览公开帖子及历史记录。',quote=True)+'">'
        '<link rel="canonical" href="'+escape(base+path,quote=True)+'">'+nav+'<link rel="stylesheet" href="'+CSS_PATH+'"></head><body data-channel="'+channel+'">'
        '<header><a href="/">论坛首页</a> <span class="muted">· 公开帖子目录</span></header><main>'+body+'</main><footer>'+link(PREFIX,'返回帖子目录')+' · 公开作者、频道与历史帖子</footer></body></html>\n').encode()

def lastmod(rows):
    dates=[r['updated_at'] for r in rows]
    return max(dates) if dates and all(dates) else None

def scalar(db,sql,args=()):
    return db.execute(sql,args).fetchone()[0]

def scope_lastmod(db,where='',args=()):
    r=db.execute('SELECT COUNT(*) AS n,COUNT(updated_at) AS known,MAX(updated_at) AS newest FROM public_topics '+where,args).fetchone()
    return r['newest'] if r['n'] and r['n']==r['known'] else None

def fingerprints(db):
    """At most one digest per author/month stays in memory."""
    groups={}; months={}
    for r in db.execute('SELECT '+','.join(COLUMNS)+' FROM public_topics ORDER BY cid,author_id,published_at,tid'):
        key=str(r['cid'])+':'+str(r['author_id']); month_key=key+':'+r['published_at'][:7]; raw=canonical_json(dict(r))
        groups.setdefault(key,hashlib.sha256()).update(raw); months.setdefault(month_key,hashlib.sha256()).update(raw)
    result={('group',k):h.hexdigest() for k,h in groups.items()}
    result.update({('month',k):h.hexdigest() for k,h in months.items()})
    db.executemany('INSERT INTO fingerprints VALUES (?,?,?)',[(kind,key,digest) for (kind,key),digest in result.items()])
    return result

def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def atomic_link(output,name,target):
    temporary=output/('.'+name+'-'+next(tempfile._get_candidate_names()))
    try:
        temporary.symlink_to(Path('generations')/target.name); os.replace(temporary,output/name); fsync_dir(output)
    finally: temporary.unlink(missing_ok=True)

def public_permissions(output,generation):
    """Expose only masters/ static assets; audits remain unreadable to nginx.

    Unactivated generations stay 0700. Call only after full integrity checks and
    immediately before current swaps. Correct old hard-link modes are untouched.
    """
    output.chmod(0o711); (output/'generations').chmod(0o711)
    public=generation/'masters'
    for path in public.rglob('*'):
        mode=0o755 if path.is_dir() else 0o644
        if stat.S_IMODE(path.stat().st_mode)!=mode: path.chmod(mode)
    public.chmod(0o755)
    for path in generation.iterdir():
        if path.name!='masters':
            if path.is_dir() or path.is_symlink(): raise InvalidSnapshot('unexpected private generation entry')
            path.chmod(0o600)
    generation.chmod(0o711)
    fsync_dir(generation)

def verify_generation(path):
    manifest=json.loads((path/'manifest.json').read_bytes())
    if manifest.get('format_version')!=1 or not isinstance(manifest.get('files'),dict):
        raise InvalidSnapshot('unknown generation manifest')
    actual=set()
    for p in path.rglob('*'):
        if p.is_symlink(): raise InvalidSnapshot('generation must contain no symlinks')
        if p.is_file(): actual.add(p.relative_to(path).as_posix())
    if actual!=set(manifest['files'])|{'manifest.json'}: raise InvalidSnapshot('generation inventory mismatch')
    for name,info in manifest['files'].items():
        p=Path(name)
        if p.is_absolute() or '..' in p.parts or '\\' in name: raise InvalidSnapshot('unsafe manifest path')
        digest,size=file_digest(path/name)
        if size!=info['bytes'] or digest!=info['sha256']: raise InvalidSnapshot('generation SHA256 mismatch: '+name)
    return manifest

def current_generation(output):
    current=output/'current'
    if not current.exists() and not current.is_symlink(): return None,None
    if not current.is_symlink(): raise InvalidSnapshot('current must be a managed symlink')
    path=current.resolve(strict=True)
    if path.parent!=(output/'generations').resolve(): raise InvalidSnapshot('current points outside managed generations')
    return path,verify_generation(path)

class GenerationWriter:
    def __init__(self,stage,base,old_path,old):
        self.stage,self.base,self.old_path,self.old=stage,base,old_path,old
        self.files={}; self.changed=0; self.reused=0; self.rendered_html=0
        self.old_html=sorted(name for name,info in old['files'].items() if info['kind']=='html') if old else []
    def put(self,path,raw,kind,modified=None):
        name=relpath(path); info={'sha256':sha256(raw),'bytes':len(raw),'kind':kind,'url':self.base+path,'lastmod':modified}
        before=self.old['files'].get(name) if self.old else None; target=self.stage/name
        if name in self.files: raise InvalidSnapshot('duplicate output file')
        target.parent.mkdir(parents=True,exist_ok=True)
        if before and before['sha256']==info['sha256'] and stat.S_IMODE((self.old_path/name).stat().st_mode)==0o644:
            os.link(self.old_path/name,target); self.reused+=1
        else:
            durable_write(target,raw)
            self.changed+=1
        if kind=='html': self.rendered_html+=1
        self.files[name]=info
    def reuse(self,name):
        if name in self.files: raise InvalidSnapshot('duplicate reused file')
        target=self.stage/name; target.parent.mkdir(parents=True,exist_ok=True)
        source=self.old_path/name
        if stat.S_IMODE(source.stat().st_mode)==0o644: os.link(source,target)
        else: durable_write(target,source.read_bytes())
        self.files[name]=dict(self.old['files'][name]); self.reused+=1
    def reuse_tree(self,path):
        prefix=path.lstrip('/')
        for index in range(bisect_left(self.old_html,prefix),len(self.old_html)):
            name=self.old_html[index]
            if not name.startswith(prefix): break
            self.reuse(name)
    def page(self,path,title,body,modified=None,channel='',previous=None,next_=None):
        self.put(path,html_page(self.base,path,title,body,channel,previous,next_),'html',modified)

def render(db,metadata,w,old_fp,new_fp,*,page_size,author_page_size,latest_size,force,withdrawn):
    root_cards=[]
    for channel,label in CHANNELS.items():
        groups=list(db.execute('SELECT cid,author_id,category_name,COUNT(*) AS n FROM public_topics WHERE channel=? GROUP BY cid,author_id ORDER BY author_id,cid',(channel,)))
        root_cards.append('<section class="card"><h2>'+link(PREFIX+channel+'/',label)+'</h2><p>'+str(len(groups))+' 组作者历史 · '+str(sum(g['n'] for g in groups))+' 篇公开帖子</p></section>')
        root=PREFIX+channel+'/'; count=max(1,math.ceil(len(groups)/author_page_size))
        for n in range(1,count+1):
            cards=[]
            for g in groups[(n-1)*author_page_size:n*author_page_size]:
                newest=db.execute('SELECT nickname FROM public_topics WHERE cid=? AND author_id=? ORDER BY COALESCE(updated_at,published_at) DESC,tid DESC LIMIT 1',(g['cid'],g['author_id'])).fetchone()
                label_=('访客' if g['author_id']==0 else newest['nickname'])+' · '+g['category_name']
                cards.append('<section class="card"><h2>'+link(author_path(channel,g['cid'],g['author_id']),label_)+'</h2><p>'+str(g['n'])+' 篇公开帖子</p></section>')
            title=label+'作者目录'+(' · 第'+str(n)+'页' if n>1 else '')
            body='<nav class="crumb">'+link(PREFIX,'帖子目录')+' / '+label+'</nav><h1>'+escape(title)+'</h1><div class="grid">'+''.join(cards)+'</div>'+pager(root,n,count)
            modified=None if withdrawn else scope_lastmod(db,'WHERE channel=?',(channel,))
            w.page(paged(root,n),title,body,modified,channel,paged(root,n-1) if n>1 else None,paged(root,n+1) if n<count else None)
        for g in groups:
            cid,uid=g['cid'],g['author_id']; key=str(cid)+':'+str(uid); root=author_path(channel,cid,uid)
            if not force and new_fp[('group',key)]==old_fp.get(('group',key)):
                w.reuse_tree(root); continue
            rows=list(db.execute('SELECT * FROM public_topics WHERE cid=? AND author_id=? ORDER BY published_at DESC,tid DESC LIMIT ?',(cid,uid,latest_size)))
            newest=db.execute('SELECT nickname FROM public_topics WHERE cid=? AND author_id=? ORDER BY COALESCE(updated_at,published_at) DESC,tid DESC LIMIT 1',(cid,uid)).fetchone()
            name='访客' if uid==0 else newest['nickname']; title=name+' · '+g['category_name']+'历史记录'
            months=list(db.execute('SELECT substr(published_at,1,7) AS month,COUNT(*) AS n FROM public_topics WHERE cid=? AND author_id=? GROUP BY month ORDER BY month DESC',(cid,uid)))
            crumbs='<nav class="crumb">'+link(PREFIX,'帖子目录')+' / '+link(PREFIX+channel+'/',CHANNELS[channel])+' / '+escape(g['category_name'])+' / '+escape(name)+'</nav>'
            history='<div class="months">'+''.join(link(root+'history/'+m['month']+'/',m['month']) for m in months)+'</div>'
            body=crumbs+'<h1>'+escape(title)+'</h1><section class="card"><h2>最新公开帖子</h2>'+topic_list(rows)+'</section><section class="card"><h2>按月查看全部历史</h2>'+history+'</section>'
            affected=(cid,uid) in withdrawn
            w.page(root,title,body,None if affected else scope_lastmod(db,'WHERE cid=? AND author_id=?',(cid,uid)),channel)
            label_hash=sha256((name+'\0'+g['category_name']).encode())
            for month in months:
                month_key=key+':'+month['month']; month_root=root+'history/'+month['month']+'/'
                if not force and new_fp[('month',month_key)]==old_fp.get(('month',month_key)) and old_fp.get(('label',key))==label_hash:
                    w.reuse_tree(month_root); continue
                count=math.ceil(month['n']/page_size)
                for n in range(1,count+1):
                    selected=list(db.execute('SELECT * FROM public_topics WHERE cid=? AND author_id=? AND published_at>=? AND published_at<? ORDER BY published_at,tid LIMIT ? OFFSET ?',(cid,uid,month['month']+'-01',month['month']+'\uffff',page_size,(n-1)*page_size)))
                    title_=name+' · '+g['category_name']+' · '+month['month']+'历史记录'+(' · 第'+str(n)+'页' if n>1 else '')
                    body=crumbs+'<h1>'+escape(title_)+'</h1><p>'+link(root,'返回作者全部历史')+' · 本月记录按发布时间从早到晚排列</p><section class="card">'+topic_list(selected)+'</section>'+pager(month_root,n,count)
                    w.page(paged(month_root,n),title_,body,None if affected else lastmod(selected),channel,paged(month_root,n-1) if n>1 else None,paged(month_root,n+1) if n<count else None)
    for g in db.execute('SELECT cid,author_id,category_name FROM public_topics GROUP BY cid,author_id'):
        r=db.execute('SELECT nickname FROM public_topics WHERE cid=? AND author_id=? ORDER BY COALESCE(updated_at,published_at) DESC,tid DESC LIMIT 1',(g['cid'],g['author_id'])).fetchone()
        name='访客' if g['author_id']==0 else r['nickname']; key=str(g['cid'])+':'+str(g['author_id'])
        db.execute('INSERT INTO fingerprints VALUES (?,?,?)',('label',key,sha256((name+'\0'+g['category_name']).encode())))
    latest_rows=list(db.execute('SELECT * FROM public_topics ORDER BY published_at DESC,tid DESC LIMIT ?',(latest_size,)))
    body='<h1>公开帖子目录</h1><p class="muted">按公开分类与作者查看全部历史期号，点击标题打开原帖。</p><div class="grid">'+''.join(root_cards)+'</div><section class="card"><h2>最新公开帖子</h2>'+topic_list(latest_rows)+'</section>'
    w.page(PREFIX,'公开帖子目录',body,None if withdrawn else scope_lastmod(db)); w.put(CSS_PATH,CSS,'css')

class HistoryLinks(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.links=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='a' and 'data-topic-id' in a: self.links.append((int(a['data-topic-id']),a.get('href')))

def coverage_report(db,w,model_only=False):
    """Audit every reused/rendered monthly anchor against every exported TID."""
    for name,info in w.files.items():
        if info['kind']!='html' or '/history/' not in name: continue
        parser=HistoryLinks(); parser.feed((w.stage/name).read_text())
        for tid,canonical in parser.links:
            expected=db.execute('SELECT canonical_path,cid,author_id,channel,published_at FROM public_topics WHERE tid=?',(tid,)).fetchone()
            if not expected or expected['canonical_path']!=canonical: raise InvalidSnapshot('unexpected history TID/canonical URL')
            expected_prefix=w.base+author_path(expected['channel'],expected['cid'],expected['author_id'])+'history/'+expected['published_at'][:7]+'/'
            if not info['url'].startswith(expected_prefix): raise InvalidSnapshot('history TID appears under an incorrect author/category/month')
            try: db.execute('INSERT INTO coverage VALUES (?,?,?)',(tid,info['url'],canonical))
            except sqlite3.IntegrityError as exc: raise InvalidSnapshot('TID occurs on multiple monthly archive pages') from exc
    missing=scalar(db,'SELECT COUNT(*) FROM public_topics p LEFT JOIN coverage c ON c.tid=p.tid WHERE c.tid IS NULL')
    count=scalar(db,'SELECT COUNT(*) FROM public_topics'); covered=scalar(db,'SELECT COUNT(*) FROM coverage')
    if missing or count!=covered: raise InvalidSnapshot('full-site TID coverage failed')
    summary={'expected_tid_count':count,'covered_tid_count':covered,'missing_tid_count':0,'duplicate_history_tid_count':0}
    with (w.stage/'coverage-report.json').open('x',encoding='utf-8') as h:
        os.fchmod(h.fileno(),0o600)
        prefix=json.dumps({'format_version':1,'model_only':model_only,**summary},separators=(',',':'))[:-1]
        h.write(prefix+',"tid_links":['); first=True
        for row in db.execute('SELECT p.tid,p.cid,p.author_id,c.history_path,c.canonical_path FROM public_topics p JOIN coverage c ON c.tid=p.tid ORDER BY p.tid'):
            if not first: h.write(',')
            first=False; h.write(json.dumps(dict(row),ensure_ascii=False,separators=(',',':')))
        h.write(']}\n'); h.flush(); os.fsync(h.fileno())
    return summary

def sitemaps(db,w,max_urls=45000):
    for info in list(w.files.values()):
        if info['kind']=='html':
            url=info['url']; db.execute('INSERT INTO sitemap_entries VALUES (?,?,?)',(url,info['lastmod'],sha256(url.encode())[:1]))
    for row in db.execute('SELECT canonical_path,updated_at FROM public_topics ORDER BY tid'):
        url=w.base+row['canonical_path']; db.execute('INSERT INTO sitemap_entries VALUES (?,?,?)',(url,row['updated_at'],sha256(url.encode())[:1]))
    shards=[]
    for row in db.execute('SELECT bucket,COUNT(*) AS n FROM sitemap_entries GROUP BY bucket ORDER BY bucket'):
        for offset in range(0,row['n'],max_urls):
            path=PREFIX+'sitemaps/sitemap-'+row['bucket']+'-'+str(offset//max_urls+1)+'.xml'; root=ET.Element('{'+NS+'}urlset')
            for entry in db.execute('SELECT url,lastmod FROM sitemap_entries WHERE bucket=? ORDER BY url LIMIT ? OFFSET ?',(row['bucket'],max_urls,offset)):
                element=ET.SubElement(root,'{'+NS+'}url'); ET.SubElement(element,'{'+NS+'}loc').text=entry['url']
                if entry['lastmod']: ET.SubElement(element,'{'+NS+'}lastmod').text=entry['lastmod']
            raw=ET.tostring(root,encoding='utf-8',xml_declaration=True)+b'\n'
            if len(raw)>50*1024*1024: raise InvalidSnapshot('sitemap exceeds size limit')
            w.put(path,raw,'sitemap'); shards.append(path)
    root=ET.Element('{'+NS+'}sitemapindex')
    for path in shards:
        element=ET.SubElement(root,'{'+NS+'}sitemap'); ET.SubElement(element,'{'+NS+'}loc').text=w.base+path
    w.put(PREFIX+'sitemap.xml',ET.tostring(root,encoding='utf-8',xml_declaration=True)+b'\n','sitemap_index')

def audit_file(stage,name,kind):
    digest,size=file_digest(stage/name)
    return {'sha256':digest,'bytes':size,'kind':kind,'url':None,'lastmod':None}

def build(source,output,*,page_size=100,author_page_size=100,latest_size=50,allow_empty=False,model_json=False,publish=True):
    if not all(type(n) is int and 1<=n<=500 for n in (page_size,author_page_size,latest_size)): raise InvalidSnapshot('page sizes must be in 1..500')
    output=output.resolve(); output.mkdir(parents=True,exist_ok=True,mode=0o711); output.chmod(0o711)
    with (output/'.build.lock').open('a+b') as lock:
        os.fchmod(lock.fileno(),0o600); fcntl.flock(lock,fcntl.LOCK_EX); old_path,old=current_generation(output)
        generations=output/'generations'; generations.mkdir(exist_ok=True,mode=0o711); generations.chmod(0o711)
        stage=Path(tempfile.mkdtemp(prefix='.stage-',dir=generations)); db=None
        try:
            db,metadata=ingest(source,stage/'state.sqlite',allow_json=model_json); count=scalar(db,'SELECT COUNT(*) FROM public_topics')
            if not count and not allow_empty: raise InvalidSnapshot('empty public export requires explicit --allow-empty')
            if old and (metadata['canonical_origin']!=old['canonical_origin'] or metadata['snapshot_at']<old['snapshot_at']): raise InvalidSnapshot('origin changed or snapshot predates active generation')
            old_fp={}; withdrawn=set(); withdrawn_ids=[]
            if old_path:
                previous=sqlite_readonly(old_path/'state.sqlite')
                try:
                    old_fp={(r['kind'],r['key']):r['digest'] for r in previous.execute('SELECT * FROM fingerprints')}
                    for r in previous.execute('SELECT tid,cid,author_id FROM public_topics'):
                        now=db.execute('SELECT cid,author_id FROM public_topics WHERE tid=?',(r['tid'],)).fetchone()
                        if not now or (now['cid'],now['author_id'])!=(r['cid'],r['author_id']):
                            withdrawn.add((r['cid'],r['author_id']))
                            if not now: withdrawn_ids.append(r['tid'])
                finally: previous.close()
            new_fp=fingerprints(db)
            policy={'renderer_version':VERSION,'page_size':page_size,'author_page_size':author_page_size,'latest_size':latest_size,'css_sha256':sha256(CSS)}
            force=not old or old.get('policy')!=policy
            w=GenerationWriter(stage,metadata['canonical_origin'],old_path,old)
            render(db,metadata,w,old_fp,new_fp,page_size=page_size,author_page_size=author_page_size,latest_size=latest_size,force=force,withdrawn=withdrawn)
            coverage=coverage_report(db,w,model_json); sitemaps(db,w); db.commit(); db.close(); db=None
            w.files['coverage-report.json']=audit_file(stage,'coverage-report.json','coverage_audit'); w.files['state.sqlite']=audit_file(stage,'state.sqlite','private_build_state')
            removed_files=sorted(set(old['files'])-set(w.files)-{'build-audit.json'}) if old else []
            audit={'withdrawn_tids':sorted(withdrawn_ids),'removed_files':removed_files,'previous_generation':old_path.name if old_path else None,
                'rendered_html_files':w.rendered_html,'changed_files':w.changed,'reused_files':w.reused,'verification_kind':'offline_metadata_model' if model_json else 'offline_public_metadata_generation','coverage':coverage}
            durable_write(stage/'build-audit.json',canonical_json(audit)); w.files['build-audit.json']=audit_file(stage,'build-audit.json','build_audit')
            manifest={'format_version':1,**metadata,'policy':policy,'topic_count':count,'files':w.files}; raw=canonical_json(manifest)
            generation_id=metadata['snapshot_at'].replace(':','').replace('-','')+'-'+sha256(raw)[:16]
            durable_write(stage/'manifest.json',raw); verify_generation(stage)
            for folder in sorted((p for p in stage.rglob('*') if p.is_dir()),key=lambda p:len(p.parts),reverse=True): fsync_dir(folder)
            fsync_dir(stage); destination=generations/generation_id
            if destination.exists():
                if (destination/'manifest.json').read_bytes()!=raw: raise InvalidSnapshot('generation ID collision')
                verify_generation(destination)
            else: os.replace(stage,destination); fsync_dir(generations)
            if publish:
                public_permissions(output,destination)
                if old_path and old_path!=destination: atomic_link(output,'previous',old_path)
                atomic_link(output,'current',destination)
            return {'generation':generation_id,'generation_path':str(destination),'topic_count':count,'published':publish,**audit}
        finally:
            if db: db.close()
            if stage.exists(): shutil.rmtree(stage)

def activate(output,generation_id,expected_current=None):
    """The caller must enforce current publication permissions around this atomic step.

    expected_current is the build result's previous_generation (None for first
    installation). A concurrent publication causes refusal, never stale replay.
    """
    if not re.fullmatch(r'[A-Za-z0-9-]+',generation_id): raise InvalidSnapshot('invalid generation ID')
    output=output.resolve()
    with (output/'.build.lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX); active,_=current_generation(output)
        if (active.name if active else None)!=expected_current: raise InvalidSnapshot('current generation changed after staging')
        target=output/'generations'/generation_id
        if target.is_symlink() or target.resolve().parent!=(output/'generations').resolve(): raise InvalidSnapshot('generation outside managed directory')
        verify_generation(target)
        audit=json.loads((target/'build-audit.json').read_bytes())
        if target!=active and audit.get('previous_generation')!=expected_current:
            raise InvalidSnapshot('staged generation was not built from expected current')
        public_permissions(output,target)
        if active and active!=target: atomic_link(output,'previous',active)
        atomic_link(output,'current',target)
        return {'generation':generation_id,'published':True}

def rollback(output):
    output=output.resolve()
    with (output/'.build.lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX); active,_=current_generation(output); previous=output/'previous'
        if not previous.is_symlink(): raise InvalidSnapshot('no previous generation')
        target=previous.resolve(strict=True)
        if target.parent!=(output/'generations').resolve(): raise InvalidSnapshot('previous outside managed generations')
        verify_generation(target)
        # A recovery command must not re-expose a topic missing from current.
        if active:
            active_db=sqlite_readonly(active/'state.sqlite'); target_db=sqlite_readonly(target/'state.sqlite')
            try:
                for row in target_db.execute('SELECT * FROM public_topics'):
                    now=active_db.execute('SELECT * FROM public_topics WHERE tid=?',(row['tid'],)).fetchone()
                    if not now or dict(row)!=dict(now):
                        raise InvalidSnapshot('rollback would restore withdrawn/changed metadata; re-export and stage current public metadata')
            finally: active_db.close(); target_db.close()
        public_permissions(output,target); atomic_link(output,'current',target)
        if active: atomic_link(output,'previous',active)
        return {'generation':target.name,'rolled_back':True}

def main():
    parser=argparse.ArgumentParser(description=__doc__); sub=parser.add_subparsers(dest='command',required=True)
    run=sub.add_parser('build'); run.add_argument('--input',type=Path,required=True); run.add_argument('--output',type=Path,required=True)
    run.add_argument('--page-size',type=int,default=100); run.add_argument('--author-page-size',type=int,default=100); run.add_argument('--latest-size',type=int,default=50)
    run.add_argument('--allow-empty',action='store_true'); run.add_argument('--model-json',action='store_true')
    run.add_argument('--stage-only',action='store_true')
    verify=sub.add_parser('verify'); verify.add_argument('--generation',type=Path,required=True)
    back=sub.add_parser('rollback'); back.add_argument('--output',type=Path,required=True)
    activate_parser=sub.add_parser('activate'); activate_parser.add_argument('--output',type=Path,required=True)
    activate_parser.add_argument('--generation-id',required=True); activate_parser.add_argument('--expected-current')
    args=parser.parse_args()
    try:
        if args.command=='build': result=build(args.input,args.output,page_size=args.page_size,author_page_size=args.author_page_size,latest_size=args.latest_size,allow_empty=args.allow_empty,model_json=args.model_json,publish=not args.stage_only)
        elif args.command=='verify':
            m=verify_generation(args.generation); result={'verified':True,'files':len(m['files']),'topic_count':m['topic_count']}
        elif args.command=='activate': result=activate(args.output,args.generation_id,args.expected_current)
        else: result=rollback(args.output)
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
    except (InvalidSnapshot,OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
        print('SEO directory refused: '+str(exc),file=sys.stderr); return 1
    return 0

if __name__=='__main__': sys.exit(main())
