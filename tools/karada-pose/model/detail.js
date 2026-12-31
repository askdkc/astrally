// Optional files, after the first frame. Preserve S3b even if S3c fails.
export async function load(f,read,file,hashes,refresh) {
  const data = await read('body-lateral-'+f.who+'.json')
  const sheet = f.body.skinBase.lateral
  sheet.install(data,0)
  let start
  requestAnimationFrame(function blend(now) {
    start ??= now
    const t = (now-start)/220
    sheet.progress(t)
    refresh()
    if (t<1) requestAnimationFrame(blend)
  })
  const {install} = await import('./relief.js')
  const {original,shipped} = await read('relief-'+f.who+'.json')
  const files = {}
  const hex = buf => Array.from(new Uint8Array(buf),b=>b.toString(16).padStart(2,'0')).join('')
  for (const name in shipped) if (hashes[name]) files[name] = hex(await hashes[name])
  async function bytes(name) {
    const r = await fetch(file(name))
    if (!r.ok) throw Error(name)
    const buf = await r.arrayBuffer()
    files[name] = hex(await crypto.subtle.digest('SHA-256',buf))
    return buf
  }
  await install(f,data,shipped,files,bytes,requestAnimationFrame,refresh,original)
}
