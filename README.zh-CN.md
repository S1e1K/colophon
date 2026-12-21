# Colophon

[English](README.md) · [检查项目与边界](docs/checks.md) · [使用规则](skills/colophon/SKILL.md)

网页做完了，压缩包也打好了。临发出去，我总想再拆开看一眼。

有人换过一张图，名字没改。有人少放了一份文件，碰巧也没有页面引用它。光沿着链接走一遍，这两件事都未必看得出来。

我把这最后一遍检查做成了 Colophon。它拿交付包逐份对照验收时的文件。动过一张图、一份样式表，还能顺着引用找到该再看一眼的页面。

## 装在当前项目

```sh
npx --yes skills@1.11.0 add S1e1K/colophon -p -a codex --copy -y
```

重新打开项目会话，直接把发布目录或 ZIP 交给 Colophon。若已有验收清单，也一同给它。它会先报问题种类、数量和位置，再展开需要复查的部分。检查只用 Python 3.10 及以上版本的标准库，可离线运行。

## 自己核对

在仓库根目录执行。验收期间固定好发布目录，把清单另存到目录外。

```sh
python skills/colophon/scripts/check.py dist --save approved.json
python skills/colophon/scripts/check.py delivery.zip --verify approved.json --brief
```

换个压缩顺序没有关系。文件改名或者改动一个字节，都会列出来。沿用相同的核对参数，换上 `--focus retest` 看受影响的页面。表单能否收到消息、脚本能否正常运行、上线后的跳转是否正确，仍要到实际网站验证。

## 哪几页值得再打开

交来的压缩包里少了一张图。恰好，这次连引用它的那行样式也删掉了。只看新包，我就说不清那张图原来挂在哪一页。

```sh
python skills/colophon/scripts/check.py delivery.zip --against dist --verify approved.json --focus why
```

把验收时留的目录或 ZIP 一同交给它。先核对旧件与清单，再沿各自版本的引用找回页面。用 `--focus retest` 查完整复测页，用 `--focus untraced` 查找不到页面的异常文件。没有清单时可以省去 `--verify`，此时只比较两份实物。

## 再切回来看看

筛选按钮亮对了，下面的列表却没跟着变。[往返检查](skills/colophon/references/browser.md#check-a-reversible-filter)把按钮和内容放在一起验。进入页面、切换、切回，定稿和交付包各走一遍，手机和桌面分开报。

© [XKX](https://kexiangxiong.com)
