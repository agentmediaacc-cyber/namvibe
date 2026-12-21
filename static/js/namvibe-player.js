(function () {
  'use strict';
  var players = new Map(), muted = true;
  try { muted = localStorage.getItem('nv-video-muted') !== 'false'; } catch (_) {}
  function button(label, glyph, fn) {
    var b=document.createElement('button'); b.type='button'; b.className='nv-video-button';
    b.setAttribute('aria-label',label); b.title=label; b.textContent=glyph; b.addEventListener('click',fn); return b;
  }
  // Start one nearby feed video before it reaches the autoplay threshold.
  var warmVideo = window.IntersectionObserver && new IntersectionObserver(function(entries) {
    entries.forEach(function (entry) {
      if (!entry.isIntersecting || document.hidden || document.querySelector('dialog[open]')) return;
      warmVideo.unobserve(entry.target);
      if (entry.target.preload === 'none' && !navigator.connection?.saveData)
        entry.target.preload = 'metadata';
    });
  }, {rootMargin:'0px 0px 180px 0px'});
  function setup(v) {
    if(players.has(v)) return;
    const src = v.getAttribute('src') || '';
    if (/^\/posts\/attachment\/\d+\/[a-zA-Z0-9_.-]+$/.test(src) &&
        (matchMedia('(max-width: 760px)').matches || navigator.connection?.saveData ||
        ['slow-2g','2g','3g'].includes(navigator.connection?.effectiveType))) {
      v.src = src + '?display=lite';
    }
    if (warmVideo) warmVideo.observe(v);
    var card=v.closest('.post-card'), frame=document.createElement('div');
    frame.className='nv-video-frame nv-portrait'; v.before(frame); frame.append(v);
    v.controls=false; v.playsInline=true; v.muted=muted; v.loop=true;
    v.setAttribute('controlslist','nodownload noplaybackrate noremoteplayback');
    v.disablePictureInPicture=true; v.disableRemotePlayback=true;
    v.addEventListener('contextmenu',function(e){e.preventDefault();});
    var p={manual:false}; players.set(v,p);
    var brand=document.createElement('span'); brand.className='nv-video-brand'; brand.innerHTML='<svg viewBox="0 0 25 20" width="25" height="20" fill="none" aria-hidden="true"><path d="M2 10h5l3-7 5 14 3-7h5" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5"/></svg>NamVibe'; frame.append(brand);
    var bar=document.createElement('div'); bar.className='nv-video-bar'; frame.append(bar);
    function toggle(){if(v.error){v.load();status.textContent='Retrying…';}p.manual=!v.paused; v.dataset.manualPause=p.manual?'1':'0'; if(v.paused){p.manual=false;v.play().catch(function(){});}else v.pause();}
    var play=button('Play video','▶',toggle); bar.append(play);
    var center=button('Play video','▶',toggle);center.classList.add('nv-video-center');frame.append(center);
    var status=document.createElement('span');status.className='nv-video-status';status.setAttribute('role','status');frame.append(status);
    var time=document.createElement('span');time.className='nv-video-time';time.textContent='0:00';
    v.addEventListener('waiting',function(){status.textContent='Buffering…';});
    v.addEventListener('playing',function(){status.textContent='';});
    v.addEventListener('error',function(){status.textContent='Video unavailable · Tap play to retry';center.hidden=false;});
    var tapTimer; v.addEventListener('click',function(){if(tapTimer){clearTimeout(tapTimer);tapTimer=null;return;}tapTimer=setTimeout(function(){tapTimer=null;toggle();},260);});
    v.addEventListener('play',function(){play.textContent='Ⅱ';play.setAttribute('aria-label','Pause video');center.hidden=true;players.forEach(function(_,other){if(other!==v)other.pause();});});
    v.addEventListener('pause',function(){play.textContent='▶';play.setAttribute('aria-label','Play video');center.hidden=false;});
    var seek=document.createElement('input');seek.type='range';seek.min=0;seek.max=1000;seek.value=0;seek.setAttribute('aria-label','Video progress');bar.append(seek);bar.append(time);
    v.addEventListener('timeupdate',function(){if(Number.isFinite(v.duration))seek.value=1000*v.currentTime/v.duration;var t=Math.floor(v.currentTime||0);time.textContent=Math.floor(t/60)+':'+String(t%60).padStart(2,'0');});
    seek.addEventListener('input',function(){if(v.duration)v.currentTime=v.duration*seek.value/1000;});
    var sound=button('Toggle sound',v.muted?'🔇':'🔊',function(){muted=!v.muted;try{localStorage.setItem('nv-video-muted',String(muted));}catch(_){}players.forEach(function(_,other){other.muted=muted;});});
    v.addEventListener('volumechange',function(){sound.textContent=v.muted?'🔇':'🔊';});bar.append(sound);
    var actions=card&&card.querySelector('.post-card__actions');
    if(actions)v.addEventListener('dblclick',function(){var like=actions.querySelector('[onclick*="toggleLike"]');if(like&&!like.classList.contains('post-action--active'))like.click();});
    function closeExpanded(){
      frame.classList.remove('nv-portrait-expanded');
      document.documentElement.classList.remove('nv-portrait-watching');
      full.setAttribute('aria-label','Full screen');full.title='Full screen';
    }
    function expandInline(){
      frame.classList.add('nv-portrait-expanded');
      document.documentElement.classList.add('nv-portrait-watching');
      full.setAttribute('aria-label','Exit full screen');full.title='Exit full screen';
    }
    var orientationLocked=false;
    var full=button('Full screen','⛶',async function(){
      if(frame.classList.contains('nv-portrait-expanded')){closeExpanded();return;}
      if(document.fullscreenElement){await document.exitFullscreen().catch(function(){});return;}
      if(!frame.requestFullscreen){expandInline();return;}
      try{
        await frame.requestFullscreen();
        full.setAttribute('aria-label','Exit full screen');full.title='Exit full screen';
        if(screen.orientation?.lock){try{await screen.orientation.lock('portrait');orientationLocked=true;}catch(_){}}
      }catch(_){expandInline();}
    });bar.append(full);
    p.onFullscreenChange=function(){
      if(document.fullscreenElement!==frame && !frame.classList.contains('nv-portrait-expanded')){
        if(orientationLocked){try{screen.orientation.unlock();}catch(_){} orientationLocked=false;}
        full.setAttribute('aria-label','Full screen');full.title='Full screen';
      }
    };
    frame.addEventListener('keydown',function(e){if(e.key==='Escape'&&frame.classList.contains('nv-portrait-expanded'))closeExpanded();});
    // Do not switch the layout to the source's dimensions on loadedmetadata.
    // All source ratios play within the same portrait viewport.
    function clock(t){t=Math.floor(t||0);return Math.floor(t/60)+':'+String(t%60).padStart(2,'0');}
    function updateTime(){time.textContent=clock(v.currentTime)+' / '+(Number.isFinite(v.duration)?clock(v.duration):'–:––');seek.style.setProperty('--nv-progress',(Number.isFinite(v.duration)&&v.duration>0?100*v.currentTime/v.duration:0)+'%');}
    v.addEventListener('timeupdate',updateTime);v.addEventListener('loadedmetadata',updateTime);
    var icons={play:'<path d="m9 5 12 7-12 7z" fill="currentColor" stroke="none"/>',pause:'<path d="M9 5v14M15 5v14" stroke-width="3"/>',mute:'<path d="M3 9h4l5-4v14l-5-4H3zM16 9l5 6m0-6-5 6"/>',sound:'<path d="M3 9h4l5-4v14l-5-4H3zM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14"/>',full:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/>'};
    function draw(b,key){b.innerHTML='<svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+icons[key]+'</svg>';}
    function refresh(){draw(play,v.paused?'play':'pause');draw(center,'play');draw(sound,v.muted?'mute':'sound');sound.setAttribute('aria-label',v.muted?'Unmute video':'Mute video');}
    if (card && card.classList.contains('homepage-post-card')) {
      frame.classList.add('nv-wave-player');
      const skip = seconds => {
        if (!Number.isFinite(v.duration)) return;
        v.currentTime = Math.max(0, Math.min(v.duration - 0.05, v.currentTime + seconds));
        updateTime();
      };
      for (const direction of [-1,1]) {
        const control = button(direction<0?'Back 10 seconds':'Forward 10 seconds','',()=>skip(direction*10));
        control.classList.add('nv-skip');
        control.innerHTML='<svg aria-hidden="true" viewBox="0 0 28 28" width="27" height="27"><path transform="'+(direction<0?'':'translate(28 0) scale(-1 1)')+'" d="M4 4v7h7M4 11A11 11 0 1 1 4 19" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><text x="14" y="18" text-anchor="middle" fill="currentColor" font-weight="700" font-size="10">10</text></svg>';
        bar.insertBefore(control, sound);
      }
      frame.tabIndex=0;
      frame.setAttribute('role','group');
      frame.setAttribute('aria-label','NamVibe video. Space to play or pause, arrow keys to skip, M for sound.');
      frame.addEventListener('keydown', e=>{
        if(e.target!==frame || e.altKey || e.ctrlKey || e.metaKey)return;
        if(e.key==='ArrowLeft')skip(-10);
        else if(e.key==='ArrowRight')skip(10);
        else if(e.key===' ')toggle();
        else if(e.key.toLowerCase()==='m')sound.click();
        else return;
        e.preventDefault();
      });
      v.addEventListener('timeupdate',()=>seek.setAttribute('aria-valuetext',time.textContent));
      v.addEventListener('pause',()=>{if(!v.error)status.textContent='';});
    }
    var settings=document.createElement('details');settings.className='nv-video-settings';
    var summary=document.createElement('summary');summary.setAttribute('aria-label','Playback settings');summary.textContent='⚙';settings.append(summary);
    var panel=document.createElement('div');panel.className='nv-video-settings-panel';
    var label=document.createElement('label');label.textContent='Playback speed';var speed=document.createElement('select');speed.setAttribute('aria-label','Playback speed');
    [0.5,0.75,1,1.25,1.5,2].forEach(function(rate){var o=document.createElement('option');o.value=rate;o.textContent=rate===1?'Normal':rate+'×';speed.append(o);});speed.value='1';speed.addEventListener('change',function(){v.playbackRate=Number(speed.value);settings.open=false;});label.append(speed);panel.append(label);settings.append(panel);if(!frame.classList.contains('nv-wave-player'))bar.insertBefore(settings,full);
    var preview=document.createElement('output');preview.className='nv-seek-preview';preview.hidden=true;frame.append(preview);
    function showPreview(e){if(!Number.isFinite(v.duration))return;var r=seek.getBoundingClientRect(),f=Math.max(0,Math.min(1,(e.clientX-r.left)/r.width));preview.textContent=clock(f*v.duration);preview.style.left=Math.max(35,Math.min(frame.clientWidth-35,e.clientX-frame.getBoundingClientRect().left))+'px';preview.hidden=false;}
    seek.addEventListener('pointermove',showPreview);seek.addEventListener('pointerleave',function(){preview.hidden=true;});seek.addEventListener('pointerup',function(){preview.hidden=true;});
    ['waiting','stalled'].forEach(function(event){v.addEventListener(event,function(){if(!v.paused)frame.classList.add('nv-buffering');});});
    ['playing','canplay','pause','error'].forEach(function(event){v.addEventListener(event,function(){frame.classList.remove('nv-buffering');});});
    draw(full,'full');refresh();['play','pause','volumechange'].forEach(function(event){v.addEventListener(event,refresh);});
    var timer;
    function reveal(){frame.classList.remove('nv-controls-idle');clearTimeout(timer);if(!v.paused)timer=setTimeout(function(){if(!frame.matches(':focus-within'))frame.classList.add('nv-controls-idle');},3000);}
    ['pointermove','pointerdown','focusin'].forEach(function(event){frame.addEventListener(event,reveal);});
    v.addEventListener('play',reveal);v.addEventListener('pause',function(){clearTimeout(timer);frame.classList.remove('nv-controls-idle');});
    v.addEventListener('play',function(){frame.classList.add('nv-playing');});
    v.addEventListener('pause',function(){frame.classList.remove('nv-playing');});

  }
  document.addEventListener('fullscreenchange',function(){players.forEach(function(p){p.onFullscreenChange?.();});});
  function scan(){players.forEach(function(_,v){if(!v.isConnected){players.delete(v);if(!document.querySelector('.nv-portrait-expanded'))document.documentElement.classList.remove('nv-portrait-watching');}});document.querySelectorAll('[data-feed-video]').forEach(setup);}
  scan();new MutationObserver(scan).observe(document.body,{childList:true,subtree:true});

})();
