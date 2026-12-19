// Invoked with Windows node.exe -e from each package directory.
const fs = require('node:fs')
const pkg = require('./package.json')
const installed = name => fs.existsSync('node_modules/' + name + '/package.json')
const checked = []
for (const [name, spec] of Object.entries({ ...pkg.dependencies, ...pkg.devDependencies })) {
  if (!installed(name)) throw Error('Missing dependency ' + name)
  if (spec.startsWith('file:')) {
    require.resolve(name)
    checked.push(name)
  }
}
if (installed('typescript') && !fs.existsSync('node_modules/.bin/tsc.cmd')) throw Error('Missing tsc.cmd')
if (installed('vite') && !fs.existsSync('node_modules/.bin/vite.cmd')) throw Error('Missing vite.cmd')
if (installed('esbuild')) {
  require('esbuild').transformSync('let a: number = 1', { loader: 'ts' })
  checked.push('esbuild')
}
for (const name of ['rollup', 'sharp', 'lightningcss']) {
  if (installed(name)) {
    require(name)
    checked.push(name)
  }
}
if (installed('rolldown')) {
  require('@rolldown/binding-win32-x64-msvc')
  checked.push('rolldown')
}
console.log('OK', ...checked)
