# Colophon

[English](README.md) · [检查项目与边界](docs/checks.md) · [使用规则](skills/colophon/SKILL.md)

**静态交付审计与列表回归**

用 SHA-256 核对交付版本，反查受影响页面。切换筛选条件再返回，逐行验证内容与顺序。

[逐行断言与回归计划](skills/colophon/references/browser.md#check-a-reversible-filter)

## 双视口回归 · 数量相同，顺序错误

[浏览器测试](tests/test_browser.py)在 390 和 1366 像素宽度下切换筛选。返回时，按钮和条目数量都恢复了，两条记录却互换了位置。新版在两个视口均识别出顺序错误，报告中不包含行文本。

## 交付回归 · 8/8 异常拦截

[九份 ZIP 集成测试](tests/test_release.py)均通过压缩包完整性检查。Colophon 放行仅调整打包顺序的版本，并拦截其余八份异常交付，覆盖等大小图片替换、未被引用的文件缺失和跨页锚点失效等问题。

## 项目安装

```sh
npx --yes skills@1.11.0 add S1e1K/colophon -p -a codex --copy -y
```

在项目中开启新会话即可调用。Claude Code 用户将 `codex` 换为 `claude-code`。

在项目中调用 `$colophon`，指定已验收目录、交付 ZIP 和部署路径。静态审计完全在本机运行，仅依赖 Python 3.10+ 标准库。

## 验收流程

在仓库根目录执行以下命令，将验收清单保存在站点外。

```sh
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
python skills/colophon/scripts/check.py delivery.zip --against dist --verify approved.json --focus retest
```

[静态检查](docs/checks.md)覆盖路径、链接、锚点与资源引用。针对可信构建，可选用 [Playwright 浏览器回归](skills/colophon/references/browser.md)对比初始、切换和恢复三个阶段，检查父级透明度、实际可见数量与选中状态。动态路由、后端行为及无障碍体验需单独验收。

## 双层验收

[lychee](https://github.com/lycheeverse/lychee) 与 [htmltest](https://github.com/wjdp/htmltest) 覆盖链接与静态页面检查，[webapp-testing](https://github.com/anthropics/skills/blob/main/skills/webapp-testing/SKILL.md) 提供浏览器测试流程。Colophon 将交付版本核验与可选的浏览器回归串联，同时检查控件状态和实际可见内容。

© [XKX](https://kexiangxiong.com)
