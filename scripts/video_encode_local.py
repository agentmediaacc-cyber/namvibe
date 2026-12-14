"""Offline encoder: one video at a time, no network inputs."""
import argparse, subprocess, pathlib, json, os
FF='/usr/local/bin/ffmpeg'
def encode(source, dest):
    source=pathlib.Path(source).resolve(strict=True)
    dest=pathlib.Path(dest).resolve()
    dest.mkdir(mode=0o700,parents=True,exist_ok=True)
    probe=subprocess.check_output(['/usr/local/bin/ffprobe','-v','error','-protocol_whitelist','file,pipe','-select_streams','v:0','-show_entries','stream=width,height:format=duration','-of','json',str(source)],timeout=20)
    meta=json.loads(probe); stream=meta['streams'][0]
    if float(meta['format']['duration'])>600 or stream['width']*stream['height']>3840*2160: raise ValueError('Video exceeds processing limits')
    result={}
    for size in (360,480,720):
        if min(stream['width'],stream['height'])<size: continue
        out=dest/f'{size}.mp4'; tmp=dest/f'{size}.tmp.mp4'
        subprocess.run([FF,'-nostdin','-v','error','-y','-protocol_whitelist','file,pipe','-threads','1','-i',str(source),'-map','0:v:0','-map','0:a?','-vf',f'scale={size}:{size}:force_original_aspect_ratio=decrease:force_divisible_by=2' if stream['width']==stream['height'] else (f'scale=-2:{size}' if stream['width']>stream['height'] else f'scale={size}:-2'),'-c:v','libx264','-threads','1','-preset','veryfast','-crf','25','-c:a','aac','-b:a','96k','-map_metadata','-1','-movflags','+faststart',str(tmp)],check=True,timeout=900)
        os.replace(tmp,out);result[str(size)]=out.name
    return result
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source');p.add_argument('destination');a=p.parse_args();print(json.dumps(encode(a.source,a.destination)))
