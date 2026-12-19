(() => {
  const $ = id => document.getElementById(id)
  const photos = [
    ['hood.jpg', 'Lain in a bear hood', 'Anmo Sugoi', 'https://anmosugoi.com/serial-experiments-lain-se-estrena-una-exhibicion-virtual/'],
    ['wired.webp', 'Lain at her computer', 'GONKBONK', 'https://gonkbonk.com/articles/serial-experiments-lain-a-cyberpunk-masterpiece'],
    ['navi.jpg', 'Lain connected to her Navi', 'Apple TV', 'https://tv.apple.com/ca/episode/infornography/umc.cmc.ygutb970w6fmdu6cyjgovcp7?showId=umc.cmc.nonr8nhvj1rkn70y68ew0co4'],
    ['lain-wires.jpg', 'Lain and the wires', 'S John', 'https://sjohnru.wordpress.com/software/software-torrent-tips/serial-experiments-lain-1998-ep-12-lain-n-wires/'],
    ['eyes.webp', 'Lain Iwakura', 'Top Level Canon', 'https://www.toplevelcanon.com/reviews/5qjx8j2bopabzgwiikv9gpa01wh0an'],
    ['wires.jpg', 'Power lines', 'S John', 'https://sjohnru.wordpress.com/software/software-torrent-tips/serial-experiments-lain-1998-ep-12-wires/'],
    ['street.jpg', 'Suburban street at dusk', 'Maid Spin', 'https://www.iklone.org/post/tokyos-urban-planning'],
  ]
  let index = 0
  const gallery=$('gallery')
  function frame(change) {
    index=(index+photos.length+change)%photos.length
    const [file,alt,credit,url]=photos[index]
    for(const id of ['portrait','photo']){
      $(id).src='/images/'+file
      $(id).alt=alt
    }
    $('credit').textContent='Source · '+credit
    $('credit').href=url
    $('frame').textContent='[ 0'+(index+1)+' / 0'+photos.length+' ]'
  }
  $('nextPic').onclick=$('forwardPic').onclick=()=>frame(1)
  $('prevPic').onclick=$('backPic').onclick=()=>frame(-1)
  $('camera').onclick=$('galleryButton').onclick=$('credits').onclick=()=>{
    frame(0)
    gallery.showModal()
  }
  $('dismiss').onclick=()=>gallery.close()
  gallery.addEventListener('keydown',e=>{
    if(e.key==='ArrowLeft') frame(-1)
    if(e.key==='ArrowRight') frame(1)
  })
  gallery.addEventListener('click',e=>{if(e.target===gallery) gallery.close()})

  const time=new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',second:'2-digit'})
  const tick=()=>$('clock').textContent=time.format(Date.now())
  tick()
  setInterval(tick,1000)
  const views=Number(localStorage.getItem('visits')||0)+1
  localStorage.setItem('visits',String(views))
  $('visits').textContent=String(views).padStart(6,'0')
  const repeat=$('scrolltext').cloneNode(true)
  repeat.removeAttribute('id')
  repeat.setAttribute('aria-hidden','true')
  $('scrolltext').after(repeat)
  for(let i=0;i<19;i++) $('eq').append(document.createElement('i'))
  const skies=[$('sky'),$('skyRight')].map(canvas=>canvas.getContext('2d'))
  const dust=$('dust').getContext('2d')
  const colors=['#fab0dc','#afc5ff','#c7ff90','#f1caff','#8bfff5']
  const random=n=>Math.random()*n
  const stars=Array.from({length:84},()=>({x:Math.random(),y:Math.random(),r:1+random(2),p:random(30)}))
  let w=0,h=0,margin=0,particles=[],animation,enabled=false
  let lastFrame=0,lastBurst=0
  function resize(){
    w=window.innerWidth
    h=window.innerHeight
    margin=Math.max(0,Math.floor((w-1120)/2))
    for(const c of [...skies,dust]){
      c.canvas.width=c===dust?w:margin
      c.canvas.height=h
    }
  }
  function sprinkle(x,y){
    for(let i=0;i<18;i++) particles.push({
      x,y,dx:(random(2)-1)*4,dy:random(6)-4,
      r:random(4)+2,age:0,col:colors[Math.floor(random(colors.length))],heart:i%3===0
    })
    if(particles.length>110) particles.splice(0,particles.length-110)
  }
  function star(c,x,y,r){
    c.fillRect(x-r,y,r*2+1,1)
    c.fillRect(x,y-r,1,r*2+1)
    if(r>2)c.fillRect(x-1,y-1,3,3)
  }
  // A miniature 3D wireframe display, drawn independently of the stills.
  const orbit=$('orbit').getContext('2d')
  const vertices=Array.from({length:8},(_,i)=>[i&1?1:-1,i&2?1:-1,i&4?1:-1])
  let surge=0
  function drawOrbit(t){
    const c=orbit, a=t*.88+surge, b=.54*Math.sin(t*.68)
    surge*=.93
    c.clearRect(0,0,244,244)
    c.save()
    c.translate(122,122)
    const project=([x,y,z])=>{
      const u=x*Math.cos(a)-z*Math.sin(a),v=z*Math.cos(a)+x*Math.sin(a)
      const depth=v*Math.cos(b)+y*Math.sin(b),k=78/(4-depth)
      return [u*k,(y*Math.cos(b)-v*Math.sin(b))*k,depth]
    }
    c.lineWidth=2
    c.strokeStyle='#c9fdff'
    c.setLineDash([4,6])
    c.beginPath()
    c.arc(0,0,99,t,t+5.7)
    c.stroke()
    c.setLineDash([])
    for(let i=0;i<3;i++){
      c.save()
      c.rotate(t*.29+i*Math.PI/3)
      c.strokeStyle=colors[i]
      c.beginPath()
      c.ellipse(0,0,104,46,0,0,Math.PI*2)
      c.globalAlpha=.75
      c.stroke()
      c.fillStyle='#fcfffc'
      const v=t*1.65+i*2.3
      star(c,104*Math.cos(v),46*Math.sin(v),7)
      c.restore()
    }
    const projected=vertices.map(([x,y,z])=>project([x*1.64,y*1.64,z*1.64]))
    for(let i=0;i<8;i++){
      const [x,y,d]=projected[i]
      for(const mask of [1,2,4]){
        if(i&mask)continue
        const [u,v,z]=projected[i|mask]
        c.globalAlpha=Math.max(.36,.8+(z+d)*.06)
        c.strokeStyle=d>0?'#9effff':'#ff9de8'
        c.lineWidth=2.3
        c.beginPath()
        c.moveTo(x,y)
        c.lineTo(u,v)
        c.stroke()
      }
      c.fillStyle='#ecffe9'
      c.fillRect(x-3,y-3,6,6)
    }
    c.restore()
  }
  function rain(sky,side,t){
    if(margin<50)return
    sky.font='13px monospace'
    const glyphs='01レイン接続電脳通信ワイヤードあいうえお'
    for(let k=0;k<Math.min(8,Math.floor(margin/34));k++){
      const x=side===0?9+k*34:margin-22-k*34
      const step=Math.floor(t*(3+k%3)+k*9)+side*29
      for(let n=0;n<9;n++){
        const y=((step-n)*17)%(h+170)
        sky.globalAlpha=.52*(1-n/9)
        sky.fillStyle=n===0?'#ffffef':colors[(k+side)%5]
        sky.fillText(glyphs[(n*7+step+k)%glyphs.length],x,y)
      }
    }
    for(let k=side;k<4;k+=2){
      const u=(t*.17+k*.31)%1
      if(u>.28)continue
      const x=margin*(1-u*3),y=h*(.14+.2*k+u)
      sky.strokeStyle=colors[k]
      sky.globalAlpha=.7*Math.sin(u*11)
      sky.beginPath()
      sky.moveTo(x,y)
      sky.lineTo(x+24,y-20)
      sky.stroke()
      sky.fillStyle='white'
      star(sky,x,y,3)
    }
  }
  document.addEventListener('tune',event=>{
    surge=2.6
    document.querySelector('.layer code').textContent='LAYER_'+String(event.detail).padStart(2,'0')
    const target=$('panel')
    target.classList.remove('tuned')
    requestAnimationFrame(()=>requestAnimationFrame(()=>target.classList.add('tuned')))
  })
  const toys=['planet','dvd','ufo','angel','electric','pc'].map(name=>$(name).getContext('2d'))
  const visible=new Set()
  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries){
      if(entry.isIntersecting)visible.add(entry.target)
      else visible.delete(entry.target)
    }
  })
  // On small screens all six toys sit together below the build history.
  observer.observe(orbit.canvas)
  observer.observe(toys[0].canvas)
  const pixel=(c,rows,x,y,s,palette)=>{
    for(let j=0;j<rows.length;j++)for(let i=0;i<rows[j].length;i++){
      const color=palette[rows[j][i]]
      if(color){c.fillStyle=color;c.fillRect(x+i*s,y+j*s,s,s)}
    }
  }
  function drawToys(t){
    const wave=Math.sin(t*3),flip=Math.floor(t*3)%2
    for(const c of toys){
      const scale=c.canvas.width/150
      c.setTransform(scale,0,0,scale,0,0)
      c.clearRect(0,0,150,150)
      c.textAlign='center'
      c.font='bold 12px monospace'
    }
    const rect=(c,col,x,y,w,h)=>{c.fillStyle=col;c.fillRect(x,y,w,h)}
    const ball=(c,col,x,y,r)=>{c.fillStyle=col;c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fill()}
    const sheen=(c,x,y,r,colors)=>{
      const g=c.createRadialGradient(x-r*.42,y-r*.48,1,x,y,r)
      colors.forEach((col,k)=>g.addColorStop(k/(colors.length-1),col))
      return g
    }
    const [planet,dvd,ufo,angel,electric,pc]=toys
    // A spinning, banded ring planet.
    planet.save()
    planet.translate(75,72+wave*5)
    planet.rotate(-.38+.12*Math.sin(t))
    for(let front=0;front<2;front++){
      if(front) {
        ball(planet,sheen(planet,0,0,42,['white','#9ceafa','#9177e6','#84378e','#291051']),0,0,42)
        planet.save()
        planet.clip()
        for(let y=-40;y<44;y+=6){
          rect(planet,'#ffb0ed50',-44,y,88,2)
          rect(planet,'#ffedff88',(t*20+y*19)%100-48,y,8,2)
        }
        planet.restore()
      }
      for(let i=0;i<3;i++){
        planet.beginPath()
        planet.ellipse(0,0,55+i*7,14+i*3,0,front?0:Math.PI,front?Math.PI:2*Math.PI)
        planet.lineWidth=i===1?5:1.5
        planet.strokeStyle=['#ffe3fd','#e99ec7','#fff9d3'][i]
        planet.stroke()
      }
    }
    ball(planet,'#def9ff',58*Math.cos(t),45*Math.sin(t),6)
    planet.restore()
    const bounce=(v,length)=>Math.abs((v%(2*length))-length)
    const tx=33+bounce(t*46,84),ty=20+bounce(t*36,106)
    dvd.strokeStyle='#ae90da8c'
    dvd.setLineDash([3,4]);dvd.strokeRect(1,1,148,148)
    function video(x,y,color){
      dvd.save()
      dvd.translate(x,y);dvd.transform(1,0,-.24,1,0,0)
      dvd.fillStyle=color
      dvd.font='900 24px Arial'
      dvd.fillText('DVD',0,0)
      dvd.beginPath();dvd.ellipse(0,6,29,4,0,0,Math.PI*2);dvd.fill()
      rect(dvd,'#1c0b31',-6,5,12,2)
      dvd.font='bold 8px monospace';dvd.fillText('V I D E O',0,19)
      dvd.restore()
    }
    video(tx+2,ty+2,'#0d0223')
    video(tx,ty,colors[(Math.floor(t*46/84)+Math.floor(t*36/106))%5])
    // Little green visitors borrowing a desktop.
    ufo.save()
    ufo.translate(wave*8,3*Math.sin(t*4))
    const beam=ufo.createLinearGradient(0,45,0,138)
    beam.addColorStop(0,'#c2ffb2ee');beam.addColorStop(1,'#91ff9000')
    ufo.fillStyle=beam
    ufo.beginPath();ufo.moveTo(62,41);ufo.lineTo(20,143);ufo.lineTo(130,143);ufo.lineTo(88,41);ufo.fill()
    pixel(ufo,['.....ccccc.....','....caacaac....','...cacacacac...','..ccccccccccc..','.wwwwwwwwwwwww.','wmmhmmhmmhmmhmw','..bbbbbbbbbbb..','....mmmmmmm....'],23,5,7,
      {c:'#a1f3fb',a:'#324073',w:'#ffeefe',m:'#9581e7',h:flip?'#ff82c8':'#cdff69',b:'#43316d'})
    for(let i=0;i<5;i++)star(ufo,42+i*15,135-(i*13+t*28)%72,2)
    const by=122-(t*16)%56
    pixel(ufo,['.wwwww.','.wbbbw.','.wbhbw.','.wwwww.','..www..','wwwwwww'],61,by,4,{w:'#d4c3ff',b:'#17093c',h:'#a1fb76'})
    ufo.restore()
    // A pair of flapping pixel wings.
    angel.save();angel.translate(75,68+5*wave)
    for(let sign of [-1,1]){
      angel.save();angel.scale(sign,1);angel.translate(24,0);angel.rotate(-.32+.32*Math.sin(t*5))
      pixel(angel,['.......ww','.....wwww','..wwwwww.','wwwwwwb.w','wwwwwbww.','.wwwbww..','..wbww...','..bww....'],0,-29,5,{w:'#fff5fc',b:'#a5baff'})
      angel.restore()
    }
    angel.scale(1+.08*wave,1+.08*wave)
    pixel(angel,['..ppp...ppp..','.ppppp.ppppp.','ppwwppppppppd','pwwpppppppppd','pwppppppppppd','pppppppppppdd','.pppppppppdd.','..pppppppdd..','...pppppdd...','....pppdd....','.....pdd.....','......d......'],-32,-27,5,{p:'#ff6dbd',w:'#fff7e1',d:'#aa3186'})
    angel.strokeStyle='#ffed84';angel.lineWidth=3;angel.beginPath();angel.ellipse(0,-43,24,5,0,0,Math.PI*2);angel.stroke()
    angel.fillStyle='white';angel.fillText('♥ L O V E ♥',0,56)
    angel.restore()
    // Old-school demo scene sine-wave lettering.
    electric.font='italic 900 27px serif'
    ;[...'WIRED'].forEach((char,i)=>{
      const y=78+Math.sin(t*3+i*.9)*19
      for(let k=6;k>=0;k--){
        electric.fillStyle=k?'#5a276f':colors[(i+Math.floor(t))%5]
        electric.fillText(char,23+i*26+k/2,y+k)
      }
    })
    for(let i=0;i<25;i++){
      const height=6+Math.abs(Math.sin(t*3+i*.4)*Math.cos(t*1.3+i*.23))*29
      for(let n=0;n<height;n+=5)rect(electric,n>23?'#fa76db':n>13?'#ffdf81':'#96f2dc',13+i*5,135-n,4,3)
    }
    // A pixel CRT with scrolling messages and a sleepy face.
    pc.save();pc.translate(0,4*Math.sin(t*2))
    rect(pc,'#3d285e',24,22,105,80);rect(pc,'#c6b6f9',19,18,105,80)
    rect(pc,'#f7e6fc',19,18,105,4);rect(pc,'#322555',27,26,89,60);rect(pc,'#081422',30,30,83,53)
    rect(pc,'#9b82bd',56,98,33,12);rect(pc,'#dfceff',37,109,72,7)
    rect(pc,flip?'#8deb85':'#108b65',102,90,12,4)
    pc.font='bold 18px monospace';pc.fillStyle='#c3ff7a'
    pc.fillText(t%4<.35?'(-.-)':'(^.^)',72,55)
    pc.font='11px monospace';pc.fillText(['WANNA','CONNECT?','> YES_'][Math.floor(t*.8)%3],72,73)
    rect(pc,'#abffff38',30,30+(t*19)%52,82,2)
    pc.restore()
    for(const c of [pc,angel,planet,electric,ufo]){
      c.fillStyle=colors[Math.floor(t*1.5)%5]
      star(c,14,24,Math.round(3+wave*2));star(c,130,107,Math.round(3-wave*2))
    }
  }
  let popupTimer
  function clearPopups(){$('cascade').replaceChildren();clearTimeout(popupTimer)}
  $('chaos').onclick=()=>{
    clearPopups()
    if(!enabled){$('catmsg').textContent='FX OFF. cat asleep.';return}
    surge=13
    const phrases=['You are now extremely online.','Someone let the cat into the server.','Downloading more RAM…','Please insert floppy disk 97 of 98.','Your computer wants a hug.','Task failed successfully.','Let’s all love Lain!']
    const steps=w<600?7:14
    for(let i=0;i<steps;i++){
      const box=document.createElement('div')
      box.className='prank'
      box.innerHTML='<b>navi.exe ✧ '+String(i+1).padStart(2,'0')+'</b><p>'+phrases[i%phrases.length]+'</p><span>OK</span>'
      $('cascade').append(box)
      const x=(w-250)*(.03+.93*i/(steps-1)),y=(h-136)*(.15+.66*i/(steps-1))
      const place='translate('+x+'px,'+y+'px)'
      box.animate([{transform:place+' scale(.4)',opacity:0},{transform:place,opacity:1,offset:.04},
        {transform:place,opacity:1,offset:.7},{transform:place+' translateY(150px) rotate('+(i%2?26:-26)+'deg)',opacity:0}],{duration:2600,delay:i*86,fill:'both'})
    }
    for(let i=0;i<10;i++)sprinkle(random(w),random(h))
    popupTimer=setTimeout(clearPopups,4300)
  }
  document.addEventListener('keydown',e=>{if(e.key==='Escape')clearPopups()})
  function drawMargins(t){
    for(const [side,sky] of skies.entries()){
      sky.clearRect(0,0,margin,h)
      rain(sky,side,t)
      for(let i=side;i<stars.length;i+=2){
        const s=stars[i]
        const x=Math.floor(s.x*margin),y=Math.floor((s.y*h-t*(4+s.r)+h*500)%h)
        sky.fillStyle=s.r>2?'#ffd4ff':'#c8bbff'
        sky.globalAlpha=.52+.43*Math.sin(s.p+t*2)
        star(sky,x,y,Math.round(s.r))
      }
      // Oscillating cables and pulses stay in the wallpaper margins.
      sky.save()
      if(side){sky.translate(margin,0);sky.scale(-1,1)}
      for(let k=0;k<5;k++) {
        const point=u=>[Math.floor(margin*(.2+.15*k)+Math.sin(6*u+t*.42+k)*17),Math.floor(h*u)]
        sky.beginPath()
        for(let j=0;j<=56;j++)sky.lineTo(...point(j/56))
        sky.globalAlpha=.28
        sky.strokeStyle=colors[k]
        sky.stroke()
        const [x,y]=point((t*.1+k*.24+side*.2)%1)
        sky.globalAlpha=.93
        sky.fillStyle=colors[k]
        star(sky,x,y,4)
      }
      sky.restore()
    }
  }
  function draw(now){
    animation=requestAnimationFrame(draw)
    // Pixel decorations run at 15 fps. Never measure layout in the frame loop.
    if(now-lastFrame>=65){
      lastFrame=now
      const t=now/1000
      if(visible.has(orbit.canvas))drawOrbit(t)
      if(visible.has(toys[0].canvas))drawToys(t)
      if(margin)drawMargins(t)
    }
    // The click effects need the full screen only during a short burst.
    if(!particles.length || now-lastBurst<32)return
    lastBurst=now
    dust.clearRect(0,0,w,h)
    particles=particles.filter(p=>p.age<23)
    for(const p of particles){
      p.age++;p.x+=p.dx;p.y+=p.dy;p.dy+=.1
      dust.globalAlpha=1-p.age/23
      dust.fillStyle=p.col
      if(p.heart){dust.font='bold 16px monospace';dust.fillText('♥',p.x,p.y)}
      else star(dust,Math.floor(p.x),Math.floor(p.y),Math.ceil(p.r*(1-p.age/23)))
    }
  }
  function setMotion(on){
    enabled=on
    document.documentElement.classList.toggle('quiet',!on)
    $('motion').setAttribute('aria-pressed',String(on))
    $('motion').textContent=on?'FX ON':'FX OFF'
    cancelAnimationFrame(animation)
    if(on) animation=requestAnimationFrame(draw)
    else {
      particles=[]
      clearPopups()
      drawToys(.75)
      drawOrbit(.75)
      document.getAnimations().forEach(a=>a.cancel())
      for(const c of [...skies,dust])c.clearRect(0,0,c.canvas.width,h)
    }
  }
  window.addEventListener('resize',resize)
  resize()
  const reduced=matchMedia('(prefers-reduced-motion: reduce)')
  const pref=localStorage.getItem('wiredMotion')
  setMotion(pref===null?!reduced.matches:pref==='on')
  $('motion').onclick=()=>{
    setMotion(!enabled)
    localStorage.setItem('wiredMotion',enabled?'on':'off')
  }
  document.addEventListener('pointerdown',e=>{
    if(enabled) sprinkle(e.clientX,e.clientY)
  })
  const phrases=['meow.exe loaded!','i ate ur cache :3','purr request sent','let’s all love lain ♡','ฅ paws on the wired']
  let pets=0,reset
  $('neko').onclick=()=>{
    $('catmsg').textContent=phrases[pets++%phrases.length]
    $('neko').firstChild.textContent='ฅ^♥ﻌ♥^ฅ'
    $('neko').classList.add('excited')
    if(enabled) {
      surge=5.5
      for(let n=0;n<8;n++) sprinkle(w*(n+.5)/8,h*.18+random(h*.42))
    }
    clearTimeout(reset)
    reset=setTimeout(()=>{$('neko').classList.remove('excited');$('neko').firstChild.textContent='ฅ^•ﻌ•^ฅ'},1300)
  }
})()
