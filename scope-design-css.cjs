// 给设计稿 CSS 加作用域前缀：settings / states 各自挂在自己的根节点下，
// 避免与 workspace 的同名类（.app/.titlebar/.panel）互相覆盖。规则内容一字不改。
const fs = require('node:fs')
const path = require('node:path')
const postcss = require(path.join(__dirname, 'apps/desktop/node_modules/postcss'))

const dir = path.join(__dirname, 'apps/desktop/src/ui/design')

function scopeFile(file, root, outName) {
  const css = fs.readFileSync(path.join(dir, file), 'utf8')
  const rootNode = postcss.parse(css)
  rootNode.walkRules((rule) => {
    if (rule.parent && rule.parent.type === 'atrule' && /keyframes$/i.test(rule.parent.name)) {
      return
    }
    rule.selectors = rule.selectors.map((sel) => {
      if (sel.trim() === ':root') return root
      if (sel.startsWith(root)) return sel
      // body / html 这类全局选择器改成根节点自身，避免作用域外生效
      if (/^(html|body)(\s|$|,|\.)/.test(sel.trim())) return sel.replace(/^(html|body)/, root)
      return `${root} ${sel}`
    })
  })
  // :root 变量块改成根节点
  fs.writeFileSync(path.join(dir, outName), rootNode.toString(), 'utf8')
  console.log(outName, fs.statSync(path.join(dir, outName)).size)
}

scopeFile('settings.css', '.kv-settings-root', 'settings.scoped.css')
scopeFile('states.css', '.kv-states-root', 'states.scoped.css')
