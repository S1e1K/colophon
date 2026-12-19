# Site Delivery Check

**静态网站交付验收** · [English](#english)

客户看过的是预览目录，最后收到的是一个压缩包。怎么确认里面那张图片、那份 PDF 和每一页文字都还是原来的版本？

这个工具把验收目录里的相对路径和文件摘要存成一份清单。交付前，直接读取 ZIP，列出新增、缺失和内容变化的文件。重新压缩、修改时间或调整打包顺序不影响结果。

## 最短用法

Python 3.10 或更高版本。只用标准库。进入仓库根目录后运行，`dist` 指向实际发布目录。

```sh
python scripts/check.py dist
python scripts/check.py dist --save approved.json
python scripts/check.py delivery.zip --verify approved.json
```

第一条单独使用即可检查文件。后两条适用于分两次验收。先冻结待验版本，将清单单独保管，在同一版上完成浏览器检查。最后拿交付包对照。已有清单不会被覆盖。

| 遇到的情况 | 工具怎么处理 |
| --- | --- |
| 页内或跨页锚点失效，图片、样式、字体找不到 | 列出来源文件、错误类型和可用的 HTML 行号 |
| ZIP 多套了一层文件夹 | 提示根目录缺少 `index.html` |
| 同一路径只有大小写或 Unicode 形式不同 | 停止检查，避免换系统后覆盖文件 |
| 混入隐藏文件、私有目录、源映射或疑似凭据 | 阻止通过，不回显匹配的文件内容 |
| 只替换了同名、同大小的图片 | 通过 SHA-256 清单指出内容变化 |
| 外部链接、表单接口、缺少页面描述 | 外链计数，未解析的表单路由和元数据问题列为警告 |

### 子路径与自动检查

部署在子目录时，两次检查使用同一个 `--base-path /docs/`。它会将 `/docs/` 视为构建根目录，同时检查引用是否走到了该前缀之外。

```sh
python scripts/check.py dist --base-path /docs/ --strict --json
```

`--json` 输出文件数、字节数、外链引用数和问题列表。每项有 `path`、`line`、`level`、`code` 和 `message`。路径仍可能包含业务信息，报告和清单应保存在站点之外。

| 退出码 | 含义 |
| --- | --- |
| 0 | 静态规则通过，仍可能有警告 |
| 1 | 存在错误，或在 `--strict` 下存在警告 |
| 2 | 未能完成检查，例如参数错误、ZIP 损坏、清单格式错误或输出已存在 |

### 检查范围

适用于以 `index.html` 为入口、文本为 UTF-8 的静态成品。只读目录或 ZIP，不解压、不联网、不执行网页代码。最多 20,000 个条目，纳入检查的文件总计最多 1 GiB，单个文本文件最多 16 MiB。常见图片、音视频、字体与 PDF 只校验文件存在性、大小和摘要。具体扩展名见 [检查脚本](scripts/check.py)。

动态导入、脚本生成的链接、复杂 CSS 转义、SPA 路由、主机重写和服务端行为需要另测。元数据规则不能代替无障碍评估。私有内容识别有误报和漏报，交付前仍须核对公开范围与素材授权。清单只证明和所提供的基准一致，请保管好可信版本。

## 作为技能使用

将仓库根目录按 `site-delivery-check` 命名，放入工具的技能目录。入口是 [SKILL.md](SKILL.md)，保留相邻的 `scripts` 目录。也可直接运行上述命令。

运行 `python -B -m unittest discover -s tests -v` 复核[规则测试](tests/test_check.py)和[交付实验](tests/test_release.py)。后者用真实命令行检查同一网站的九份压缩包。九份都能通过 ZIP 自检。仅改变打包顺序的版本应通过交付检查，另外八份各引入一种变动，包括同大小换图、漏文件、锚点失效和私有文件混入。每份都会核对实际错误类型。

## English

Compare the exact files in a reviewed static build with the ZIP you plan to deliver. Run `python scripts/check.py dist --save approved.json` and later `python scripts/check.py delivery.zip --verify approved.json`. Checks run offline with Python 3.10+ and never extract the archive. Use `--json` for structured findings, `--strict` to fail on warnings, and `--base-path /docs/` for subdirectory hosting. Exit codes are 0 for pass, 1 for findings, and 2 for an incomplete check. Browser interactions, backend behavior and rights clearance require separate review.

---

© XKX · [个人展馆](https://kexiangxiong.com/zh)
