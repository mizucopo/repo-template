// Run the rendered github-script with no credentials, network or child processes.
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const AsyncFunction = (async () => {}).constructor
const launch = new AsyncFunction('require', 'core', 'process', readFileSync(0, 'utf8'))

const env = {
  RUNNER_TEMP: '/tmp/runner',
  TARGET_IP: '100.64.0.1', TARGET_ID: 'node1', TARGET_PORT: '1234',
  START_AUDIENCE: 'urn:example:trial', GITHUB_RUN_ATTEMPT: '2',
}
const node = { StableID: 'node1', Addresses: ['100.64.0.1/32'] }
const route = [{ dev: 'tailscale0' }]
const label = 'trial-' + 'a'.repeat(32)

async function check({ peer = node, routes = route, reply = label, failure, expected }) {
  const calls = []
  const outputs = {}
  const core = {
    getIDToken: async audience => {
      calls.push(['oidc', audience])
      if (failure === 'oidc') throw Error('denied')
      return 'test-token'
    },
    setOutput: (key, value) => { outputs[key] = value },
  }
  const execFileSync = (cmd, args, options) => {
    calls.push([cmd, ...args])
    if (cmd === '/tmp/runner/tailscale/tailscale') return JSON.stringify({ Node: peer })
    if (cmd === 'ip') return JSON.stringify(routes)
    if (cmd !== 'nc') throw Error('Unexpected executable')
    assert.equal(options.input, 'test-token')
    assert.ok(options.timeout > 0 && options.timeout < 300000)
    assert.ok(options.maxBuffer <= 512)
    if (failure === 'nc') throw Object.assign(Error('Disconnected'), { stdout: 'partial response' })
    return reply
  }
  const mockRequire = name => {
    assert.equal(name, 'node:child_process')
    return { execFileSync }
  }
  const run = launch(mockRequire, core, { env })
  if (expected === 'ready') await run
  else if (failure === 'nc') await assert.rejects(run, e => e.message === 'Runner request failed' && !e.stdout)
  else await assert.rejects(run)
  assert.deepEqual(outputs, expected === 'ready' ? { label, attempt: '2' } : {})
  const commands = [['/tmp/runner/tailscale/tailscale', '--socket=/tmp/runner/tailscale/tailscaled.sock',
                     'whois', '--json', env.TARGET_IP],
                    ['ip', '-j', 'route', 'get', env.TARGET_IP]]
  if (expected !== 'peer-rejected') commands.push(['oidc', env.START_AUDIENCE])
  if (expected !== 'peer-rejected' && failure !== 'oidc') {
    commands.push(['nc', '-N', '-w', '195', env.TARGET_IP, env.TARGET_PORT])
  }
  assert.deepEqual(calls, commands)
}

async function main() {
  await check({ expected: 'ready' })
  for (const peer of [{ ...node, StableID: 'other' }, { ...node, Addresses: ['100.64.0.2/32'] },
                      { ...node, Addresses: '100.64.0.1/32' }, {}]) {
    await check({ peer, expected: 'peer-rejected' })
  }
  for (const routes of [[], [{ dev: 'eth0' }], [...route, ...route]]) {
    await check({ routes, expected: 'peer-rejected' })
  }
  await check({ failure: 'oidc' })
  await check({ failure: 'nc' })
  for (const reply of ['', 'ubuntu-latest', 'trial-abc', label.toUpperCase(), label + '\n',
                       label + '\nattempt=2', label + '0']) {
    await check({ reply })
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
