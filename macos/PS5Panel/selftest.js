// End-to-end check of the panel UI against the real app (run: make test).
// Drives first launch, mode choice, GitHub releases, help, instances form and settings.
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms))
  const waitFor = async (cond, ms, what) => { const end = Date.now() + ms; while (Date.now() < end) { try { if (cond()) return true } catch (e) {} await sleep(150) } throw new Error('timeout: ' + what) }
  const q = s => document.querySelector(s)
  const fail = m => { window.__test = 'FAIL: ' + m }
  try {
    await waitFor(() => S && S.help && S.help.sections && S.help.sections.length >= 5, 15000, 'snapshot')
    const log = []
    // 1. first run
    if (!q('#home h2').textContent.includes('Первый запуск')) throw new Error('first run hero: ' + q('#home h2').textContent)
    if (!q('[data-act=chooseMode]')) throw new Error('no choose mode button')
    q('[data-act=chooseMode]').click()
    await waitFor(() => q('#settings input[name=mode]'), 3000, 'settings form')
    // 2. choose native, save
    q('#settings input[name=mode][value=native]').checked = true
    q('#setPs5').value = '192.168.1.77'
    q('[data-act=saveSettings]').click()
    await waitFor(() => S.modeChosen && S.mode === 'native' && S.ps5Ip === '192.168.1.77' && !q('#home').hidden, 5000, 'native saved')
    if (!q('#home h2').textContent.includes('Служба macOS')) throw new Error('native hero: ' + q('#home h2').textContent)
    log.push('native ok')
    // 3. updates
    q('[data-page=updates]').click()
    await waitFor(() => q('#updates .upd'), 3000, 'updates page')
    await waitFor(() => (S.releases.kstuff || []).length > 0 && (S.releases.ps5upload || []).length > 0, 45000, 'github releases')
    await sleep(300)
    const sels = Array.from(document.querySelectorAll('#updates select[data-choice]'))
    if (sels.length !== 5) throw new Error('component selects: ' + sels.length)
    for (const sname of sels) if (sname.options.length < 1 || !sname.options[0].value) throw new Error('empty versions: ' + sname.dataset.choice)
    // notes modal
    q('#updates [data-act=notes][data-key=ps5upload]').click()
    await waitFor(() => !q('#modal').hidden && q('#modal pre'), 2000, 'notes modal')
    q('#modal [data-act=closeModal].btn.primary').click()
    await waitFor(() => q('#modal').hidden, 2000, 'modal closed')
    log.push('updates ok (' + (S.releases.kstuff || []).length + ' kstuff)')
    // 4. help
    q('[data-page=help]').click()
    await waitFor(() => q('#helpBody h2') && document.querySelectorAll('#help .helpnav button').length >= 5, 3000, 'help render')
    const nsec = document.querySelectorAll('#help .helpnav button').length
    document.querySelectorAll('#help .helpnav button')[2].click()
    await sleep(200)
    if (q('#helpBody').textContent.trim().length < 100) throw new Error('help section empty')
    if (q('#helpBody img')) throw new Error('help images not stripped')
    log.push('help ok (' + nsec + ' sections)')
    // 5. instances
    q('[data-page=instances]').click()
    await waitFor(() => q('#instances input[name=inst]'), 3000, 'instances')
    q('[data-act=remoteNew]').click()
    await waitFor(() => q('#rHost'), 2000, 'remote form')
    q('#rHost').value = '192.0.2.10'; q('#rUser').value = 'root'; q('#rDir').value = '/root/ps5-jailbreak'
    q('[data-act=remoteAdd]').click()
    await waitFor(() => q('#banner') && !q('#banner').hidden, 3000, 'remote validation message')
    if (!q('#banner').textContent.includes('SSH-пароль')) throw new Error('validation text: ' + q('#banner').textContent)
    q('[data-act=remoteCancel]').click()
    log.push('instances ok')
    // 6. back to docker via settings
    q('[data-page=settings]').click()
    await waitFor(() => q('#settings input[name=mode]'), 3000, 'settings again')
    q('#settings input[name=mode][value=docker]').checked = true
    q('#setServer').value = '192.168.1.126'
    q('[data-act=saveSettings]').click()
    await waitFor(() => S.mode === 'docker' && !q('#home').hidden, 5000, 'docker saved')
    if (!q('#home h2').textContent.includes('Docker')) throw new Error('docker hero: ' + q('#home h2').textContent)
    log.push('docker ok')
    window.__test = 'ok'
    console.log(log.join(' | '))
  } catch (e) {
    fail(e.message)
    console.log('autotest error', e.message)
  }
})()
