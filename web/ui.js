const $ = id => document.getElementById(id)
const icons = {
  repo: '<path d="M5 18V5a2 2 0 0 1 2-2h12v18H7a2 2 0 0 1 0-4h12M9 7h5"/>',
  branch: '<circle cx="6" cy="5" r="2.6"/><circle cx="6" cy="19" r="2.6"/><circle cx="18" cy="6" r="2.6"/><path d="M6 8v8m12-7c0 6-9 3-10 8"/>',
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
  refresh: '<path d="M20 4v6h-6M4 20v-6h6M4.4 9a8 8 0 0 1 14-3l1.6 3M4 15l1.6 3a8 8 0 0 0 14-3"/>',
  windows: '<path stroke="none" fill="currentColor" d="M1 4 10.5 2.6v8.6H1zm11-1.6L23 1v10.2H12zm-11 10.3h9.5v8.7L1 20zm11 0h11V23l-11-1.5z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6.5V12l3.5 2"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  code: '<path d="m7 6-5 6 5 6m10-12 5 6-5 6M14 3l-4 18"/>',
  box: '<path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5"/>',
  archive: '<path d="M3 3h18v5H3zM5 8v12h14V8M10 12h4"/>',
  terminal: '<path d="m4 6 6 6-6 6m9 0h7"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.25"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  menu: '<path d="M3 5h18M3 12h18M3 19h18"/>',
  loader: '<path d="M12 3a9 9 0 1 1-9 9"/>',
}
const icon = name => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">'+icons[name]+'</svg>'
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon))
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
let repos=[], jobs=[], token, selected, activity=false, pending=false, timer
const inProgress = job => ['running','queued'].includes(job.status)
function elapsed(when) {
  const seconds=Math.max(0,Math.floor(Date.now()/1000)-when)
  if (seconds<60) return 'under 1 min'
  return Math.floor(seconds/60)+' min'
}
const chosenMode = () => $('code').checked ? ($('modules').checked ? 'both' : 'code') : ($('modules').checked ? 'modules' : '')
const size = bytes => bytes > 1048575 ? (bytes/1048576).toFixed(1)+' MB' : Math.ceil(bytes/1024)+' KB'
const fmt = new Intl.DateTimeFormat('en-GB',{day:'numeric', month:'short', hour:'2-digit', minute:'2-digit'})
function notify(message) {
  $('toast').textContent=message
  $('toast').hidden=false
  clearTimeout(timer)
  timer=setTimeout(()=>$('toast').hidden=true,4000)
}
function fail(error) {
  $('error').textContent=error.message
  $('error').hidden=false
}
async function request(path, options) {
  const res=await fetch(path,options)
  const data=await res.json()
  if (!res.ok) throw Error(data.error || 'Request failed')
  return data
}
function sidebar() {
  const q=$('search').value.trim().toLowerCase()
  $('count').textContent=repos.length
  const matching=repos.filter(r=>(r.id+' '+r.remote).toLowerCase().includes(q))
  $('repos').innerHTML=matching.map(r=>`<button class="repo ${!activity && selected?.id===r.id?'active':''}" data-id="${esc(r.id)}">
    ${icon('repo')}<span>${esc(r.name)}</span><small>${esc(r.branch)}</small></button>`).join('') || '<p>No repositories found</p>'
}
function choose(repo) {
  selected=repo
  document.dispatchEvent(new CustomEvent('tune', {detail:repos.indexOf(repo)+1}))
  localStorage.setItem('repo',repo.id)
  $('title').textContent=repo.name
  $('remote').textContent=repo.remote
  $('source').replaceChildren(new Option('Latest '+repo.branch,'latest'),new Option('Local · '+repo.local,'local'))
  $('code').checked=true
  $('modules').checked=!!repo.packages.length
  $('modules').disabled=!repo.packages.length
  $('modulesLabel').hidden=!repo.packages.length
  $('packages').innerHTML=repo.packages.map(p=>`<span>${esc(p)}</span>`).join('')
  view(false)
  document.body.classList.remove('open')
}
function view(showActivity) {
  activity=showActivity
  $('panel').hidden=activity || !selected
  $('activity').classList.toggle('selected',activity)
  $('archives').classList.toggle('selected',!activity)
  $('filterLabel').hidden=!activity
  $('activityLink').hidden=activity
  $('historyTitle').textContent=activity?'All builds':'Recent builds'
  $('history').classList.toggle('all',activity)
  sidebar()
  render()
}
function controls() {
  if (!selected) return
  const mode=chosenMode()
  const src=$('source').value
  const same=jobs.some(j=>j.repo===selected.id && inProgress(j) && j.mode===mode && j.source===src)
  const noModules=!$('modules').checked
  $('commands').hidden=$('packages').hidden=noModules
  $('build').disabled=pending || !mode || same
  $('build-label').toggleAttribute('data-busy',same||pending)
  $('build-label').textContent=pending?'Starting…':same?'Build in progress':mode==='both'?'Build 2 archives':mode==='code'?'Build code RAR':mode==='modules'?'Build modules RAR':'Choose an archive'
  $('description').textContent=(src==='latest'?'Fetch the latest '+selected.branch+' commit over HTTPS.':'Use local files, including uncommitted changes.')+(mode==='both'?' Each selection gets its own RAR.':'')
}
function liveCount(job) {
  if(job.installedFiles===undefined) return ''
  return job.installedFiles.toLocaleString('en-US')+' files on disk'
}
function sameBuilds(a,b) {
  const omit=(key,value)=>key==='installedFiles'?undefined:value
  return JSON.stringify(a,omit)===JSON.stringify(b,omit)
}
function render() {
  controls()
  const running=jobs.filter(inProgress).length
  $('running').textContent=running || ''
  const filter=$('filter').value
  const visible=jobs.filter(j=>activity ? (filter==='all'||(filter==='running'?inProgress(j):j.status===filter)) : j.repo===selected?.id)
  const expanded=new Set([...document.querySelectorAll('details[open]')].map(d=>d.id))
  const focused=document.activeElement?.closest('details')?.id
  const html=visible.map(j=>{
    const name=j.repo.split('/').at(-1)
    const status={unchanged:'Unchanged',ready:'Ready',running:'Building',queued:'Queued',failed:'Failed'}[j.status]
    const log=j.log.at(-1)
    const symbol={unchanged:'check',ready:'check',failed:'close',running:'loader',queued:'clock'}[j.status]
    const files=j.files.map(f=>`<a href="/download/${j.id}/${f.kind}" class="file" title="${esc(f.name)}" download>${icon('download')}${f.kind==='code'?'Code':'Modules'} <small>${size(f.size)}</small></a>`).join('')
    return `<article class="row">
      <div class="rowmain"><div class="rowtext">
        <div class="rowtitle"><strong>${esc(activity?name:(j.branch || selected.branch))}</strong>
        <span class="status ${j.status}">${icon(symbol)}${status}</span></div>
        <div class="metadata">${activity && j.branch ? esc(j.branch)+' · ':''}${j.commit?'<code>'+esc(j.commit.slice(0,8))+'</code> · ':''}${fmt.format(j.created*1000)} · ${j.trigger==='daily'?'Scheduled':'Manual'}${inProgress(j)?' · <span data-since="'+j.created+'">'+elapsed(j.created)+'</span>':''}</div>
      </div><div class="files">${files}</div></div>
      ${inProgress(j)?`<div class="liveTransfer">
        <span class="pixelPC" aria-hidden="true"><i></i></span>
        <span class="conveyor" aria-hidden="true"><i></i><i></i><i></i></span>
        <span class="chip" aria-hidden="true"></span>
        <span class="liveTotal" id="files-${j.id}">${liveCount(j)}</span>
      </div>`:''}
      <details id="log-${j.id}" ${expanded.has('log-'+j.id)?'open':''}>
        <summary>${icon('chevron')}<span>${inProgress(j)?esc(log):j.status==='failed'?esc(log.split('\n')[0]):j.status==='unchanged'?'No changes on dev · Previous archives':j.moduleBuild?'Dependencies unchanged · Reused modules from '+esc(j.moduleCommit.slice(0,8)):'Build log'}</span></summary>
        <pre>${esc(j.log.join('\n'))}</pre>
      </details></article>`
  }).join('') || '<div class="empty">'+icon('archive')+'<strong>No builds here yet</strong></div>'
  $('rows').innerHTML=html
  if(focused) $(focused)?.querySelector('summary').focus({preventScroll:true})
  $('tip').hidden=!visible.length || (!activity && !selected?.packages.length)
}
async function load() {
  $('refresh').classList.add('spin')
  try {
    const state=await request('/api/state')
    ;({repos,jobs,token}=state)
    $('time').textContent=state.scheduled?'Daily at 02:00':'Schedule inactive'
    $('schedule').title='Local time · '+(state.scheduled?'Active':'Inactive')
    $('schedule').classList.toggle('on',state.scheduled)
    $('error').hidden=true
    const current=repos.find(r=>r.id===(selected?.id || localStorage.getItem('repo'))) || repos.find(r=>r.branch==='dev') || repos[0]
    if(current) choose(current)
    else {
      view(true)
      fail(new Error('No repositories configured. Add trusted sibling Git folder names to repos.json and restart the dashboard.'))
    }
  } catch(e){ fail(e) }
  finally { $('refresh').classList.remove('spin') }
}
let pollTimer, polling=false
function schedulePoll() {
  clearTimeout(pollTimer)
  if (!document.hidden) pollTimer=setTimeout(poll,!token || jobs.some(inProgress) ? 4000 : 20000)
}
async function poll() {
  if (polling || document.hidden) return
  polling=true
  try {
    document.querySelectorAll('[data-since]').forEach(el=>{
      const label=elapsed(Number(el.dataset.since))
      if(el.textContent!==label) el.textContent=label
    })
    if(!token) return await load()
    const next=await request('/api/jobs')
    const changed=!sameBuilds(next,jobs)
    jobs=next
    if(changed) render()
    else for(const job of jobs){
      const counter=$('files-'+job.id)
      if(counter && counter.textContent!==liveCount(job)){
        counter.textContent=liveCount(job)
        if(!document.documentElement.classList.contains('quiet')){
          counter.animate([{color:'#fc99df'},{color:'#ceff75'}],{duration:700})
        }
      }
    }
  } catch(e){fail(e)}
  finally {polling=false; schedulePoll()}
}
$('repos').onclick=e=>{
  const id=e.target.closest('button')?.dataset.id
  if(id) choose(repos.find(r=>r.id===id))
}
$('build').onclick=async()=>{
  pending=true
  controls()
  $('error').hidden=true
  try {
    await request('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json','X-RepoPack':token},
      body:JSON.stringify({repo:selected.id,mode:chosenMode(),source:$('source').value})})
    notify('Build queued')
    await poll()
  } catch(e){fail(e)}
  finally {pending=false;controls()}
}
$('activity').onclick=$('activityLink').onclick=()=>view(true)
$('archives').onclick=()=>view(false)
$('filter').onchange=render
$('refresh').onclick=()=>load().finally(schedulePoll)
$('search').oninput=sidebar
$('source').onchange=$('code').onchange=$('modules').onchange=controls
$('menu').onclick=()=>document.body.classList.add('open')
$('close').onclick=$('overlay').onclick=()=>document.body.classList.remove('open')
document.addEventListener('keydown',e=>{
  if(e.key==='Escape') document.body.classList.remove('open')
  if(e.key==='/' && e.target!==$('search')){ e.preventDefault();document.body.classList.add('open');$('search').focus() }
})
document.addEventListener('visibilitychange',()=>{
  if(document.hidden) clearTimeout(pollTimer)
  else poll()
})
load().finally(schedulePoll)
