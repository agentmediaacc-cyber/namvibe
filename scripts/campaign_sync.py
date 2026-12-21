def sync_campaigns():
    import urllib.request, hashlib, os, json, base64, pathlib, shutil
    base=pathlib.Path('/data/marketing')
    try:
        for rel,(route,digest,size) in json.loads(base64.b64decode(os.environ['NV_CAMPAIGN_INDEX'])).items():
            slug,name=rel.split('/')
            assert slug in ('pink-friday','one-namibia') and name not in ('.','..')
            assert route in ('download.mp4','download-mobile.mp4','cover.jpg','credits.txt','thumbnail.jpg','lyrics.srt')
            dest=base/rel
            dest.parent.mkdir(parents=True,exist_ok=True)
            if dest.exists():
                with dest.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==digest
                continue
            tmp=dest.with_suffix(dest.suffix+'.part')
            if tmp.exists():tmp.unlink()
            assert shutil.disk_usage(base).free>size+24000000
            h=hashlib.sha256()
            with urllib.request.urlopen('https://www.namvibe.com/campaign/'+slug+'/'+route,timeout=60) as src,tmp.open('xb') as f:
                while block:=src.read(65536):
                    if f.tell()+len(block)>size:raise ValueError()
                    h.update(block)
                    f.write(block)
            assert h.hexdigest()==digest
            tmp.rename(dest)
        (base/'.complete').write_text('10')
        print('Campaign files verified',flush=True)
    except Exception as exc:
        print('Campaign transfer incomplete',type(exc).__name__,flush=True)
